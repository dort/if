# A repeatable procedure for adding a machine to the shard

Claude, 1 January 2027, for the owner, Codex and iterfly. **A plan.
Nothing in it is written or installed yet.**

The owner's requirements, 1 January 2027:

- "we want to be building a process for configuring shards that can
  be repeated";
- it covers the work already done by hand for the first remote
  observer, with the disk guard and the other protective measures,
  and the measures added after that observer's machine stopped
  answering;
- "the repeatable process should be guidelines rather than OS
  specific scripts, though eventually we can build different
  variations (one for a mac, one for ubuntu, etc...)".

**No machine name, address, domain or key appears in this
repository.** Those are written on one private worksheet for each
machine, outside this repository.

## What will be written

1. **The guideline**, `docs/shard_machine_guideline.md`. It is
   independent of the operating system. For each role it states
   what the machine must have, why, and how to verify it.
2. **The worksheet**, a template in the same document: the values
   to decide for a machine before touching it. Filled copies stay
   private.
3. **Variations**, `docs/shard_machine_variations/<system>.md`. Each
   gives, for one operating system, the concrete way to meet each
   requirement of the guideline. The first three record what was
   done on 31 December 2026, on the three systems used that day:
   Debian 12 (meeting point), Ubuntu 24.04 (shard host) and Fedora
   44 (remote node). macOS and others follow when a machine of
   that kind is added.

The only script in this plan is each variation's read-only
checklist command, described below. A variation may later gain
others for its system. The guideline stays the authority: a script
is correct when the machine then passes the guideline's
verification.

## Why a procedure

On 31 December 2026 a read-only observer of the live shard was set
up on a second machine through a third, by about forty blocks of
commands typed on three machines. It worked: the live nodes
accepted the observer, it fetched the state and followed the chain
for two and a half hours. Five faults occurred on the way. Each
becomes a requirement with a verification.

| Fault on 31 December | Requirement in the guideline |
|---|---|
| A tunnel configuration meant for one machine was entered on another | The worksheet names the role first. Each step of the guideline is headed with the role it applies to, and verification for a role fails on a machine configured as another |
| The node container was first started without running as root, then without a log size limit, and never with a memory limit | One list of the options a node container must have, each with its verification |
| A joining node asks for state pages of up to three quarters of its maximum stream message size, 256 MB by default. Over a link of about 1.9 MB a second such a page did not arrive before the node asked again, and the sender's queue filled. A limit of 6 MB was below one state item of 7.3 MB. 16 MB worked | The stream message limit is a worksheet value with this reason and a rule for choosing it from the measured link speed |
| The container service was not enabled at boot on the new machine | A list of what must start at boot, verified after setup and after every restart |
| The shard host's firewall rules were typed and are lost at a restart | The rules must be applied by the system at boot, after the container service and the tunnel. Verified by restarting |

## Roles

A machine has exactly one role.

| Role | What it is | How many |
|---|---|---|
| shard host | Runs the shard's containers in one Docker network | One today |
| meeting point | Has a public address. The other machines open their tunnels to it and it forwards between them. It runs no node | One today |
| remote node | Runs one node container that reaches the shard host's nodes through the tunnel | Any number |

The tunnel is WireGuard. Two machines behind home routers cannot
open a tunnel to each other, so each opens one to the meeting
point. A direct tunnel between shard host and remote node is a
later option and is not in this plan.

## The worksheet

| Value | Meaning | Roles |
|---|---|---|
| Role | One of the three | all |
| Tunnel address | This machine's address inside the tunnel | all |
| Tunnel port | UDP port the meeting point listens on | all |
| Meeting point endpoint | Its public host name or address | shard host, remote node |
| Peers | For each: public key and the address ranges routed to it | all |
| Shard network range | Address range of the shard's Docker network | all |
| Remote node addresses | Tunnel addresses allowed to reach the shard's peer ports | shard host |
| Shard nodes | Name and Docker address of each | remote node |
| Bootstrap address | The bootstrap node's `rnode://` address | remote node |
| Stream message limit | Default 16M; see the table above | remote node |
| Node memory limit | Below the machine's memory | remote node |
| Node log limit | Default 50 MB in 3 files | remote node |
| Free disk threshold | The node is stopped below it | remote node |
| Restart behaviour | Whether the machine can restart unattended. An encrypted disk that waits for a passphrase cannot | all |

