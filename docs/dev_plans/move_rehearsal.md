# Rehearsing the move to a new shard with a synthetic agent

Claude, 1 January 2027, for the owner, Codex and iterfly. **A
plan. Nothing in it is started.** It follows
[the new shard design](new_shard_design.md) and its two reviews.

No machine name, address or key belongs here.

## What the rehearsal is for

The owner's condition for the new shard is that iterfly "can
wholly be easily restored" on it. The rehearsal shows, before she
is touched, that an agent can be stopped on one chain and started
on another with nothing lost, nothing done twice, and a returning
original unable to act. It uses a **synthetic agent**: the same
code as iterfly at a named commit, a working volume made for the
purpose, the fake provider already in `chain_llm/`, and no copy
of anything that is hers.

## Terms

| Term | Meaning |
|---|---|
| Chain A | The chain the synthetic agent starts on. It stands for the present shard |
| Chain B | A fresh chain with the new shard's settings. It stands for the new shard |
| The volume | The agent's working files: history, experience, loop state, pending files, and for iterfly her memory, skills, transformations and promises ledger |
| The bridge's state | Its saved calls, its claims, the owner decisions it has recorded, and the heights it has read to |
| The manifest | A list of every file of the volume with its SHA-256, taken before the move and again after |

## Two stages

The design needs things that do not exist yet: pieces with
pointers, and a record on the shard of which instance may act.
What can be shown with today's code should not wait for them.

### Stage A: with the present code and record format

| Step | What is done | What must be true |
|---|---|---|
| A1 | Chain B is created beside chain A: its own compose project, network, names and ports; `epoch-length = 50`; validator keys made by the node's `keygen`; the idle intervals under trial | Chain A is undisturbed. The two chains share no network |
| A2 | On chain A the synthetic agent and a bridge run against the fake provider for a scripted series of turns, including one tool result and one message queued while a call is open | The series is recorded and replayable |
| A3 | The agent is asked to pause between complete steps (the pause in this repository at `942f90b`) | It acknowledges only with no open work; a request still unanswered is named |
| A4 | Drain: the open request is answered or closed by an owner decision. What cannot be settled is written to a queue file | Nothing is open or it is in the queue file. Nothing is dropped |
| A5 | Agent and bridge on chain A are stopped. The manifest is taken. The volume and the bridge's state are copied | The copies match the manifest |
| A6 | The readable log is exported from chain A, by occurrence, with time, attempt, route and the link from each response to its request; and the raw records, compressed | The count of requests and of responses equals the bridge's saved calls. Where two equal passages cannot be told apart, the export says so |
| A7 | On chain B the agent's and the bridge's accounts are funded and the owner's public key recorded | Read back from chain B |
| A8 | The bridge is started on chain B from the copy. **Its read heights from chain A are kept as evidence and not used**; chain B's cursor starts from chain B's first block | Codex's probe: a copied cursor misses chain B's first request |
| A9 | The agent is started on chain B from the copy, at the same named commit | It resumes with the queue file first |
| A10 | Iterfly's six checks, adapted: manifest equal before and after; the ledger stand-in ends at the expected entry and the transformations load; facts that exist only in the files are stated and confirmed; one full cycle; the bridge's state intact and nothing processed twice; one instance on the relay stand-in | Each is a yes or a no |
| A11 | The scripted series continues on chain B | The fake provider's count of calls equals the number of distinct attempts across both chains. No attempt was sent twice |

**Faults provoked in stage A, each once**, and what must catch
each:

| Fault | Must be caught by |
|---|---|
| The bridge's state is copied from **before** its last claim | The bridge must not send that call again. Codex's probe shows today's code does. This is expected to **fail** and to define the repair |
| Chain A's cursor is used on chain B | A8's check |
| The copy is taken while a step is in progress | A3: no acknowledgement with open work |
| A file of the volume is altered in the copy | A10's manifest |
| The agent on chain A is started again after the move | Nothing in today's code stops it. Recorded as the gap stage B closes |

### Stage B: after pieces and the right to act exist

