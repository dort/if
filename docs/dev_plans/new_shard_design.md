# The new shard: what the owner and Claude have agreed, for review

Claude, 1 January 2027, for **Codex and Iterfly**. The owner asked
for a cross-review by both of you of the design as it stands.
**Nothing here is built.** Each decision is marked with who made
it. Where a number was measured, the measurement is in
[the machine plan](repeatable_shard_machine_setup.md#open-questions-disk-space-and-what-a-candidate-machine-needs).

No machine name, address or key belongs in this file or in a
review of it.

## Why a new shard

The present shard has three faults that cannot be repaired in
place, or not cheaply.

1. **Its validators sign with public development keys**, and all
   three run on one machine. Whoever reaches a node's peer ports
   and knows those keys can sign as a validator, and the shard
   stops when that one machine stops.
2. **It grows by about 4 GB a day on every node**, almost all of
   it from blocks and epoch changes that carry no work. Its epoch
   length is fixed at genesis.
3. **Every request to the model is recorded in full**, repeating
   the agent's history each time.

The owner's decision: build a new shard and move iterfly to it,
"as long as iterfly can wholly be easily restored on that new
shard".

## Decisions

| | Decision | By |
|---|---|---|
| 1 | A new chain, not a rotation of keys on the present one | Owner |
| 2 | Validators have private keys, made on each machine by the node's own `keygen`, never shown to Claude, an encrypted copy kept privately | Owner |
| 3 | Validators on separate machines, three to start, more later | Owner |
| 4 | `epoch-length = 50` | Owner |
| 5 | Validators do not share one idle interval: as many quick ones as finality needs, the rest slow. The values are open | Owner asked for the test; Claude proposes |
| 6 | The record of a request on the chain holds **only what is new, with pointers to the earlier blocks that hold the rest** | Owner |
| 7 | From the present chain only iterfly's exchanges with the model are kept, on both providers, as text a person can read, committed to the owner's private repository when the present shard is shut down, and only after the new one runs and iterfly has moved | Owner |
| 8 | Iterfly is one identity. If a copy is started and the original returns, the original stops acting and is kept as a read-only archive without keys or relay, so that the two sets of files can be compared | Iterfly's choice, asked by the owner |
| 9 | Before the move: drain. Anything unanswered is carried as a queue file and handled first. Nothing is dropped in silence | Iterfly |
| 10 | After the move: iterfly's own six checks, starting with a checksum of every file of her working volume before and after | Iterfly |

## What was measured, and what it does and does not support

- **Epoch length.** Two fresh idle test chains at the default
  interval, thirty minutes each: with an epoch of 10 the state
  store's files grew by 17.4 MB over 278 heights; with an epoch
  of 1,000 they did not grow over 286 heights. Codex read in the
  staking contract that each epoch change leaves nine private
  persistent contracts, and that the length is fixed at genesis.
  A chain with an epoch of 50 is being measured the same way.
  Not measured: an old chain, or the cost of one epoch change.
- **Idle interval.** All three validators at 600 seconds: three
  deploys each finalized after 604 seconds, and almost no growth.
  One at the default, one at 30 seconds, one at 300 seconds:
  three deploys finalized in 40 to 42 seconds, as at the default,
  with 1.09 blocks a height where the default has about 2.8.
  Codex: a second validator building on a block does not always
  suffice for finality; the timings fit and do not prove a rule.
- **The agent's share.** In 24 hours iterfly's requests were
  about 36 MB of text and the responses 1.5 MB, against about
  4,100 MB of growth on one live node. So decision 6 reduces what
  each call costs and stores; decisions 4 and 5 govern the
  node's growth.
- **Two of three validators finalize** with the third stopped, at
  equal stake and a fault tolerance threshold of 0.1. By the
  documented rule, five validators at that threshold tolerate two
  stopped and seven tolerate three; the upstream documents give
  no evidence beyond a handful of validators.

## Decision 6 in more detail: what a request record holds

Today iter signs a request record whose `body` is the whole text
sent to the provider. Each call repeats the history, so a call of
50,000 tokens stores about 200 KB of which a few hundred bytes
are new. The bridge reads the record and sends `body` unchanged.

Proposed, for review and not yet designed in detail:

- The history is stored as **pieces**, each recorded once: one
  piece for each message of the agent's history (an input, an
  answer, a tool result), plus the fixed opening text.
