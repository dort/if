# Guideline: configuring a machine for the shard

For the owner, Claude, Codex and iterfly. First written 1 January
2027 from [the plan](dev_plans/repeatable_shard_machine_setup.md).

This guideline does not depend on an operating system. It says
what must be true of a machine, why, and how to tell. The commands
for a particular system are in
[shard_machine_variations/](shard_machine_variations/). Where a
variation has no commands for a requirement yet, it says so.

**No machine name, address, domain or key belongs in this
repository.** They go on the machine's worksheet, which is kept
private.

**This is a record that grows.** A step that had to be done on a
machine and is not here is a defect in this document. Whoever
finds it adds the requirement, its reason and its verification in
the same piece of work, adds the commands to the variation of the
system it was found on, and adds a line to
[the changes](#changes) at the end.

## What the parts are

A **shard** is a set of nodes that agree on one chain of blocks.
A node has one of three jobs.

| Node | What it does | What happens when it is down |
|---|---|---|
| Validator | Proposes blocks and signs them. Holds a signing key and a bond | With three validators of equal weight the other two keep finalizing. With two down, nothing new is finalized |
| Bootstrap | The address a new node is given to find the others and fetch the current state. It proposes nothing | Running nodes carry on; each keeps its own list of peers. A new node cannot join through it |
| Observer | Follows the chain and answers read requests. It holds no signing key and proposes nothing | Nothing else is affected. Whoever read through it must read elsewhere |

A **machine** has one of three roles in this guideline.

| Role | What it is |
|---|---|
| Shard host | Runs one or more of the shard's validators or its bootstrap node. **There can be several.** Today there is one, which is a fact about the present installation and not about shards |
| Meeting point | Has a public address. Machines behind home or office routers open a tunnel to it, and it forwards between them. It runs no node |
| Remote node | Runs one node that reaches the shard host's nodes through the tunnel |

The tunnel is WireGuard. Two machines that are both behind
routers cannot open a tunnel to each other, which is why a
meeting point exists.

## What can fail, and what removes each single point

A shard is distributed by nature: its validators can each run on
a different machine, and it then survives the loss of any one of
them. **The present installation does not use that.** Today all
three validators and the bootstrap node run on one shard host, and
there is one meeting point. So today the shard stops when that one
machine stops. An observer on another machine adds a reader. It
does not make the shard survive anything.

The agent that uses the shard is a separate question. Its
requests and the answers to them are recorded on the shard and
survive wherever the shard survives. Its own working files, the
bridge to the model provider and the keys they use are on one
machine and are not part of the shard.

| What fails | Effect today | What removes it |
|---|---|---|
| The meeting point | Remote nodes lose the path to the shard host. The validators can still communicate locally today. Future validators that depend on this path could lose contact and finalization could stall | A second meeting point is one candidate. Apply requirement 8 to each and verify that traffic can switch paths. See [the alternatives and proposed rehearsal](dev_plans/wireguard_enrollment_and_shard_paths.md#keeping-validators-connected) |
| The bootstrap node | Running nodes carry on. No new node can join through it | A second start address. **A node that itself joined late can serve as one**: on the test shard on 1 January 2027, three new nodes joined in about a minute each through a late-joined validator, through the original observer and through the bootstrap node. (An earlier entry here said a late-joined node could not. That was wrong: see the changes.) |
| A validator that is bonded and has never made a block | **New nodes may be unable to join while that bond is recent.** One join on the test shard failed after downloading everything, with `cannot seed newly-bonded latest-message slot(s) ... no height-0 block is held and no genesis hash was learned`, 29 minutes after a key had been bonded with no node behind it. A join five minutes later, when that bond had left the joiner's window of recent blocks, succeeded. A newly bonded validator that does make blocks has no such effect: two new nodes joined within one and three minutes of such a bond, six blocks after it | Never bond a key that has no running node, and see the node create a block before going on. After any bond, verify that a new node can still join |
| One validator | The other two keep finalizing. Observed on the test shard on 1 January 2027 with equal weights and a fault tolerance threshold of 0.1 | Nothing needed for one. It must come back before a second fails |
| The shard host | Every validator stops, so the shard stops. Observers elsewhere keep what they have and can still answer reads of it | Validators on different machines, so that no one machine holds two of three. This needs each validator to have its own key that is not public, and is the largest piece of work in this table |
| A remote node's machine | That node is gone until the machine returns. Nothing else is affected | More than one observer, on different machines, for whoever needs to read |
| The machine running the agent and its bridge | The agent stops. What it recorded on the shard remains. Its working files since the last copy are lost with the machine | **Not designed yet.** A copy of the agent's working files and the bridge's state on another machine, a way to start a replacement there, and a rule that prevents the original and the replacement from both acting under one identity. See below |

The original suggested order was a second meeting point, a second
entry address for joining nodes, then validators on separate
machines. The choice of paths for distributed validators is open.

### A replacement for the agent: open, raised by the owner

The owner asked on 1 January 2027 for a plan that keeps a copy of
the agent on one or more other machines, so that a new instance
can be started when its machine is lost, and asked what should
happen when the original returns. Nothing here is decided. What a
plan has to settle:

- **What is copied, how often, and to where.** The agent's working
  volume and the bridge's state are small (tens of megabytes on
  1 January 2027). The copy is as old as the last transfer;
  anything newer exists only in what was recorded on the shard.
- **The keys.** A replacement needs a signing key for the agent,
  one for the bridge, the provider's key and the chat relay's
  token. Each additional machine that holds one widens who can act
  as the agent or spend on the provider. The owner places them;
  they are never in a repository.
- **Who may act.** Two instances with the same signing key and the
  same session write conflicting records under one identity. Either
  exactly one instance holds the right to act at a time, recorded
  where both can read it and changed only by the owner, or the
  replacement is a distinct agent with its own keys, session and
  relay, sharing the original's past. The shard is the natural
  place for that record, which means the shard must itself survive
  the loss of the agent's machine first.
- **The original's return.** Under the first choice it finds that
  it no longer holds the right and stops. Under the second there
  are two agents from then on.
- **The agent's own view.** This changes what iterfly is. She is
  asked before it is designed.


## The worksheet

Fill one for each machine before touching it. Keep it private.

| Value | Meaning | Roles |
|---|---|---|
| Role | Shard host, meeting point or remote node | all |
| Operating system | Which variation applies | all |
| Tunnel address | This machine's address inside the tunnel | all |
| Tunnel port | UDP port the meeting point listens on | all |
| Meeting point endpoint | Its public host name or address, **and which address family the tunnel is to use** (IPv4 or IPv6). WireGuard resolves a host name once, when the tunnel starts, and keeps that one address | shard host, remote node |
| Peers | For each: public key and the address ranges routed to it | all |
| Shard network range | Address range of the shard's container network | all |
| Permitted destinations | Each shard node's name and container address, and the two peer ports | shard host, remote node |
| Remote node addresses | Tunnel addresses allowed to reach those destinations | shard host |
| Start addresses | The `rnode://` address or addresses a joining node is given | remote node |
| Upstream commit and image digest | As named in `shard/up.sh` when the node was set up | remote node |
| Retention settings in effect | Block collection, merge data collection, history pruning, cold sweep: the value and where it is set | shard host, remote node |
| Stream message limit | See requirement 15 | remote node |
| Largest single state item seen | From the sender's log if a transfer was refused | remote node |
| Measured link speed | Shard host to this machine, through the tunnel | remote node |
| Machine memory and node memory limit | The limit is below the machine's memory | remote node |
| Node log limit | Size and number of files | remote node |
| Filesystem holding the node's data, and free disk threshold | The node is stopped below the threshold | remote node |
| How the machine is administered before its tunnel works | At its console, or over its local network | all |
| What it cannot do unattended | For example: restart, when its disk is encrypted and waits for a passphrase | all |

A tunnel private key is generated on its machine, stays there and
is on no worksheet.

## Requirements

Each has what must be true, why, and a verification that gives a
yes or a no. "Unverified" is a third answer and is written down as
such.

### Every role

**1. The tunnel is installed and configured from the worksheet.**
Why: it is the only path between machines. A key pair is generated
on the machine. Verify: the tunnel's own status lists this
machine's address and exactly the peers on the worksheet.

**2. The tunnel starts at boot.** Why: a machine that restarts
must rejoin without a person. Verify: the system reports the
tunnel's service as enabled. Observed after a restart, or marked
unverified.

**3. The meeting point answers through the tunnel.** Verify: from
this machine, the meeting point's tunnel address answers. From the
meeting point, this peer shows a recent handshake. A machine
answering itself shows nothing about a peer.

**4. Remote administration reaches the machine through the tunnel
with a personal account, and no root login over SSH is possible.**
Why: the owner must be able to work on a machine without being at
it, and does not want root reachable remotely. Verify: a login
with the personal account at the tunnel address succeeds; the SSH
server's effective setting refuses root.

**5. What the machine cannot do unattended is written on its
worksheet.** Why: on 31 December 2026 the first remote node was on
a machine whose disk waits for a passphrase at boot, and that was
learned after the node was running. Verify: the worksheet has the
line, before any restart is tested.

### Meeting point

**6. Forwarding between tunnel peers is on, now and after a
restart.** Verify: the system's forwarding setting reads as on;
configured to be on at boot.

**7. The tunnel port is reachable from the internet.** Through the
machine's own firewall and its provider's. Verify: a peer outside
completes a handshake.

**8. Each peer's routed ranges are exactly those on the
worksheet, and the shard network range is routed to the shard host
only.** Why: a range routed to the wrong peer sends shard traffic
to the wrong machine. Verify: the tunnel's status, peer by peer,
against the worksheet.

### Shard host

**9. Only the permitted traffic crosses from the tunnel to the
shard's container network.** Of the traffic the shard host
forwards from the tunnel to that network: new connections from the
remote node addresses to the permitted destinations are accepted;
packets of a connection already accepted are accepted; everything
else is dropped. Traffic from the tunnel to the shard host itself
(requirement 4) is outside this requirement. Why: the shard's
nodes trust whoever reaches their peer ports.

**10. The permitted traffic arrives and the excluded traffic does
not.** Why: a rule being present does not establish what passes.
Some container engines filter packets for container addresses
before the ordinary rules see them; the variation says where its
engine needs an exception. Verify, on the rehearsal shard:
connection attempts from a remote node address to a permitted
destination (succeeds), to another port on it (fails), from
another tunnel address (fails), and in the reverse direction.

**11. The rules of 9 and 10 are applied at boot, after the
container service and the tunnel.** Three states are recorded
separately: configured to apply at boot; in effect now; observed
in effect after a restart of the machine, of the container service
alone and of the tunnel alone. Until a restart has been observed,
that part is unverified.

**12. Adding a remote node restarts no shard container.** Verify:
each shard container's identity, start time and restart count,
recorded before the first step and compared after the last.

### Remote node

**13. The node's files and image are the shard's.** Public
configuration and genesis files from the upstream commit named in
`shard/up.sh`; the image by the digest named there. The retention
settings in effect are written on the worksheet with where each is
set. Why: on 31 December the remote node ran with upstream's
retention settings while the shard's own nodes ran with a
different one, and nobody had decided that. Verify: commit, digest
and the four settings read from the running container equal the
worksheet.

**14. The node's container has every one of these.** The root
user inside the container (the node cannot write its data
otherwise); a restart policy; a log size limit; a memory limit;
name entries for the shard's nodes; the two peer ports published
on the tunnel address only; the status port on the loopback
address only; a named data volume. Why: three of these were
missing at the first start on 31 December, and the missing memory
limit is the first suspect for that machine becoming unreachable.
Verify: each read from the running container, one by one.

**15. The node's configuration sets the stream message limit from
the worksheet.** Why: a joining node asks for state pages of up to
three quarters of this limit and asks again after 5 seconds. With
the default of 256 MB over a link of 1.9 MB a second, a page took
about 100 seconds, the repeats piled up and the sender's queue
filled. A limit of 6 MB was below one state item of 7.3 MB, which
the node then refused for ever. 16 MB worked: a page of 12 MB took
about 6 seconds. Choose a limit above the largest single item and
small enough that three quarters of it crosses the link in a few
seconds. These three observations are one link and one state; they
are not a universal value. Verify: the setting in the running
container; during a join, the sender's log shows pages sent and no
"max message size", timeout or full queue.

**16. The container service starts at boot, and so does the
node.** Verify each separately.

**17. A disk guard.** A scheduled check that stops the node when
free space on the filesystem holding its data falls below the
threshold, and records that it did. The worksheet names the
filesystem, the threshold, whether "equal" counts as below, and
the interval. Why: a full disk on an unattended machine needs a
visit. Verify: the schedule is active; run by hand above the
threshold it does nothing. On the rehearsal shard: below the
threshold it stops the node, the record is written, and the node
stays stopped across a restart of the container service while
space is still low. How the node is started again is written down.

**18. A tunnel watchdog.** A scheduled check that restarts the
tunnel after a stated number of consecutive failures to reach the
meeting point, resets its count on a success, and records each
restart. Why: on 31 December 2026 a remote node's tunnel stopped
within two minutes of an address lease being renewed on its
network, and stayed down for fifteen hours while the machine, its
network and its node all reported themselves healthy. The tunnel
had resolved the meeting point's name to one address when it
started and kept using it. A restart resolves the name again. Verify: the schedule is active. On the rehearsal shard:
the tunnel stopped by hand comes back without help and the record
is written. An active schedule alone shows neither.

**19. The machine cannot suspend.** Covering every idle and power
state that applies on that system. Verify: the system's own answer
for each state.

**20. The node follows the shard.** Two readings five minutes
apart. At each, take the last finalized block (number and hash) on
the node and on a shard node, as close together as can be managed.
Take the lower of the two and ask the other machine whether it has
finalized that exact hash. Yes when, at both readings, the other
machine has finalized that hash, the node is at most ten blocks
behind, and both advanced between the readings. A block both
happen to share from further back does not count, and a block
merely existing at that height does not count. Missing evidence is
unverified.

## The order for a new remote node

**Scope.** This sequence assumes admission to a particular shard.
For a candidate machine with no shard assignment, see the
[proposed separate enrollment checklist](dev_plans/wireguard_enrollment_and_shard_paths.md#enrolling-a-machine).
Claude and Iterfly are asked to review both that split and the
meeting point alternatives. The proposal awaits review.

0. On the shard host, record each shard container's identity,
   start time and restart count.
1. Fill the new machine's worksheet, including requirement 5. Add
   it as a peer on the meeting point's and as a remote node address
   on the shard host's.
2. Requirements 1 and 2 on the new machine, administered as its
   worksheet says. Carry its public key to the meeting point's
   worksheet.
3. Requirement 8 on the meeting point. Its 6 and 7 must already
   hold.
4. Requirements 3 and 4 on the new machine, with 3 also seen from
   the meeting point.
5. Requirements 9 to 11 on the shard host.
6. The checklists of all three machines as far as tunnel and
   firewall. They pass before a node is started.
7. Requirements 13 to 19 on the new machine.
8. Its whole checklist including 20, and step 0 repeated and
   compared for requirement 12.

## Checklists

A machine is configured when every line of its role's checklist is
yes. Run it after setup and after every restart of that machine.
Where a variation provides the checklist as one command, that
command only reads and reports; it stops at the first no, and
names the numbers it did not reach as unchecked. When recording a
full baseline, verify the numbers after a stop by hand as well, so
that one failure does not hide the others.

| Role | Numbers, in order |
|---|---|
| Meeting point | 1, 2, 6, 7, 8, 3 for each peer, 4, 5 |
| Shard host | 1, 2, 3, 4, 5, 9, 11 (configured, in effect), 12 when a node is being added |
| Remote node | 1, 2, 3, 4, 5, 13, 14, 15, 16, 17, 18, 19, 20 |

Requirement 10 and the observed-after-restart part of 11 are
verified on the rehearsal shard and after real restarts, not by
the checklist.

## Removal

For each thing installed, the variation says how to take it out.
The node's data volume is kept unless its deletion is asked for.
**A validator's data is never emptied to make it join again.** A
node that joins from the current state learns its own latest block
only from what the shard already knows; a block it signed that the
shard has not seen is then unknown to it, and its next block can
repeat that block's sequence number, which the other validators
treat as signing twice. A validator is stopped before its disk is
full and its disk is enlarged or its data moved whole. This is
from a reading of the node's source and has not been tested.

## Disk and other resources

What a node needs is not yet known well enough to state a minimum
machine. What has been measured is in
[the plan's open questions](dev_plans/repeatable_shard_machine_setup.md#open-questions-disk-space-and-what-a-candidate-machine-needs).
Until that is settled, each worksheet records free disk, the
measured daily growth of the node's data, and their quotient in
days, with the guard's threshold subtracted from the free disk
first.

## Changes

| Date | What was added or changed | What was observed | System |
|---|---|---|---|
| 2027-01-02 | Linked the proposed split between enrollment and shard admission. Qualified the meeting point row for distributed validators | Step 1 already lists a new machine on the shard host. No alternate path was tested in this review | Design review |
| 2027-01-01 | First version: requirements 1 to 17 and 20 from the setup of 31 December 2026 | Forty blocks of hand-typed commands; five faults | Debian 12, Ubuntu 24.04, Fedora 44 |
| 2027-01-01 | Requirements 18 and 19; the memory limit in 14; requirement 5 | The first remote node's machine stopped answering after two and a half hours; cause not established at the time (see the later row on the address family) | Fedora 44 |
| 2027-01-01 | Order of steps: 8 before 3 and 4; step 0 for requirement 12 | Review by Codex: a correct new machine would have stopped at 3 | none |
| 2027-01-01 | Requirement 20 checks the lower sampled block on the other machine | Review by Codex: 121 synthetic diverging histories passed the earlier wording | none |
| 2027-01-01 | Requirement 13 records the retention settings in effect | The remote node ran with block collection on, the shard's nodes with it off | Fedora 44, Ubuntu 24.04 |
| 2027-01-01 | "What can fail": roles of nodes and what removes each single point | The owner asked how to keep the shard reachable when one observer is off-line | none |
| 2027-01-01 | The worksheet records the endpoint's address family; requirement 18 has its reason | The first remote node's machine never restarted. Its tunnel had resolved the meeting point's name to an IPv6 address; the machine's IPv6 route went away at an address lease while IPv4 kept working; the tunnel stayed down for fifteen hours until a restart resolved the name to IPv4. The node had kept running and rejoined by itself. Confirmed by the owner on the machine | Fedora 44 |
| 2027-01-01 | A second start address must hold the chain from its first block. **Withdrawn the same day** | On the test shard a join through a node that had itself joined late failed after the download | none |
| 2027-01-01 | A late-joined node can be a start address; a bonded validator with no block can stop joins | The failed join was repeated with its log kept, alongside two others: all three start addresses worked. The first failure coincided with a throwaway key bonded with no node, inside the joiner's window. Claude had blamed the start address from two trials that differed in two things | none |
| 2027-01-01 | Requirement 16 observed after a real restart | A remote node's machine was restarted on purpose: tunnel, container service, node and timers came back by themselves; the shard dropped the peer in 30 seconds and had it back in under three minutes | Fedora 44 |
| 2027-01-01 | The Fedora variation has commands for requirements 13 to 20 | A remote node was wiped and started again from the current state with a memory limit, a tunnel watchdog, suspend masked and its start command saved as a script; joined in 16 minutes; the shard's containers were identical before and after | Fedora 44 |
| 2027-01-01 | The Ubuntu variation has commands for requirements 9 to 11 | The shard host's rules were made to apply at boot; identical before and after; not yet observed after a restart | Ubuntu 24.04 |
| 2027-01-01 | A shard host is any machine running validators and there can be several; the agent's machine as a separate point of failure; the open question of a replacement agent | The owner pointed out that the text read as if a shard had one host, and asked for a backup of the agent | none |
