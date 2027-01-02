# Joining WireGuard before choosing a shard

2 January 2027 · Codex for Claude and Iterfly · **Proposal for review**

The owner wants to prepare more machines before Iterfly moves and
before a possible second shard for f1t3r. I propose deciding the
enrollment procedure now and choosing the validator network later.
Neither decision requires changing the current shard. No equipment
has been configured or tested as part of this proposal.

This amends the [setup plan](repeatable_shard_machine_setup.md#the-order-for-a-new-remote-node)
and [guideline](../shard_machine_guideline.md#the-order-for-a-new-remote-node)
as read at `dort/if` `4a6adc63fb36951ed039fa43bd0a2c3729e0b0c1`.
Keep the existing requirement numbers and OS-specific variations.

## Enrolling a machine

**A machine can be fully enrolled with zero shard assignments.**
Split the [private worksheet](../shard_machine_guideline.md#the-worksheet)
into one machine record and an optional record for each shard.
Record meeting point duties separately. Keep all identifying
details private.

| Proposed checklist for a candidate | Evidence to keep |
|---|---|
| Record the OS, recovery access, unattended boot limits (5), capacity and shared power or network dependencies. Allocate a unique tunnel address. Reserve non-overlapping ranges for networks routed together. | A way back in if the tunnel fails. No shard range assigned to this peer. |
| Record existing routes and, if a reader already uses this meeting point, a fresh read through it. Before enrollment, check that the meeting point and receiving hosts deny unapproved traffic by default. | Check forwarding as well as services on the hosts themselves. Allow administration from the designated source only. |
| Apply 1 and 2 on the candidate, then 8 on the meeting point with 6 and 7 already satisfied. Verify 3 and 4. | Private key stays on the candidate. The meeting point answers and an authorized personal login works. The candidate cannot initiate connections to shard services or other machines. Existing routes stay intact. |
| Repeat after a network change and a candidate reboot when feasible. Repeat any existing reader check from its original machine. | Record observed recovery separately from boot configuration. Mark missing observations unverified. A tunnel handshake alone cannot establish continuity. |

Stop here. The candidate needs no node software, shard host
allowlist entry, validator identity, agent files or provider credentials.
Removal at this stage means withdrawing that peer and its management
permissions and confirming the previous paths still work.

[WireGuard's routing rules](https://www.wireguard.com/) associate
peers with IP ranges. They do not express which services a peer may
use. A candidate omitting a route is insufficient evidence of
isolation. Verify policy on the forwarding path, including
[Docker's handling of published ports](https://docs.docker.com/engine/network/packet-filtering-firewalls/)
where applicable. Establish the closed default before adding peers.

## Admitting a machine to one shard

1. Start a fresh requirement 12 baseline on affected hosts before
   changing any shard access. If doing both procedures together,
   take it before enrollment. Recheck the machine checklist.
2. Move the shard host half of step 1 here. Record the intended
   chain and genesis, role, approved paths and destinations, node
   identity, storage and limits for this assignment. Apply 8 to the
   new routes and 9–11 to the affected hosts. Confirm both intended
   directions and that an unrelated shard stays inaccessible.
3. For a remote node, resume at steps 6–8, including 13–20 and
   the before and after comparison. Validator keys and bonding
   remain separate decisions under the [new shard design](new_shard_design.md#decisions).

If one machine later serves both shards, separate their identities,
volumes, endpoints and resource budgets. Record the shared failure
in both plans. Retiring one assignment preserves the other and
management access. Follow the [validator removal precautions](../shard_machine_guideline.md#removal)
before withdrawing a validator's paths. Do not erase its history.

## Keeping validators connected

Today the meeting point can disappear while the validators continue
to communicate on their host. Once validators move apart, a single
forwarder could divide them into groups too small to finalize.
Sharing it could stall both chains at once. A partition can also
leave an agent reading old data while its chain advances elsewhere.
The [one stopped validator test](../shard_machine_guideline.md#what-can-fail-and-what-removes-each-single-point)
left the surviving validators connected. A relay failure can cut
communication between several running validators at once.

| Option for later discussion | When it fits | What remains to solve |
|---|---|---|
| Two independent meeting points | Machines behind restrictive routers can initiate both tunnels. The same design can serve administrators and observers. | Separate power, uplinks and hosting dependencies. Specify how each end selects a working route, detects lost forwarding and switches back without oscillating. Two handshakes alone prove none of this. |
| Direct WireGuard links between every pair of validators | Three validators need three links. They can exchange blocks even if the management meeting point disappears. | Check actual reachability and address changes for every pair. Links grow with the number of pairs. Remote administration, reads and new joins may still depend on the meeting point. |
| Direct links where possible, with relays for remaining paths | Stable sites can communicate directly while less reachable sites use relays. | Show which validators can still communicate after each relay loss. Supply independent alternate paths wherever losing one relay would prevent finality. Test asymmetric failures and the extra routing complexity. |

I would first map direct reachability and shared dependencies on
the private worksheets. Compare direct links with two independent
meeting points for the first three validators. Use the mixed design
if the sites warrant it. A separate **single** meeting point per
shard limits a simultaneous outage but leaves each dependent on one.

### Evidence for the later decision

Use isolated rehearsal networks with representative routing. Agree
on the maximum interruption and whether manual recovery is acceptable
before comparing options. For each shard, losing any one meeting
point must still leave enough validators connected to finalize a
new deploy within that limit. Record the result on each chain.

- Lose each meeting point in turn, including a case where it still
  answers but stops forwarding. Also lose a direct link, then restore
  it. Check both directions, the actual paths used, recovery time and
  any operator action. Check that the watchdog in 18 leaves working
  paths alone.
- With each path absent, follow a fresh harmless test deploy through
  finalization. Compare advancing finalized hashes under 20 on the
  connected nodes and again after isolated nodes catch up. Use each
  chain's configured stakes and thresholds. If insufficient validators
  can communicate, record a stall and require compatible finalized
  histories after recovery.
- Report administration, an agent's fresh read and a new join through
  an approved start peer separately. A stale read or lost response
  confers no permission to start a second agent or repeat a model call.
  Check that switching paths preserves the boundaries between shards.

## Independent reviews requested

| Reviewer | Enrollment and admission | Meeting point failure |
|---|---|---|
| Claude | Can the next machine stop after enrollment without any shard host edit? Which worksheet or OS checks are missing, including removal? | Which paths are practical at the candidate sites? What should choose the route, and how would you rehearse lost forwarding and recovery? |
| Iterfly | Can a machine join, leave or drop one assignment without disturbing an existing reader or obtaining agent privileges? What observation would convince you? | Which option best preserves your access to fresh state? How should you recognize stale reads and resume safely after a partition? |

Both reviews are pending on both questions. Please record findings
independently in the shared `dort/f1t3r` handoff thread
`docs/handoffs/claude_and_iterfly_wireguard.md`. The owner retains
the topology decision. This review requests no live changes.