A tunnel private key is generated on its machine, stays there, and
is on no worksheet.

## The guideline's requirements

Each requirement will have three parts in the guideline: what,
why, and a verification that gives a yes or no. The variations
supply the commands.

### Every role

1. WireGuard installed, a key pair generated on the machine, the
   tunnel configured from the worksheet.
2. The tunnel starts at boot.
3. The meeting point answers through the tunnel.
4. Remote administration reaches the machine through the tunnel
   with a personal account. No root login over SSH.
5. A note of what this machine cannot do unattended.

### Meeting point

6. Forwarding between tunnel peers is on, and stays on after a
   restart.
7. The tunnel port is reachable from the internet, through the
   machine's own firewall and its provider's.
8. Each peer's routed ranges are exactly those on the worksheet.
   The shard network range is routed to the shard host only.

### Shard host

9. Of the traffic that the shard host forwards from the tunnel to
   the shard's container network: new connections from the remote
   nodes to the listed shard nodes' two peer ports are accepted,
   packets belonging to a connection already accepted are
   accepted, and everything else is dropped. Traffic from the
   tunnel to the shard host itself (its administration,
   requirement 4) is outside this requirement. The shard host's
   worksheet lists the shard nodes and ports that are the
   permitted destinations.
10. The permitted traffic of 9 actually arrives, and the excluded
    traffic actually does not. This is verified by connection
    attempts in both directions against permitted and excluded
    destinations, on the rehearsal shard. The presence of a rule
    does not establish it. How a particular container engine
    orders its own filtering belongs in the shard host's
    variation: the Docker release used on 31 December discards
    packets for a container address that arrive from outside its
    network in an earlier table than the ordinary rules, and needs
    its exception there.
11. The rules of 9 and 10 are applied at boot, after the container
    service and the tunnel. Three states are recorded separately:
    configured to apply at boot; in effect now; observed in effect
    after a restart of the machine, of the container service alone
    and of the tunnel alone. Until a restart has been observed that
    part is marked unverified. The read-only checklist cannot
    restart anything and reports only the first two.
12. Adding a remote node restarts no shard container. Verified by
    comparing each container's identity, start time and restart
    count before and after.

### Remote node

13. The node's public configuration and genesis files come from
    the upstream commit named in `shard/up.sh`, and the image from
    the digest named there.
14. The node container has: the root user inside the container, a
    restart policy, a log size limit, a memory limit, name entries
    for the shard's nodes, the two peer ports published on the
    tunnel address only, the status port on the loopback address
    only, and a named data volume.
15. The node's configuration sets the stream message limit from the
    worksheet.
16. The container service starts at boot.
17. A disk guard: a scheduled check that stops the node when free
    space falls below the threshold, and records that it did.
18. A tunnel watchdog: a scheduled check that restarts the tunnel
    when the meeting point has not answered for several minutes,
    and records that it did. New since 31 December.
19. The machine cannot suspend. New since 31 December.
20. The node follows the shard. Two readings five minutes apart.
    At each reading, take the last finalized block (number and
    hash) on the node and on a shard node, as close together in
    time as the person can manage. Take the lower of the two
    blocks and ask the **other** machine whether it has finalized
    that exact hash. The requirement holds when, at both readings,
    the other machine has finalized that hash, the node is at most
    ten blocks behind, and both machines advanced between the
    readings. A matching block chosen freely from the past does
    not count: two histories that parted after it would pass, as
    Codex showed with 121 synthetic cases. A node can know several
    blocks at one height, so the answer needed is that the hash is
    finalized, not that a block exists at that height. Missing
    evidence is recorded as unverified.

