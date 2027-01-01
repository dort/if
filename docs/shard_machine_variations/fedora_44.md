# Variation: Fedora 44 Workstation with Docker

Commands that meet the numbered requirements of
[the guideline](../shard_machine_guideline.md) for a **remote
node** on Fedora 44 with Docker, SELinux enforcing and firewalld
active. Run as root. Values in capitals come from the machine's
private worksheet. Every block here was run on one machine on
31 December 2026 or 1 January 2027.

**Missing**: requirement 1's installation and configuration of
the tunnel (done by hand, not yet written here), requirement 4's
commands, requirement 10, and the checklist command.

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
echo ' --host=TUNNEL_ADDRESS --no-upnp --allow-private-addresses --heartbeat-disabled "--bootstrap=$B"' >> $g
chmod 700 $g; cat $g
```

One `--add-host` for each of the shard's nodes. The node also
needs the shard's three `--native-token-*` flags, as in
`shard/upstream`'s compose file. On this system:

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
```

A join from the current state took 15 and 16 minutes on two days
over a link of about 1.9 MB a second, for a state of at most
3 GB. Until it has joined, the status is `health: starting` or
`unhealthy` and the status port reports that no casper instance
is available.

To start again from the current state, which is quicker than
catching up after many hours off-line:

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
echo 'free=$(df --output=avail -BG / | tail -1 | tr -dc 0-9)' >> $g
echo '[ "$free" -ge FREE_DISK_THRESHOLD_GB ] && exit 0' >> $g
echo 'docker ps -q --filter name=observer.f | grep -q . || exit 0' >> $g
echo 'docker stop observer.f' >> $g
echo 'logger -t observer-disk-guard "stopped observer.f at ${free}G free"' >> $g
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

`inactive` from the last command means it ran and finished. Run
it through systemd and not only from a shell: SELinux can refuse
a unit what it allows a shell. Free space equal to the threshold
counts as enough. The filesystem is `/`, which holds Docker's
volumes here. **Not yet shown**: the guard stopping the node
below the threshold, and the node staying stopped across a
restart of Docker while space is low (`--restart unless-stopped`
keeps a stopped container stopped).

## Requirement 18: the tunnel watchdog

```sh
g=/usr/local/sbin/tunnel-watchdog
echo '#!/bin/sh' > $g
echo 's=/run/tunnel-watchdog.count' >> $g
echo 'if ping -c 3 -W 3 -q MEETING_POINT_TUNNEL_ADDRESS >/dev/null 2>&1; then echo 0 > $s; exit 0; fi' >> $g
echo 'n=$(( $(cat $s 2>/dev/null || echo 0) + 1 )); echo $n > $s' >> $g
echo '[ "$n" -lt 3 ] && exit 0' >> $g
echo 'logger -t tunnel-watchdog "no answer from the meeting point in $n checks; restarting the tunnel"' >> $g
echo 'systemctl restart wg-quick@wg0; echo 0 > $s' >> $g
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
so a dead tunnel is restarted after about six minutes. A success
resets the count. **Not yet shown**: a tunnel stopped by hand
coming back by itself with the log line written.

## Requirement 19: no suspend

```sh
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target
```

`masked` four times. Undone with `systemctl unmask` and the same
names.

## Requirement 20: the node follows the shard

```sh
docker ps --filter name=observer.f --format '{{.Names}} {{.Status}}'
curl -s http://127.0.0.1:40403/api/last-finalized-block | grep -o '"blockHash":"[0-9a-f]*\|"blockNumber":[0-9]*'
date -u +%H:%M:%S
```

Twice, five minutes apart. On a shard node, with the hash the
remote node printed:

```sh
curl -s http://127.0.0.1:OBSERVER_HTTP_PORT/api/is-finalized/HASH
curl -s http://127.0.0.1:OBSERVER_HTTP_PORT/api/last-finalized-block | grep -o '"blockNumber":[0-9]*'
```

## What this machine cannot do unattended

Its disk is encrypted and waits for a passphrase at boot. The
Wi-Fi card on the machine this was written from logs corrected
bus errors continuously; a cable would take the card and the
radio out of the path.
