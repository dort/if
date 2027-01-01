# Variation: Fedora 44 Workstation with Docker

Commands that meet the numbered requirements of
[the guideline](../shard_machine_guideline.md) for a **remote
node** on Fedora 44 with Docker, SELinux enforcing and firewalld
active. Run as root. Values in capitals come from the machine's
private worksheet. Every block here was run on one machine on
31 December 2026 or 1 January 2027.

**Missing**: requirement 1's installation and configuration of
the tunnel (done by hand, not yet written here), requirement 4's
commands, requirement 10, and the checklist command. **Observed on
1 January 2027** after a restart of the machine: the tunnel, the
container service, the node with its data, and both timers all
came back with nothing typed beyond the disk passphrase, and the
node was a peer of the shard again two and a half minutes after
the restart began. **Not yet observed**: the guard stopping the
node; the watchdog restoring a tunnel.

The guard and watchdog scripts below are a second version,
corrected after Codex's review. The machine they were written
from runs the second version of each since 1 January 2027; both
ran once through systemd and exited zero, with ample free space
and the tunnel up. **The guard below is a third version that is
not yet on that machine.** Neither script has yet been seen to
act.

Each file is written one `echo` to a line. A terminal that indents
pasted text breaks a here-document's end marker, and a pasted line
much longer than about 130 characters can be split in two. Both
happened.

## Requirement 1: the endpoint's address family

In `/etc/wireguard/wg0.conf` the `Endpoint` line gives the meeting
point's **IPv4 address**, not its name:

```sh
sed -i 's/^Endpoint = .*/Endpoint = MEETING_POINT_IPV4:TUNNEL_PORT/' /etc/wireguard/wg0.conf
grep -n Endpoint /etc/wireguard/wg0.conf
```

With a name, the tunnel used the IPv6 address it resolved at
start. The machine later lost its IPv6 route while IPv4 kept
working, and the tunnel stayed down for fifteen hours.

## Requirements 13 and 15: the node's files and its configuration

```sh
mkdir -p /root/observer && cd /root/observer
git init -q upstream
git -C upstream remote add origin https://github.com/F1R3FLY-io/f1r3node-rust.git
git -C upstream sparse-checkout set docker
git -C upstream fetch -q --depth 1 --filter=blob:none origin UPSTREAM_COMMIT
git -C upstream checkout -q UPSTREAM_COMMIT
docker pull IMAGE_BY_DIGEST
sed '/^protocol-server {/a grpc-max-recv-stream-message-size = STREAM_MESSAGE_LIMIT' \
  upstream/docker/conf/default.conf > observer.conf
grep -n "stream-message\|gc" observer.conf
```

The last line shows the stream message limit and the two
retention settings as the node will read them. This file leaves
upstream's `enable-block-store-gc = true`, so old block bodies are
deleted. That was the owner's choice for this node and is on its
worksheet.

## Requirement 14: the container, from a saved script

```sh
g=/root/observer/start-observer.sh
echo '#!/bin/sh' > $g
echo 'D=/root/observer/upstream/docker' >> $g
echo 'IMG=IMAGE_BY_DIGEST' >> $g
echo 'B="START_ADDRESS"' >> $g
echo 'docker run -d --name observer.f --restart unless-stopped --user root --memory 4g --memory-swap 4g \' >> $g
echo ' --log-opt max-size=50m --log-opt max-file=3 --add-host NODE1_NAME:NODE1_ADDRESS \' >> $g
echo ' --add-host NODE2_NAME:NODE2_ADDRESS \' >> $g
echo ' -p TUNNEL_ADDRESS:40400:40400 -p TUNNEL_ADDRESS:40404:40404 -p 127.0.0.1:40403:40403 \' >> $g
echo ' -v observer-data:/var/lib/rnode:z -v /root/observer/observer.conf:/var/lib/rnode/rnode.conf:z \' >> $g
echo ' -v $D/genesis/bonds.txt:/var/lib/rnode/genesis/bonds.txt:z \' >> $g
echo ' -v $D/genesis/wallets.txt:/var/lib/rnode/genesis/wallets.txt:z $IMG --log-sink=stdout run \' >> $g
echo ' --host=TUNNEL_ADDRESS --no-upnp --allow-private-addresses --heartbeat-disabled \' >> $g
echo ' --native-token-name=TOKEN_NAME --native-token-symbol=TOKEN_SYMBOL --native-token-decimals=TOKEN_DECIMALS "--bootstrap=$B"' >> $g
chmod 700 $g; cat $g
```

One `--add-host` for each of the shard's nodes. The three
`--native-token-*` values are the shard's own, from the worksheet;
they are in the saved command so that a shard configured
differently from upstream's defaults survives a recreation. On
this system:

- `--user root`: without it the node cannot write its data
  directory and exits.
- `:z` on every mount: SELinux otherwise refuses the container
  access to the files.