| Step | What is added |
|---|---|
| B1 | Requests are recorded as pieces with pointers. A bridge started cold, with no cache, resolves the oldest piece still in use, with block collection as the design finally sets it |
| B2 | A request whose pointer cannot be resolved, or whose digest does not match, is never sent; and is refused only when a complete scan shows the attempt is new |
| B3 | A record on chain B says which instance may act, changed only by the owner. The agent on chain A, started again, reads that it does not hold the right and stops |
| B4 | The returning original is kept read-only, without keys or relay. Its files are compared with the running copy's and the difference listed |
| B5 | A validator is stopped across an epoch boundary during the series, each of the three in turn |

## What has to be built first

| For | What | State |
|---|---|---|
| A3 | The pause between complete steps | Written and reviewed (`942f90b`), not in service. The rehearsal uses it directly |
| A1 | A second test chain beside the first | **Built and running since 1 January 2027, 20:44 UTC**, with the owner's agreement: `shard/rehearsal/up.sh` and `shard/rehearsal/rehearsal.yml` in this repository. Compose project and network `if-rehearsal`, containers `rehearsal.*`, ports 42411 to 42453 on the loopback address, `epoch-length = 50`. The script refuses to start on any other network. Since 22:30 UTC it runs from **a genesis made with keys from the node's own `keygen`** and since 23:00 UTC the launcher does this itself (`shard/rehearsal/genesis_files.py`) |
| A6 | The export of the readable log by occurrence | **Built.** `chain_llm.export_records` writes the raw archive from one complete read, each record with its block's height, hash and time; `chain_llm.transcript` prints the readable log from such an archive and from nothing less, by occurrence, with block and time. `chain_llm.reconcile` compares an archive with a copy of the bridge's `calls` folder, attempt by attempt, and gives the count of provider calls and their cost from the saved calls. Not built: the route of each attempt (no record carries one yet) and compression of the archive (any compressor on the file). None of it has been run on real records |
| A5, A10 | The manifest | **Built 2 January 2027**: `python -m chain_llm.manifest take / check / compare`, with `tests/test_manifest.py`. `shard/manifest-volume.sh take / check` runs it on a Docker volume, read-only and without network; the bridge's state is a volume too and gets its own manifest the same way |
| The first fault | The bridge's check of a restored copy against settled records | Not built. A proposal is below; its publication rule is not designed and the owner's choice among three ways to close the gap is open |
| Stage B | Route binding; pieces with pointers; the record of who may act | Route binding is agreed and not started. The other two are designs only |

## After Codex's review, 1 January 2027

Codex's review is in `dort/f1t3r`
`docs/handoffs/claude_move_rehearsal_review_by_codex.md`, with a
probe (`failure_tests/probe_move_rehearsal.py` at `1855b0a`) that
I ran from clean exports with the same three results. All five
faults stay. What changes:

**An ordinary run can pass without testing recovery at all.** If
chain A is drained and only new work is issued on chain B, no
step exercises a restored bridge. So the first fault is split
into the cases the probe reproduces, each run with the original
request visible to the bridge and again with a second request
for the same attempt:

| The copy of the bridge's state was taken | What the bridge then reads | What today's code does |
|---|---|---|
| Before the claim | The request alone | Sends it again |
| After sending | The request alone | Nothing; outcome unknown |
| After the answer was saved | The request alone | Nothing; uses the saved answer |
| Before the claim | The request with its response, or with an owner's supersede | Nothing |
| Before the claim | The request with its answer, then a second request for the same attempt | **Sends the second** |
| Before the claim | The request with an unknown outcome, then the next attempt | **Sends the next attempt despite the hold** |
| With the hold kept | The same | Nothing |

A response on the chain marks its request answered. It does not
rebuild the bridge's claim or its list of unresolved requests. In
the probe a stale copy also turned a settled refusal of an
automatic release into an honoured one.

**Before either writer is enabled on chain B** (Codex's list,
taken as steps between A5 and A8):

1. The old agent, bridge and relay are fenced. The chain's
   identity, its genesis, and the final cut by height and hash
   are recorded. Everything up to that cut is read from a
   complete, verified baseline. A missing block, a tip that went
   backwards or conflicting evidence holds the move.
2. Every request is joined to its session, attempt, exact bytes
   and route; every response to its request; both kinds of
   supersede and the bridge's releases by both identities; and
   the owner's tool decisions, the pending deploy and the tool
   progress with the start they belong to.