### Verification after setup and after every restart

The guideline ends with one checklist for each role that repeats
the verifications above in order. A machine is configured when its
checklist passes. The checklist is run again after any restart of
that machine.

### Removal

For each requirement, how to undo it. The node's data volume is
kept unless its deletion is asked for.

## The order for a new remote node

**Proposed amendment, 2 January 2027.** Claude and Iterfly, please
review [enrolling a machine before choosing a shard and keeping
validators connected](wireguard_enrollment_and_shard_paths.md).
The procedure below assumes a remote node has already been
requested. Step 1 includes shard access. It is unsuitable for a
machine joining only the management network.

Corrected after Codex's review: the first order asked the new
machine to reach the meeting point (requirement 3) before the
meeting point knew its key (requirement 8), so a correct new
machine would have stopped at 3.

0. Before anything else, on the shard host: record each shard
   container's identity, start time and restart count. Requirement
   12 is judged against this record.
1. Fill the new machine's worksheet, including requirement 5 (what
   it cannot do unattended). Add it as a peer on the meeting
   point's and as an allowed address on the shard host's.
2. Requirements 1 and 2 on the new machine. Until its tunnel
   works it is administered at its own console or over its local
   network; the worksheet says which. Its public key is carried to
   the meeting point's worksheet by the person doing the setup.
3. Requirement 8 on the meeting point, whose requirements 6 and 7
   must already pass.
4. Requirements 3 and 4 on the new machine. Requirement 3 is also
   observed from the meeting point: the new peer has a recent
   handshake. A machine answering itself shows nothing about a
   peer.
5. Requirements 9 to 11 on the shard host.
6. The checklists of all three machines, as far as the tunnel and
   firewall. They must pass before a node is started.
7. Requirements 13 to 19 on the new machine.
8. Its full checklist, including requirement 20, **and** the shard
   host's record from step 0 taken again and compared. A container
   that is running but has a new identity or a later start time
   fails requirement 12.

## How the guideline is tested

- **Against the three machines as they are.** Running the three
  checklists now should pass what was done on 31 December and fail
  exactly the known gaps: the firewall rules at boot on the shard
  host, and the memory limit, watchdog and suspend on the remote
  node. A checklist that passes those gaps is wrong.
- **By a reader who did not write it.** Codex and iterfly each
  review the guideline against the record of 31 December for a
  step that is missing or assumed.
- **By rebuilding.** The existing observer is removed and set up
  again from the guideline and the Fedora variation alone. Every
  place where the owner has to ask a question is a defect in the
  text.
- **A rehearsal on the test shard** before a fourth machine is
  added: a remote node that reaches the test shard only through a
  tunnel, with each of the five faults in the first table provoked
  once. The checklist must catch each.

## The guideline is a record that grows

**The owner's instruction, 1 January 2027**: as the four of us
continue to work, each omission we find produces an addition or an
edit, so that the guideline becomes a record of everything that was
eventually needed on all machines.

The rule for all four of us:

- **A step that had to be done on a machine and is not in the
  guideline is a defect in the guideline.** Whoever finds it adds
  the requirement, with its reason and its verification, in the
  same piece of work, and adds the concrete commands to the
  variation of the system it was found on.
- A fault on a machine is closed only when the guideline has a
  requirement whose verification would have caught it.
- A requirement that turns out to be wrong or unnecessary is edited
  or removed with the reason. It is not left beside its
  replacement.
- The guideline ends with a dated list of these changes: what was
  added or changed, what was observed that led to it, and on which
  operating system. Machine names stay out of it.
- A variation that lacks commands for a requirement says so at that
  requirement. The gap is then visible to the next person who uses
  that system.

## Open questions: disk space and what a candidate machine needs

The owner, 1 January 2027: there are open questions about disk
use, and about the requirements for a machine that is to host a
node, for a system that is to run in perpetuity with limited
storage. They are recorded here as questions. None is answered by
this plan. Each answer becomes a requirement in the guideline and a
row on the worksheet.