- The memory limit is far above what the node used (about
  450 MB on a machine with 29 GB) and far below the machine's
  memory.

Start, and verify each option from the running container:

```sh
/root/observer/start-observer.sh
docker ps --filter name=observer.f --format '{{.Names}} {{.Status}}'
docker inspect -f 'memory {{.HostConfig.Memory}} logs {{.HostConfig.LogConfig.Config}}' observer.f
docker inspect -f 'user {{.Config.User}} restart {{.HostConfig.RestartPolicy.Name}}' observer.f
docker port observer.f
docker inspect -f 'image {{.Config.Image}}' observer.f
docker inspect -f '{{.HostConfig.ExtraHosts}}' observer.f
docker inspect -f '{{range .Mounts}}{{.Source}} -> {{.Destination}} {{end}}' observer.f
docker exec observer.f grep -n "stream-message\|gc\|pruning\|sweep" /var/lib/rnode/rnode.conf
```

The image is the digest, every shard node has a host entry, the
data is the named volume, and the configuration the node reads
has the stream limit and the retention lines. History pruning
and the cold sweep do not appear in the file and so have the
node's built-in value, off.

A join from the current state took 15 and 16 minutes on two days
over a link of about 1.9 MB a second, for a state of at most
3 GB. Until it has joined, the status is `health: starting` or
`unhealthy` and the status port reports that no casper instance
is available.

**To restart with its data** (after a stop by the guard once
space has been freed, or after any stop):

```sh
docker start observer.f
```

**To start again from the current state.** This deletes the
node's data and is for an observer only, never for a validator.
It is quicker than catching up after many hours off-line: a node
cut off for fifteen hours was still fetching the gap after an
hour.

```sh
docker stop observer.f && docker rm observer.f
docker volume rm observer-data
/root/observer/start-observer.sh
```

## Requirement 16: at boot

```sh
systemctl enable docker
systemctl is-enabled docker wg-quick@wg0
```

Docker was installed and not enabled at boot on this machine.

## Requirement 17: the disk guard

```sh
g=/usr/local/sbin/observer-disk-guard
echo '#!/bin/sh' > $g
echo 'out=$(df --output=avail -B1 /) || { logger -t observer-disk-guard "could not read free space"; exit 2; }' >> $g
echo 'avail=$(echo "$out" | tail -1 | tr -d " ")' >> $g
echo 'case "$avail" in ""|-|*[!0-9-]*) logger -t observer-disk-guard "could not read free space"; exit 2;; esac' >> $g
echo '[ "$avail" -ge FREE_DISK_THRESHOLD_BYTES ] && exit 0' >> $g
echo 'names=$(docker ps --filter name=observer.f --format "{{.Names}}")' >> $g
echo '[ $? -eq 0 ] || { logger -t observer-disk-guard "docker does not answer"; exit 3; }' >> $g
echo 'echo "$names" | grep -qx "observer[.]f" || exit 0' >> $g
echo 'docker stop observer.f >/dev/null' >> $g
echo 'state=$(docker inspect -f "{{.State.Running}}" observer.f)' >> $g
echo 'if [ "$state" = false ]; then logger -t observer-disk-guard "stopped observer.f at $avail bytes free"; exit 0; fi' >> $g
echo 'logger -t observer-disk-guard "FAILED to stop observer.f at $avail bytes free"; exit 4' >> $g
chmod 755 $g
s=/etc/systemd/system/observer-disk-guard.service
t=/etc/systemd/system/observer-disk-guard.timer
echo '[Unit]' > $s
echo 'Description=Stop the observer when the disk is nearly full' >> $s
echo '[Service]' >> $s
echo 'Type=oneshot' >> $s
echo 'ExecStart=/usr/local/sbin/observer-disk-guard' >> $s
echo '[Timer]' > $t
echo 'OnBootSec=5min' >> $t
echo 'OnUnitActiveSec=10min' >> $t
echo '[Install]' >> $t
echo 'WantedBy=timers.target' >> $t
systemctl daemon-reload && systemctl enable --now observer-disk-guard.timer
systemctl start observer-disk-guard.service; systemctl is-failed observer-disk-guard.service
```

`inactive` from the last command means it ran and exited zero;
`failed` means it could not read the free space, Docker did not
answer, or it could not stop the node, and the system log says
which. Run it through systemd and not only from a shell: SELinux
can refuse a unit what it allows a shell. Free space is compared
in bytes: `df -BG` rounds up, so 9.5 GiB free would read as 10
and pass a 10 GiB threshold. Equal counts as enough. The
container is matched by its exact name and the stop is confirmed
from the container's own state. The filesystem is `/`, which
holds Docker's volumes here. This is the third version. Codex found by
simulation that the first rounded space up, logged a stop that
had failed and took a failed listing for absence, and that the
second took a failed first inspection for absence and turned a
negative free-space figure into a positive one. The third reads
`df`'s exit status and keeps the sign, lists running containers
and looks for the exact name on a line of its own, and confirms
the stop. Run against simulated `df`, `docker` and `logger` it
gave the intended exit code and stop in fourteen cases: above,
equal and one byte under the threshold; a stop that fails; a
stop that reports success with the container still running; a
failed inspection after the stop; a failed listing; nothing
running; only a similarly named container; two names including
the target; negative free space; `df` failing, printing a dash
and printing nothing. The simulation does not exercise Docker,
systemd or SELinux. **Not yet shown**: the guard stopping the node
below the threshold, and the node staying stopped across a
restart of Docker while space is low (`--restart unless-stopped`
keeps a stopped container stopped).