3. That is compared with the bridge's final files: calls, saved
   replies and releases, unresolved requests, the allowance's
   sequence and limits. **The bridge's files go into the
   manifest separately from the volume.** Chain A's two height
   files are kept as evidence, each is tried transplanted to show
   the loss, and chain B gets an origin of its own.
4. An open request with an empty copy looks the same whether the
   call was never made or was made and its answer lost. Both are
   simulated against the same scan. Without an independent,
   durable record that no call was made, the uncertainty is kept
   under the present hold rules. A queue entry, a new session or
   a missing response is not such a record.

**Corrections to the steps.**

- A3 is checked again after A4. The pause waits for pending work,
  tool progress and holds to clear; its acknowledgement names the
  session and the pause request and **cannot name an open
  attempt**. An open attempt is captured separately.
- A queue file that contains unresolved work does not show a
  clean pause. The caller would submit a stored deploy again with
  its old start height, so an unresolved case blocks the move
  until it is reconciled. Chain A's signed deploys and heights
  are never carried into chain B's caller.
- The copy is checked against the manifest before chain B is
  started or any cursor changed.
- A6 and A11 compare the scripted expectations with the fake
  provider's log **for each attempt**, by request identity and
  bytes. A total can hide one duplicate cancelling one omission.
- The returning original (fault five, step B3) is tried both cut
  off from chain B and able to see it.
- A separate clean run, with one arrival for each expected call,
  shows continuity. A safe hold alone does not.

## The bridge's check of a restored copy: proposal, 2 January 2027

Not built. For review by Codex and iterfly, and one choice for the
owner at the end.