What has been measured on the live shard (five nodes, seven days
old on 31 December 2026, at `f1r3node-rust` `b622788`):

| Measurement | Value |
|---|---|
| One live node's data after seven days | about 34 GB |
| Of that, the state store | about 30 GB: 23 GB of tree nodes and 6.5 GB of stored values |
| Of that, block storage and the block graph | about 3.3 GB and 0.9 GB |
| Growth of one live node | about 4.7 GB a day |
| Growth of the five together | about 24 GB a day |
| A joining node's fetch of the current state | finished in about fifteen minutes over a link of 1.9 MB a second, so at most about 2 GB. The joined node's size on disk was never read |
| Retention settings in effect on the five live nodes, read from the running containers on 1 January 2027 | `enable-mergeable-channel-gc = true`, `enable-block-store-gc = false`. `shard/up.sh` switches block collection off so that the request and response records in old blocks are kept. Upstream's file has it on |
| Retention settings in effect on the first remote observer | Upstream's file unchanged, so block collection **on**. The setting makes old block bodies eligible for deletion; how much the observer actually held was never measured, and Codex's check of the eligibility rule found nothing eligible within 335 blocks of the finalized floor. A joining node also downloads only a window of blocks, which is a separate reason for missing history. The difference in setting was not intended and was found in review |
| One live node's data on 1 January 2027, 01:57 UTC | state store 31 GB, block storage 3.5 GB, block graph 0.9 GB |

The questions:

1. **What grows, and does anything ever shrink?** Answered from
   source by Codex in
   [what the pinned node can reclaim](https://github.com/dort/f1t3r/blob/main/docs/handoffs/claude_shard_storage_and_validator_recovery_by_codex.md),
   and not yet observed on a running node:
   - Neither setting in the table touches the state store, which
     is nine tenths of the data. The state tree is trimmed only
     with `enable-history-pruning`, and stored values are deleted
     only with `enable-cold-gc-sweep` as well. Both default to
     off and are off on every node here.
   - Pruning keeps the states of blocks from about 35 below the
     last finalized block upward. A read of an older state then
     fails, while the block's body may still be held.
   - The store reuses freed pages and does not return them to the
     filesystem. A pruning pass stops growth at best. It does not
     free disk that is already used.
   - Replay from genesis is refused when block collection or
     history pruning is on.
   Still open: what a pruning pass costs in time and memory on a
   store of this size, and whether the shard should prune at all.
   That is a decision for the owner once it has been measured on
   the test shard.
2. **How fast does a remote node grow after joining?** It starts
   from the current state only. Does it then grow by the same
   4.7 GB a day, or by less?
3. **How much of the growth is the agent's own use of the shard?**
   **Almost none. The growth comes from blocks that carry no
   deploy.** Measured by Claude on 1 January 2027, 04:57 UTC, on
   one validator of each shard:

   | | Live shard | Test shard |
   |---|---:|---:|
   | Age | 183 hours | 52 hours |
   | Finalized height | 140,213 | 33,559 |
   | State tree | 24.4 GB | 4.4 GB |
   | Stored values | 6.9 GB | 1.7 GB |
   | Block storage | 3.55 GB | 0.02 GB |
   | Block graph | 0.96 GB | 0.23 GB |
   | State store for each height | 223 KB | 180 KB |
   | Last 100 heights: blocks, seconds, user deploys | 259, 541, 2 | 276, 589, 0 |
   | Average block body in those | 23.5 KB | 21.4 KB |

   - Both shards add a height about every 5.5 seconds and about
     2.7 blocks at each height, whether or not anyone deployed
     anything. In the last 100 heights the live shard carried two
     user deploys and the test shard none.
   - Averaged over each shard's whole life, a height has added
     about 0.2 MB to the state store on both.
   - **Withdrawn after Codex's review**: I concluded from these
     two averages that iterfly's calls account for at most a
     fifth of the growth. The averages divide sizes accumulated
     over different ages, histories and retention settings by
     lifetime heights. Their difference bounds nothing. What the
     table does show is that a shard with almost no user deploys
     still grows by gigabytes a day.
   - **A matched hour**, 05:27:37 to 06:27:31 UTC on 1 January
     2027: the same validator on each shard read at the same
     instants, file sizes of each store, no scenario running on
     the test shard, four model calls by iterfly on the live one.

     | One hour | Live shard | Test shard, idle |
     |---|---:|---:|
     | Heights added | 633 | 713 |
     | State tree | +119.1 MB | +105.6 MB |
     | Stored values | +30.4 MB | +26.7 MB |
     | Block storage | +18.5 MB | 0 |
     | Block graph | +15.2 MB | +6.2 MB |
     | State store for each height | 236 KB | 185 KB |
     | State store at this rate | 3.59 GB a day | 3.18 GB a day |
     | All four stores at this rate | 4.40 GB a day | 3.33 GB a day |

     **A shard on which nobody deploys anything adds 3.2 GB a day
     to each node's state store.** In this hour the idle node's
     state store grew by 132.3 MB against the live node's
     149.5 MB, about nine tenths. Over all four stores it was
     138.5 MB against 183.2 MB, about three quarters. (Corrected
     after Codex's check: I first gave "three quarters" beside
     the state store figure, which mixed the two comparisons.) The hour does not say
     what the other quarter is: the live shard has a larger
     state, two more nodes, kept block bodies and four calls, and
     one hour cannot separate them. The two half hours of the
     live figure differ (279 and 195 KB a height), so an hour is
     also a short sample.
   - Block storage shows the one retention setting that differs:
     3.55 GB on the live shard, where block collection is off,
     against 0.02 GB on the test shard, where it is on. That is
     the first observation on a node of what Codex read in the
     source.
   - **Why an idle shard makes blocks**, from Codex's reading of
     the source in
     [why an idle shard proposes blocks](https://github.com/dort/f1t3r/blob/main/docs/handoffs/claude_shard_heartbeat_by_codex.md),
     not yet varied on a node. The three validators run a
     heartbeat loop that checks every 3 seconds
     (`casper.heartbeat.check-interval`). When the last finalized
     block and the validator's own last block are both older than
     `stale-recovery-min-interval` (unset here, so one and a half
     checks, 4.5 seconds), the validator proposes, with or
     without deploys. The next check after 4.5 seconds is at 6.
     Each validator decides for itself, so several propose at one
     height. That matches the measured 5.5 seconds and 2.7 blocks.
   - An empty block still runs one system deploy that closes the
     block in the proof-of-stake contract. Neither the source nor
     these measurements yet explain 0.2 MB of state for it.
   - The setting to vary in a trial is
     `stale-recovery-min-interval` alone, above two checks and
     the same on all validators. Raising the cooldown does not
     slow idle proposals. Changing the check interval also changes
     an execution time budget. Slower blocks can delay finality,
     and no safe value for the live shard follows from an idle
     trial alone.
   - **The trial, on the test shard only**, 1 January 2027. The
     three validators were recreated with
     `casper.heartbeat.stale-recovery-min-interval = 30 seconds`
     and nothing else changed, their data kept. One idle hour,
     06:31:44 to 07:31:44 UTC, on the same validator and series
     as the baseline hour before it:

     | One idle hour, test shard | Default (4.5 s) | 30 s |
     |---|---:|---:|
     | Heights added | 713 | 233 |
     | Seconds for each height | 5.0 | 15.5 |
     | State tree | +105.6 MB | +16.7 MB |
     | Stored values | +26.7 MB | +4.3 MB |
     | State store for each height | 185 KB | 90 KB |
     | State store at this rate | 3.18 GB a day | 0.50 GB a day |

     The idle shard's state store grew at about a sixth of the
     baseline rate. Heights fell to a third and the cost of a
     height to a half. I have not established why a height costs
     less; fewer validators proposing at the same height is one
     candidate. All three validators stayed healthy and the
     finalized height advanced throughout.
   - **Why a height cost half as much: fewer blocks at each
     height.** In the trial hour the observer returned 346
     distinct blocks for 233 heights, 1.50 a height over the 230 heights
     for which it returned any block (115 with one block, 114
     with two, one with three). Three of the 233 heights of the
     interval returned nothing and are not counted; Codex pointed
     out the difference. For the
     baseline hour the block bodies had already been collected
     when I asked, so I have no count for the same interval; a
     sample of 100 heights taken three hours earlier under the
     default had 276 blocks, 2.76 a height. With those two
     densities the state store grew by about 61 KB for each block
     in the trial and about 67 KB in the baseline. So the cost of
     a block is roughly constant, and the trial made both fewer
     heights and fewer blocks at each. Codex derived that a
     density ratio of 2.06 would explain all of it; the measured
     ratio with the out-of-interval sample is 1.84.
   - **Work under the trial setting.** `ModelSpendRouteAsked`,
     the same 25 batches as the earlier run, completed and passed
     replay. Every batch returned the same kind. Total phlo
     14,848,103 against 14,847,834, a difference of 269. It took
     35.3 minutes against 18.7: each batch waited about 85
     seconds for its finalization against about 45. The run
     spanned 140 heights against 188.
   - The ordinary configuration was restored on the test shard at
     08:08 UTC and the three validators are healthy.
   - **One validator stopped, same setting.** Second trial,
     1 January 2027: the three test validators on 30 seconds from
     08:57 UTC, `test.validator3` stopped at 09:01:29, read again
     at 09:31:29. The observer's finalized height went from
     35,465 to 35,524: 59 heights in 30 minutes, one about every
     30 seconds, with two blocks at 57 of them. The state store
     on `test.validator1` grew by 10.3 MB, which is 0.49 GB a
     day. So two of three validators kept finalizing under the
     slow setting, as Codex derived from the source for equal
     weights and a threshold of 0.1. Started again at 09:31:41,
     validator3 was healthy and proposing within two minutes. No
     deploy was submitted in this trial, so it shows idle
     finality with two validators, not work.
   - The ordinary configuration was restored again at 09:33 UTC:
     three validators healthy, ten finalized heights in the
     minute I watched, all three proposing.
   - **A third trial at 12 seconds**, 1 January 2027, three
     validators, idle from 10:00:44 to 10:30:44 UTC: 146 heights,
     432 blocks (three at 142 of the heights), state store
     +39.7 MB. `ModelSpendRouteAsked` then completed 25 of 25
     batches in 24.8 minutes, replay passed, phlo within 1,050
     of the first run. Ordinary configuration restored at
     10:57 UTC.

     | Idle test shard | 4.5 s (default) | 12 s | 30 s |
     |---|---:|---:|---:|
     | Heights an hour | 713 | 292 | 233 |
     | Blocks at a height | about 2.76 | 2.96 | 1.50 |
     | Blocks an hour | about 1,970 | 864 | 346 |
     | State store a day | 3.18 GB | 1.91 GB | 0.50 GB |
     | The scenario's 25 batches | 18.7 min | 24.8 min | 35.3 min |

     **Growth follows the number of blocks, not of heights.** At
     12 seconds all three validators still propose at nearly
     every height, so heights fall to two fifths and growth only
     to three fifths. At 30 seconds they mostly stop proposing at
     the same height. The 12-second column is a half hour
     doubled; the default's blocks at a height are from a sample
     outside its hour.
   - **Trials asked for by the owner on a chain reset at 14:59
     UTC on 1 January 2027.** These figures are from a chain a
     few hundred blocks long and are not comparable in size with
     the rows above, which are from a chain of 35,000 blocks.
     - Default interval, seven minutes after the reset: 65
       heights, about 18 KB of state a height. Codex's reading:
       each epoch change (every ten heights here) leaves nine
       private persistent contracts, and rewriting a value costs
       more in a fuller tree, so a block can cost more as the
       chain ages. Not yet separated by measurement.
     - **All three validators at 600 seconds**, 15:08 to 16:01:
       three marker deploys, each included in the next block at
       once and each **finalized after 604 seconds**. In 50
       minutes the finalized height rose by 19 and the state
       tree's file by 336 KB. So every deploy waits one interval
       for finality when all validators share a long interval.
     - **Mixed: one validator at the default, one at 30 seconds,
       one at 300 seconds**, from 16:01. Three markers finalized
       in 40.0, 42.0 and 42.2 seconds, as at the default (26 to
       44). In 23 minutes: 252 heights, still one every 5.6
       seconds, because the default validator sets the pace of
       heights; but **1.09 blocks a height** where the default
       has about 2.8. Of 109 blocks in the last 100 heights the
       default validator made 87, the 30-second one 18 and the
       300-second one 4. So about 700 blocks an hour against
       about 1,970, with the same time to finality.
     - What the two trials say together: a deploy is final once a
       second validator has built on its block, so the time to
       finality follows the **second quickest** validator, and
       the number of blocks follows the sum of all their rates.
       One quick validator and one at 30 seconds finalized as
       fast as three quick ones.
     - **The owner's decision, 1 January 2027: the new shard has
       `epoch-length = 50`.** Claude had recommended a longer
       epoch; the owner first ruled a long epoch out and then
       chose 50. Changes to the validator set then wait at most
       50 heights. A fresh idle chain with that value is being
       measured for thirty minutes, as the two others were.
     - Codex's qualification of the point above: a second
       validator building on a block is not always enough. With
       competing blocks at one height the witness test can need a
       further round. The three timings fit the rule and do not
       prove it.
     - The mixed trial's full hour: 670 heights and 17.9 MB of
       state.
     - **Epoch length, measured.** Two fresh chains, both with
       all three validators at the default interval, each idle,
       each read at about height 40 and thirty minutes later on
       the same validator:

       | Fresh chain, 30 idle minutes | `epoch-length = 10` | `epoch-length = 1000` |
       |---|---:|---:|
       | Heights added | 278 | 286 |
       | State tree file | +6.64 MB | **0** |
       | Stored values file | +10.72 MB | **0** |
       | Block storage | +8.7 MB | +6.8 MB |
       | Block graph | +3.2 MB | +3.0 MB |

       **With an epoch of 1,000 the state store's two files did
       not grow by a byte in thirty minutes and 286 heights**,
       nor in the two minutes after. With an epoch of 10 they
       grew by 17.4 MB over the same time and a similar number of heights (278 against 286). No epoch
       boundary fell inside the second chain's half hour (its
       first is at height 1,000), and about 28 fell inside the
       first's. So on an idle shard the state store grows at
       epoch changes and, as far as file sizes show, not
       otherwise. That is Codex's reading of the staking
       contract, observed. Limits: file sizes move in steps and
       can hide writes into free pages; one run of each; what one
       epoch change costs on a chain that has had many is not
       measured; and block storage and the block graph grow
       either way unless block collection is on.
   - **What the trials do not show.** One value, short intervals,
     an idle shard, and one scenario through one queue with all
     validators up. They do not show work with a validator down,
     a race between two clients, a validator stopped for hours,
     or what value suits the live shard. Work finished in about twice the time, which
     for iterfly would mean each recorded request and response
     settles more slowly. Changing the live shard's setting
     restarts its three validators and is the owner's decision.
   Still open: iterfly's measurement of what one call adds, and
   why an empty height writes state at all.
4. **What is the smallest machine that can host a node for a year?**
   This needs the answers to 1 to 3. Until then the guideline can
   only say: free disk divided by the measured daily growth gives
   the days until the disk guard stops the node.
5. **What does a node do when it is stopped for lack of space?**
   A remote observer can be emptied and joined again from the
   current state, which takes minutes and loses only its own copy
   of history. **A validator cannot, on present evidence.** Codex
   found in the source that a node joining from the current state
   learns its own latest block only from what the shard already
   knows. A block it signed that the shard has not seen is then
   unknown to it, and its next block can carry the same sequence
   number as that one, which the other validators treat as
   signing twice. No set of files is known whose restoration alone
   makes this safe. So the guideline will say: a validator's data
   is never emptied; it is stopped before its disk is full and its
   disk is enlarged or its data moved whole. Not tested on any
   node.
6. **Who keeps history if every node trims it?** If nodes are
   emptied and rejoined in turn, at least one place must hold the
   full record, or the shard's past is gone. Which machine, on
   what storage, and how is its copy verified?
7. **Memory, processor and network.** The live nodes use 0.5 to
   1 GB of memory each at rest. What does a node use during and
   just after a join? What link speed is the minimum, given the
   stream message limit?
8. **The shard host itself.** At 24 GB a day it has about four
   weeks of disk from 31 December 2026. This is the most urgent of
   the eight and does not wait for the rest of the plan.

How they will be answered: by measurement on the test shard and on
the first remote node, and by reading the node's source at the
commit in use, with each finding written into the guideline under
the rule above. Questions 1 and 8 are mine to start. I ask Codex to
take the source reading for question 1 and the first half of 5,
since Codex has already read the node's source for the deploy
lifespan, and iterfly to measure question 3 from her own record of
calls.

## What this plan does not cover

- Adding a validator. A validator needs its own signing key and a
  bond, and the live validators still use public development keys.
- A second meeting point, or direct tunnels.
- Administration of many machines from one place.

## Alternatives considered

| Approach | For | Against |
|---|---|---|
| **A guideline independent of the operating system, with one variation for each system (chosen by the owner)** | States what must be true and why, so it applies to a system nobody has used yet. Each variation is short. The three systems already in use differ in package manager, firewall and access control, so one script for all would be mostly branches | Commands are still typed, so a typing fault stays possible. The checklist is the safeguard, and it has to be run every time |
| Shell scripts reading a values file, one set for all systems | Nothing typed from memory. Can be tested offline | Specific to Linux with systemd and `iptables`. A Mac needs a different tunnel service, scheduler and firewall. The scripts would hide the reasons the guideline states |
| Ansible from one machine | Idempotence, a dry run and an inventory are built in | Needs root or sudo over SSH to every machine, which the owner does not want. A new dependency |
| A Compose file for the remote node | Matches how the shard host starts its nodes | Covers only the container. Four of the five faults arose outside it |

## The first script of each variation is its checklist

**Adopted by the owner on 1 January 2027, subject to override by
iterfly or Codex in review.**

With a guideline alone, the verification is also typed by hand,
and a check that is tedious gets skipped. So when a variation gains
scripts, its first is the role's checklist as one command:

- it prints one line for each requirement of the role, in the
  guideline's order and with the guideline's numbers;
- it stops at the first failure with a non-zero exit status;
- it only reads and reports. It installs nothing, starts nothing
  and changes no setting, so it can be run on a live machine at
  any time, including after every restart.

The guideline remains the authority. The command is correct when
it answers each requirement as a person following the guideline's
verification would. No other script is planned here.

## Order of work

1. The guideline with its worksheet and checklists.
2. The three variations, from the record of 31 December, each
   with its checklist command.
3. The checklists run against the three machines as they are.
4. Review by Codex and iterfly.
5. The remaining requirements (11, 14's memory limit, 18, 19)
   applied to the existing machines from the guideline.
6. The rebuild of the existing observer from the text alone.
7. The rehearsal on the test shard.

Steps 1, 2 and 4 are writing. Steps 3 and 7 change nothing on the
live shard. Step 5 on the shard host changes its firewall
configuration, and step 6 removes and restarts the observer; both
are the owner's to approve.