## Requirement 18: the tunnel watchdog

```sh
g=/usr/local/sbin/tunnel-watchdog
echo '#!/bin/sh' > $g
echo 's=/run/tunnel-watchdog.count' >> $g
echo 'probe() { ping -c 3 -W 3 -q MEETING_POINT_TUNNEL_ADDRESS >/dev/null 2>&1; }' >> $g
echo 'if probe; then echo 0 > $s; exit 0; fi' >> $g
echo 'n=$(( $(cat $s 2>/dev/null || echo 0) + 1 )); echo $n > $s' >> $g
echo '[ "$n" -lt 3 ] && exit 0' >> $g
echo 'logger -t tunnel-watchdog "no answer in $n checks; restarting the tunnel"' >> $g
echo 'systemctl restart wg-quick@wg0 || { logger -t tunnel-watchdog "the restart FAILED"; exit 1; }' >> $g
echo 'sleep 10' >> $g
echo 'if probe; then logger -t tunnel-watchdog "the tunnel answers again"; echo 0 > $s; exit 0; fi' >> $g
echo 'logger -t tunnel-watchdog "restarted, and the meeting point still does not answer"; exit 1' >> $g
chmod 755 $g
s=/etc/systemd/system/tunnel-watchdog.service
t=/etc/systemd/system/tunnel-watchdog.timer
echo '[Unit]' > $s
echo 'Description=Restart the tunnel when the meeting point stops answering' >> $s
echo '[Service]' >> $s
echo 'Type=oneshot' >> $s
echo 'ExecStart=/usr/local/sbin/tunnel-watchdog' >> $s
echo '[Timer]' > $t
echo 'OnBootSec=3min' >> $t
echo 'OnUnitActiveSec=2min' >> $t
echo '[Install]' >> $t
echo 'WantedBy=timers.target' >> $t
systemctl daemon-reload && systemctl enable --now tunnel-watchdog.timer
systemctl start tunnel-watchdog.service; systemctl is-failed tunnel-watchdog.service
cat /run/tunnel-watchdog.count
```

Every two minutes; three failed runs in a row restart the tunnel,
so a dead tunnel is restarted after about six minutes. A
successful probe resets the count. A restart that fails, or one
after which the meeting point still does not answer, leaves the
count where it is, logs which of the two happened and makes the
unit's result `failed`, so the next run tries again. The first
version reset the count and exited zero even when the restart
failed; Codex found that by simulation. **Not yet shown**: a tunnel stopped by hand
coming back by itself with the log line written.

## Requirement 19: no suspend

```sh
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target
```

`masked` four times. Undone with `systemctl unmask` and the same
names.

## Requirement 20: the node follows the shard

On the remote node and on a shard node, as close together as can
be managed, and again five minutes later:

```sh
curl -s http://127.0.0.1:STATUS_PORT/api/last-finalized-block | grep -o '"blockHash":"[0-9a-f]*\|"blockNumber":[0-9]*'
date -u +%H:%M:%S
```

That gives two pairs of number and hash at each reading. Take the
**lower** of the two numbers, whichever machine it came from, and
ask the **other** machine about that hash:

```sh
curl -s http://127.0.0.1:STATUS_PORT/api/is-finalized/HASH
```

`true` at both readings, a difference of at most ten, and both
machines advanced between the readings. The remote node can be
the one that is ahead at the moment of sampling; asking only the
shard node about the remote node's hash would then miss a match.
On a shard with a long idle interval, five minutes may show no
advance on a working node; lengthen the gap to several intervals
before reading that as a fault.

## Removal

```sh
systemctl disable --now observer-disk-guard.timer tunnel-watchdog.timer
rm /etc/systemd/system/observer-disk-guard.* /etc/systemd/system/tunnel-watchdog.*
rm /usr/local/sbin/observer-disk-guard /usr/local/sbin/tunnel-watchdog
systemctl daemon-reload
systemctl unmask sleep.target suspend.target hibernate.target hybrid-sleep.target
docker stop observer.f && docker rm observer.f
```

The data volume `observer-data` is kept. `docker volume rm
observer-data` deletes it.

## What this machine cannot do unattended

Its disk is encrypted and waits for a passphrase at boot. The
Wi-Fi card on the machine this was written from logs corrected
bus errors continuously; a cable would take the card and the
radio out of the path.
