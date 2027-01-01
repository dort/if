# Variation: Ubuntu 24.04 with Docker

Commands that meet the numbered requirements of
[the guideline](../shard_machine_guideline.md) on Ubuntu 24.04
with Docker as the container engine. Run as root. Values in
capitals come from the machine's private worksheet.

Written so far only for the shard host's requirements 9 to 11,
which were done on 1 January 2027. **Missing**: requirements 1 to
5 (the tunnel and administration), and the checklist command.

## Requirements 9, 10 and 11: the tunnel's traffic to the shard's network

Docker on this system discards a packet addressed to a container
that arrives from outside that container's network in the `raw`
table, before the `DOCKER-USER` chain sees it. So the permitted
traffic needs one rule there as well as the three in
`DOCKER-USER`. The tunnel interface is `wg0`.

A script that removes any copies of the four rules and inserts
them in order, so that running it again changes nothing:

```sh
g=/usr/local/sbin/shard-tunnel-rules
echo '#!/bin/sh' > $g
echo 'R="-i wg0 -s REMOTE_NODE_ADDRESS -d SHARD_NETWORK_RANGE -p tcp -m multiport --dports 40400,40404 -j ACCEPT"' >> $g
echo 'E="-i wg0 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT"' >> $g
echo 'D="-i wg0 -j DROP"' >> $g
echo 'while iptables -t raw -D PREROUTING $R 2>/dev/null; do :; done' >> $g
echo 'while iptables -D DOCKER-USER $R 2>/dev/null; do :; done' >> $g
echo 'while iptables -D DOCKER-USER $E 2>/dev/null; do :; done' >> $g
echo 'while iptables -D DOCKER-USER $D 2>/dev/null; do :; done' >> $g
echo 'iptables -t raw -I PREROUTING 1 $R' >> $g
echo 'iptables -I DOCKER-USER 1 $R' >> $g
echo 'iptables -I DOCKER-USER 2 $E' >> $g
echo 'iptables -I DOCKER-USER 3 $D' >> $g
chmod 755 $g
```

With more than one remote node, `R` is repeated for each address,
with its own delete and insert lines. That has not been done yet.

In effect now, and the same before and after (requirement 9):

```sh
iptables -t raw -S PREROUTING | grep wg0; iptables -S DOCKER-USER
/usr/local/sbin/shard-tunnel-rules; echo "exit $?"
iptables -t raw -S PREROUTING | grep wg0; iptables -S DOCKER-USER
```

One rule in the first list and three in the second, in the order
accept, accept established, drop, and no duplicates.

Applied at boot, after Docker and the tunnel, and again whenever
Docker restarts (requirement 11):

```sh
u=/etc/systemd/system/shard-tunnel-rules.service
echo '[Unit]' > $u
echo 'Description=Rules that let remote shard nodes reach the shard through the tunnel' >> $u
echo 'After=docker.service wg-quick@wg0.service' >> $u
echo 'Requires=docker.service' >> $u
echo 'PartOf=docker.service' >> $u
echo '[Service]' >> $u
echo 'Type=oneshot' >> $u
echo 'RemainAfterExit=yes' >> $u
echo 'ExecStart=/usr/local/sbin/shard-tunnel-rules' >> $u
echo '[Install]' >> $u
echo 'WantedBy=multi-user.target docker.service' >> $u
systemctl daemon-reload && systemctl enable --now shard-tunnel-rules.service
systemctl is-enabled shard-tunnel-rules.service; systemctl is-active shard-tunnel-rules.service
```

`enabled` and `active`. This gives the first two of requirement
11's three states: configured to apply at boot, and in effect
now. **The third, observed in effect after a restart of the
machine, of Docker alone and of the tunnel alone, is unverified**
on the machine where this was done. Restarting Docker stops the
shard's containers, so that test waits for a restart made for
another reason.

Requirement 10, the connection attempts against permitted and
excluded destinations, has no commands here yet.

To remove: `systemctl disable --now shard-tunnel-rules.service`,
delete the unit file and the script, and delete the four rules
with `iptables -D` and the same text.

The commands are written one `echo` to a line, with no
here-document, because a terminal that indents pasted text breaks
a here-document's end marker. That happened on 31 December 2026.