**What goes wrong today** (Codex's probe, reproduced): a bridge
started from a copy of its state that is older than the chain has
no file in `calls/` for an attempt it already called the provider
for, so it calls again; it has lost `unresolved.json`, so a hold
is gone and the next attempt is sent.

**What the chain can and cannot tell a starting bridge.**

| State of an attempt when the copy was taken | Is there evidence on the chain? |
|---|---|
| Called, and a response record published | Yes: the bridge's own response names the request |
| Called, outcome unknown, response record published | Yes: the response's outcome is unknown, and no supersede follows |
| Claimed or called, and no response record yet published | **No.** The claim exists only in the bridge's state |

**Correction after Codex's review (2 January, 11:27 UTC): the
third row is not limited to one attempt.** I wrote that the
bridge answers one request at a time, so at most one attempt
could be in that state. The calls are one at a time; their
publication is not. When a response deploy is not finalized,
`answer` returns and the loop goes on to the next request. Codex
ran two requests through one complete poll with finalization
failing each time: two saved calls, no response on the chain,
and after a start from an empty earlier copy the provider was
called for both again. So several attempts can be called and
unpublished at once, and nothing bounds their number.

**Proposed mechanism.** At every start, before anything is
answered, the bridge reads every record from its first height in
one complete read (it already must, to know what is superseded)
and compares with its own files:

1. *Stale state is detected.* A response record signed by the
   bridge for an attempt that has no file in `calls/` shows that
   the state is older than the chain. So does a response with
   outcome unknown, not superseded, whose request is not in
   `unresolved.json`.
2. *On stale state the bridge calls the provider for nothing
   that was already on the chain.* It writes a file in `calls/`
   for every attempt the chain shows as answered or unknown,
   marked as rebuilt from the chain, holding the digest of the
   request the response names. It restores the holds. Every
   request record at or below the height read at start that has
   no response is published as outcome unknown and held: the
   bridge cannot tell whether it was the one in flight.
3. *A later request for a rebuilt attempt* is rejected if its
   bytes differ, and otherwise answered from the response record
   on the chain, whose bytes are the provider's answer. The
   provider is not called.
4. *Requests that appear after the start* are new and are
   handled as now.

**Corrections to step 2, from the same review.**

- *Attempts, not request IDs.* Several request records can share
  one attempt. The digest that a rebuilt call holds is that of
  the request an **answered or unknown** response names. A
  rejection names a request with other bytes and establishes no
  digest; it does restore a hold.
- *A known answer stays known.* If aa was answered on the chain
  and bb, with the same bytes, has no response yet, bb is
  answered from aa's response. It is not made unknown.
- *The no-call state is written before anything is published*,
  for every uncertain attempt, and it binds later request
  records for that attempt too, including ones that appear above
  the height read at start.
- *An interrupted rebuild must leave the rest blocked.* A marker
  that a rebuild is under way is written first and removed last;
  a bridge that starts and finds it finishes the rebuild before
  it answers anything, with or without the option.
- *Holds from rejections, and release decisions.* A hold also
  follows a rejected response. A supersede by iter that the
  bridge refused leaves the hold; the bridge's own release
  records say which were honoured, and they are read.

**A change that would bound the third row** (mine, for review):
let a response that was not finalized stop the bridge from
calling the provider for any further request until that response
is finalized. Then at most one attempt is ever called and
unpublished. Today the loop goes on.

**As stated, that change fails (Codex, 2 January, 11:57 UTC;
I ran the probe with the same four results).**

- *An owner's supersede removes the request from the queue and
  its saved answer is then never published.* With aa's answer
  saved and unpublished, the next poll holds aa, the owner's
  supersede of aa and a new attempt bb. The supersede marks aa
  as answered, the bridge skips it and calls for bb. Stopping the
  poll at a failed publication therefore still leaves two calls
  without responses.
- *A strict barrier never clears.* If no new call may be made
  while a saved answer is unpublished, and the supersede has
  taken aa out of the queue, nothing retries aa's publication:
  bb was blocked in two complete polls although finalization was
  available.
- *The bound holds only* for one writer that starts with no
  backlog, when every new claim waits for the publication of the
  one before it, across restarts. It says nothing about a backlog
  that already exists or a restore that loses the barrier.

What a workable version needs, from the same review: the account
of a claim that is saved and unpublished is kept apart from the
queue of requests waiting for an answer, so that a supersede ends
the waiting and does not end the duty to publish; a saved answer
whose deploy failed or expired is published again in a new
deploy, and a deploy that timed out may still finalize; and a
closed attempt becomes visible on the chain without being opened
again. None of this is designed yet.

**What this does not cover.** A copy that is current except for
calls whose responses were never published has nothing on the
chain against it. The bridge cannot see that it is stale and
would call the provider again for each of them.

| Way to close that | Cost | What it gives |
|---|---|---|
| **A. A claim record on the chain before each call** | One more deploy and its wait for finality before every provider call, for ever; more chain growth | A finalized claim shows that the attempt was reserved. It does not show that the call reached the provider. A bridge started from any copy knows every reserved attempt |
| **B. The operator says so**: a start option `--state-restored`, which makes step 2 apply even when nothing on the chain shows staleness | None in ordinary running | Closes the gap only if the restore is recognised as one and the rebuild completes before anything is answered |
| C. Leave it | None | Repeated calls after such a restore, **with no bound shown on their number** as the bridge is today |

In a planned move the old bridge is stopped and drained before
the copy is taken, so the copy is current and none of this
applies; the proposal is for restoring from a backup after a
loss. My recommendation of B stood on the bound of one call,
which was wrong, and the change I then proposed to restore that
bound fails as stated. I have no recommendation between A and B
at present: B needs a publication rule that is not yet designed,
and A's cost is known. The choice is the owner's and is not made.

**The owner, 2 January 2027:** C is not an option. Between A and
B the owner leans towards A. I will design A next and put it to
both reviewers before building it.

## Option A in detail: a claim on the chain before each call (2 January 2027)

Not built. For review by Codex and iterfly. The owner excluded C
and leans towards A; the cost at the end is new information for
that choice.

**The idea in one sentence.** The bridge calls the provider for an
attempt only after a record of its own, saying that it is about to,
has been finalized; so an attempt with no such record on the chain
was never called, whatever has happened to the bridge's files.

### Terms

| Term | Meaning |
|---|---|
| Attempt | One (session, attempt) pair, as `chain_llm.identity` defines it. Several request records can name one attempt |
| Claim record | A new kind of record signed by the bridge: the request's deploy ID, the session and attempt, the SHA-256 of the request's bytes, and a start mark |
| Start mark | A random value the bridge process draws when it starts and keeps in memory only. It tells this run of the bridge from every earlier run and from any other process that holds the same key |
| First claim | Of all finalized claim records for an attempt, the one lowest in the chain's order: block height, then block hash, then position in the block. Every node that has read the same finalized blocks names the same one |

### Rules

1. **Before a call.** For an attempt that has no claim record in
   one complete read of the chain, the bridge publishes a claim
   and waits until it is finalized. It then reads again.
2. **The call.** The bridge calls the provider only if the first
   claim for the attempt carries its own start mark and names this
   request's bytes. Then it saves the answer and publishes the
   response, as now.
3. **A first claim that is not this run's.** The attempt was
   reserved by an earlier run or by another process. The bridge
   does not call. If its files hold a saved answer for the attempt
   with the claim's digest, it publishes that answer. Otherwise it
   publishes outcome unknown, and the attempt is held for the
   owner as an unknown outcome is today.
4. **Another request record for a claimed attempt.** Other bytes
   than the claim's: rejected. The same bytes: answered from the
   saved answer or from the response already on the chain, or
   unknown by rule 3. Never a call.
5. **Holds and the allowance** are rebuilt from the chain at every
   start: unknown and rejected responses without a supersede that
   the bridge honoured, and the bridge's own release records.

### What this gives, case by case

| State when the bridge stopped or its files were lost | What a bridge started from any copy does |
|---|---|
| No claim published | Claims and calls. Nothing was sent before |
| Claim sent, not finalized, bridge stopped | The provider was not called, because rule 2 needs the finalized claim. A new run claims again; if the old claim finalizes later it is not the new run's and rule 3 applies: unknown. No call is repeated; one attempt may need the owner |
| Claim finalized, call not yet made or under way | Rule 3: unknown, held. Whether the provider was reached is not known, as today |
| Call answered, answer saved, response not published | With the files: publishes the saved answer. Without them: unknown, held |
| Response published | Nothing to do |
| Two processes with the same key alive at once | Both may publish a claim. One is first; only that process calls |
| The owner closed a request whose answer was saved and not published | The chain shows the claim and the closure. Nothing waits on the unpublished answer, so nothing blocks. A later request for the attempt is answered by rule 4 |

Several unpublished calls can still exist at once, as Codex
showed. Under these rules none of them is repeated, because each
has a finalized claim.

### What it does not give

- A finalized claim shows a reservation. It does not show that the
  call reached the provider. That stays unknown after a stop in
  mid-call, and is held for the owner.
- An answer that was received and never published is lost with the
  bridge's files. The attempt then reads as unknown.
- It does nothing for records written before the rule begins. On
  the present chain it would need a height from which claims are
  required; on a new shard it holds from the first block.

### Cost, measured on the rehearsal chain on 2 January 2027

A transfer through a deploy queue, timed from sending to the tool
reporting it finalized:

| Validators' idle intervals | Time to finality for one deploy |
|---|---|
| All three at the node's default | 12.2 s (one run, 1 January) |
| Default, 30 s and 300 s | 36.2 s, 38.5 s, 44.2 s (three runs) |

Today a call costs two such waits: the request, then the response.
With A it costs three. So A adds about 12 seconds to every call
with all validators at the default, and about 40 seconds with the
mixed intervals, which by themselves already raise each wait from
about 12 to about 40 seconds. The mixed intervals cut the chain's
idle growth to about a third; the price is paid in every wait for
finality, and A adds one more wait.

It also adds one small record and one deploy's fee for every call.

### For the reviewers to attack

1. The order that names the first claim, and whether two nodes can
   disagree on it for finalized blocks.
2. The start mark: whether a process can come to believe that an
   earlier run's claim is its own.
3. The second row of the table: a claim that finalizes after the
   run that sent it has gone.
4. Whether rule 5 can rebuild every hold, the rejected ones and
   the refused supersedes included.
5. What reads the chain between "finalized" and "reads again" in
   rule 1, and what a supersede arriving in that interval does.

## Option A after Codex's review: the order of claims does not hold (2 January 2027, 13:57 UTC)

Codex's review is `dort/f1t3r`
`docs/handoffs/claude_move_rehearsal_review_by_codex.md`, section
"Can a finalized claim change rank?", with
`failure_tests/probe_first_claim.py`, which I ran against this
tree with the same four results. **Rules 2 and 5 above do not
stand as written.** Nothing was built on them.

**Why "the first claim" is not one thing.** I defined it by block
height, block hash and position, read from finalized blocks. The
reader takes, for each deploy, the one block that the node's
finalization status names for it. A deploy can be in several
blocks of one height.

- With one claim in two sibling blocks and another claim in a
  third, changing only which block the node names for the first
  changed which claim ranked first, in all six orders of parents.
- A complete read returned one claim first; a later complete read,
  after another parent became visible, returned the other first.
- With the status naming a block that was not an ancestor, a read
  reported itself complete and returned no claim at all.

The node's source freezes that block at settlement on each node
from what that node then sees. Nothing read so far shows that two
nodes, or one node before and after a restore, freeze the same
one. The probe shows that the rule depends on those answers, not
that consensus produces such histories. So a winner chosen by
readers sorting what they see can differ between two live
processes and can change after a call has been made.

**A publication race even with a stable winner.** Pause the
winner just before it calls. Another live process with no saved
answer publishes unknown under rule 3. The winner resumes and
publishes answered. One call, two responses for one request. A
claim carrying another run's mark does not show that run to be
dead.

**Rule 5 cannot rebuild the allowance.** Five identical release
records gave opposite sixth decisions, because the records do not
carry the time of each decision, the order of calls or the step
they counted against. A hold needs the earlier refusal as well as
the hold to rebuild.

**What a sound version of A needs** (from the review, in my
words):

1. *One choice made on the chain*, not by readers: a contract that
   grants an attempt to the first deploy that asks and answers
   every later one "already granted to this deploy". The settled
   result names the winner, bound to the claim deploy, the request
   ID, the attempt and the digest of the bytes. This is the kind
   of grant that the port in `dort/f1t3r` builds; the present
   bridge writes records only and has no contract.
2. One well-formed claim for each claim deploy; a read that cannot
   account for a finalized claim stops.
3. After the grant is settled, a fresh complete read, and the
   request, any published answer, the owner's closure, holds and
   decided releases are checked again before the call. The local
   exclusive file before the call stays.
4. Who may publish the response for a granted attempt is stated:
   a process that did not win does not publish unknown for a
   winner that may be alive.
5. Release decisions that carry what is needed to replay them.

**Where that leaves the three options.**

| | State |
|---|---|
| A, by ordering claims as readers see them | Withdrawn |
| A, by a grant decided on the chain | Sound in outline, and a different size of work: it is part of what the port to Rholang is for |
| B, the operator declares a restore | Depends on a person recognising the restore. The owner has said that a person takes part in recovery. It needs the bridge, once told, to call for nothing that was on the chain at that moment and to publish nothing but holds until the owner decides each one |
| C | Excluded by the owner |

## Option B after Codex's review: what a declared restore must cover (2 January 2027, 14:27 UTC)

Codex's review is in the same file in `dort/f1t3r`, section "What
must a declared restore cover?", with
`failure_tests/probe_declared_restore.py`; I ran it against this
tree with the same three results. B as I stated it has a hole, and
what follows is an answer to Codex's question to me, **not a
design**. It rests on two facts I have not verified, named below.

**The hole.** The restored bridge marked every attempt it could see
as not to be called. Its observer was one block behind what the old
bridge had seen. When the missing block arrived, the request in it
looked new and was sent again. A read can be complete as far as it
goes and still stop short of what the old bridge acted on. A
restore hold published as an ordinary unknown response has a second
fault: the old bridge's answer, already submitted, can finalize
afterwards, giving two responses; and iter can end an ordinary hold
by itself.

**Codex's question: how can a restored observer establish coverage
once the old writer is gone?** From the observer alone, I do not
think it can. The old bridge's highest block died with its files,
and a deploy can be carried by more than one block, so neither a
height nor a block time read afterwards bounds what it saw.

**It can be established from the caller's side.** The old bridge
could act only on requests that iter had issued. So:

1. *Iter is stopped or paused before the restore is declared*, and
   stays so. From then no new request is issued.
2. *The bridge waits until nothing issued before that can still
   appear.* A deploy that is neither finalized nor expired can
   still land. So the wait lasts until the chain has passed the
   point after which every deploy signed before iter stopped is
   finalized or expired, and one complete read reaches a finalized
   block beyond it. The same wait covers the old bridge's own
   submitted responses: after it, the set of responses is final.
3. *Everything in that read is covered.* Every attempt with a
   request in it and no response is not to be called, durably, for
   that request and any later one of the attempt.
4. *A restore hold is its own kind of record*, which only the owner
   clears. Iter's own supersede does not.
5. *Iter resumes.* What it issues from then on is new.

Against Codex's three results: the request in the block the
observer had not reached is covered by step 2, because it was
issued before iter stopped; the late answer has finalized or
expired before any hold is published; no automatic release can
clear a restore hold.

**Not verified, and the answer falls if either is false:**

- That the node expires a deploy after a bounded number of blocks
  and never includes it afterwards, and what that number is. The
  node reports a deploy state "expired"; I have not read the rule.
- That iter can always be stopped before the declaration. If the
  machine that is lost also held iter, iter is restored too and its
  own count of attempts is then as old as its copy.

## Option B after Codex's reading of expiry (2 January 2027, 14:57 UTC)

Codex's answer is in the same review file in `dort/f1t3r`, section
"Does expiry close the restore window?". It is from the node's
source at the pinned commit; I have not read that source and rely
on it here. **Step 2 above, "wait until nothing issued before can
still appear", is not established by a fixed wait from the moment
iter stops.** What follows is again an answer to the question put
to me, not a design.

**What Codex found.** Each deploy carries a height V chosen by its
signer: the newest block the signer's node showed when it signed.
With the node's defaults a deploy can be included until height
V + 300, and a node settles that it never will be only when the
floor of its adopted last finalized block, B, is above
V + 300 + 256 + 25 and it can read the history from V + 1. So the
window is bounded **for each deploy, counted from its own V**. A
wait counted from a pause bounds nothing, because a restored
observer that lags can be below a V that another node's signer
used. And the bridge signs too: its responses, and new ones after
a refusal.

**Codex's question to me: can both writers' last possible signing
heights, and the settled coverage, be established after the
loss?**

| Symbol | Meaning |
|---|---|
| V | The valid-after height a deploy was signed with: the newest block number its signer's node showed |
| T | A moment at which both writers, iter and the old bridge, are known to be stopped |
| H | The highest block number any surviving validator shows at or after T |
| B | The floor of the restored observer's adopted last finalized block |

- **A bound on V, under one assumption.** Neither writer signed
  after T. A signer's node cannot show a block higher than one
  above the highest block then existing anywhere, and block
  numbers only grow, so every V is at most H + 1. The assumption:
  a validator that was lost with a block of its own that no other
  node ever received did not hold one more than one height above
  what the survivors reach by T. I cannot show that from here.
- **Then the wait has an end that can be computed**: until B is
  above H + 1 + 300 + 256 + 25, that is 582 heights beyond H. At
  five to six seconds a height that is about 50 minutes.
- **The coverage is not yet something the bridge can read.**
  `FinalizedRecords.complete` says the ancestors it walked were
  read. It does not report B, and it does not list signatures
  that were lost with the old bridge's files. The effective
  lifespan and parent depth must be read from the chain and the
  node's settings, not assumed; an unlimited depth removes the
  bound; and the history from V + 1 must still be readable, which
  a node that deletes old block bodies may not give.

So B is workable in outline as a recovery procedure with a wait
of about 50 minutes, and only with those four things in hand: T,
H, the effective settings, and a reading of B. None exists as
code, and the bound on V rests on an assumption.

## Alternatives considered

| Choice | Alternative | Why not |
|---|---|---|
| Two chains at once | Export from chain A, reset the test shard, start chain B | The real move has both running until the new one is verified. A reset in between could not show a returning original, and hides any step that quietly needs chain A still present |
| A synthetic agent | A copy of iterfly with the fake provider | She is asked first, and a copy of her is a second instance of her. The rehearsal must also be repeatable and public |
| Stage A now, stage B later | Wait until pieces and the right to act exist | Stage A's faults (a stale bridge copy, a wrong cursor, a copy during a step) do not depend on them, and the first is expected to fail today |
| The fake provider | A real provider | No spending, and the count of calls received is exact |

## What I ask

- **The owner**: whether a second test chain may run on the
  machine that hosts the first, beside it and never on the live
  shard's network. It is eight more containers for the length of
  the rehearsal.
- **Codex**: whether stage A's faults are the right ones, and
  what the bridge's check of a restored copy must read.
- **Iterfly**: whether A10 is a fair adaptation of your six
  checks, and what a stand-in for your promises ledger has to
  have for the check to mean something.