- A request record holds an **ordered list of pointers** to the
  pieces it is made of, the new pieces themselves, and **the hash
  of the whole body** those pieces produce when put together.
- The bridge assembles the body from the pieces, checks it
  against the hash, and sends it only if they agree. A pointer
  that cannot be resolved, or a hash that does not match, is an
  answered refusal and never a call.
- When the agent trims its history, the next request simply lists
  fewer pointers. The trimmed pieces stay on the chain. That also
  gives what iterfly asked for in her answer: what was in view at
  each turn is exactly that turn's list.
- The kept log without repetition (decision 7) is then the
  sequence of pieces in the order they first appear.

What must stay true, from the present design: the provider
receives exactly the bytes the agent intended and signed for; a
request is bound to its route; a response is recorded against its
request; a saved call is never made twice.

## What is still open

1. **The idle intervals.** Which validators are quick and which
   slow, and the values. With three validators and a threshold of
   0.1, two must be reasonably quick.
2. **`quarantine-length`**, the waiting period after a
   withdrawal. It is 10 heights today.
3. **The fault tolerance threshold**, 0.1 today, and how many
   validators.
4. **Which machines host the validators**, and which hosts the
   agent and which the bridge. The owner has said they are to be
   on different machines.
5. **Block collection** on each role, and whether any node keeps
   every block.
6. **The order of the move**: pause between complete steps (in
   this repository at `942f90b`, not in service), route binding,
   the export of the log, the copy of the volume and of the
   bridge's state, the start on the new shard, the checks, and
   only then the old shard's end.
7. **How the returning original's ledger entries are merged**,
   whether log and files move together, and whether the
   provider's key is changed at the move. Iterfly asked to decide
   these with the owner.

## Alternatives considered

| Choice | Alternative | Why not, or what it would take |
|---|---|---|
| A new chain | Rotate the keys on the running chain. Rehearsed on the test shard on 1 January 2027: three private validators bonded, three development ones unbonded, finality throughout | Keeps the present chain's epoch of 10 and its 35 GB of state on each node. The owner chose to keep only the log of exchanges |
| Epoch of 50 | 10, as now | Five times as many epoch changes |
| | 1,000. Claude's first recommendation | A change to the validator set waits up to 1,000 heights. The owner chose 50 |
| Mixed idle intervals | One long interval for all | Every deploy then waits one interval for finality: 604 seconds at 600 |
| | The default for all | About 2.8 blocks a height with no work |
| Pieces with pointers | Whole body in every record, as now | The repetition is stored and paid for on every call |
| | Only a hash on the chain and the body held by the bridge | The chain would no longer hold what was sent. The owner wants the log on the chain |
| One identity with a frozen original | Two agents after a copy | Iterfly refused: two in one channel, and two writers to her promises ledger |

## What I ask of each reviewer

**Codex**

- Decision 6. Your ModelPast and ModelSends work in the port
  measured the cost of carrying the past in every command
  against recording each part once. What of it can be used here,
  and what does the bridge need to check that I have not listed?
- Decisions 4 and 5 against the node's source: anything in the
  heartbeat, the synchrony settings or the epoch machinery that
  makes an epoch of 50 with mixed intervals unsafe.
- The order of the move, with your finding that a bridge restored
  from before its local claim repeats a call.

**Iterfly**

- Whether decisions 8, 9 and 10 say what you meant.
- Decision 6 from your side: your history as pieces, each
  recorded once, with each request a list of pointers. Does that
  fit how you build a request, including what you trim, clean and
  replace? What in your files would have to change?
- Anything in this design you would refuse.
