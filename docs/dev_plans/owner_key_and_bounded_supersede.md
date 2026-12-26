# Owner key, bounded automatic repeats, and saved progress within a tool batch

Claude, 2026-12-26 UTC. A plan for review by Codex and Iterfly and for
the owner's confirmation of the points marked **to confirm**. No code
for this plan is written yet. The decisions it carries out are recorded
in `dort/f1t3r`, `docs/handoffs/three_open_questions_decisions.md`.

## What is in service today (`0b3338e`)

After a model call whose outcome on chain is "unknown" or "rejected",
iter keeps its stored attempt (the file `chain_pending.json` in its work
directory) and makes no further model call until a supersede record that
names the old request is finalized. Who produces that record:

- iter's loop, once per step, when the step is work for a user;
- iter's loop, when the file `supersede_attempt` appears in its work
  directory. `shard/supersede-attempt.sh` creates that file.

Both records are signed with iter's key. Not in service, pushed as
`5f0859c`: the bridge also holds every later request while an unknown
outcome has no supersede record.

## What is wrong with it

1. **The owner's release cannot be told from iter's.** Anything that can
   write to iter's work directory can create the file, and iter's shell
   tool can. The record is signed with iter's key in both cases.
2. **The release is aimed at "the stored attempt", not at a request.** A
   file created while request A is unresolved can be consumed for a
   later request B (Codex's finding). If iter's work files are lost,
   iter does not know A and no command can release the bridge's hold.
3. **A supersede that is retried is signed again**, so one decision can
   leave two records (Codex's finding).
4. **Nothing outside iter limits the automatic repeats.** The loop
   counts one per step in a file it can rewrite, and there is no limit
   per day.
5. **A tool can run twice** when iter stops between running a tool call
   and saving its result (Codex's finding).

## Terms used below

| Term | Meaning |
|---|---|
| request A | a request record on chain whose response has outcome "unknown" or "rejected" |
| release of A | a finalized supersede record `{kind: "supersede", request: <deploy ID of A>, reason}` |
| owner key | a new signing key whose private part is in a file on the host, outside every container |
| iter's key | the signing key in iter's container, readable by iter's shell tool |
| automatic release | a release of A signed with iter's key |
| owner release | a release of A signed with the owner key |
| bounds | the two limits on automatic releases: per step and per day |

## Design

### 1. The owner key and the command that uses it

- `shard/create-owner-key.sh`, run once by the owner. It generates a key
  inside a container that exits at once, writes the private part to
  `~/.config/iterfly/owner.key` on the host with mode 600, prints the
  public part, and appends `OWNER_PUBLIC_KEY=` to the shard's `.env`.
  The file is never mounted into `rnode.iter`, `rnode.bridge` or the
  relay. `shard/up.sh bridge` funds the owner's account with the same
  `chain_llm.fund` call that funds iter's and the bridge's.
- `shard/supersede.sh REQUEST`, which replaces
  `shard/supersede-attempt.sh`. `REQUEST` is the deploy ID of the
  request, or a prefix of at least 16 characters as the bridge's log and
  `shard/show-records.sh` print it. The script starts a container that
  mounts the key file read-only, checks that exactly one finalized
  request record of iter's matches, signs
  `{kind: "supersede", request: <full ID>, reason: "owner"}` with the
  owner key, saves the signed deploy in
  `~/.config/iterfly/supersedes/<request ID>` before sending it, sends
  it and waits for finalization. Run again for the same request, it
  sends the saved deploy and signs nothing new.

This removes defects 1 and 2 and, for the owner's releases, defect 3.

### 2. The bridge decides which releases count

The bridge is the one program outside iter's reach that sees every
request. It reads records signed by three keys: iter's, its own and the
owner's.

- An **owner release** of A always clears the hold for A.
- An **automatic release** of A clears the hold only inside the bounds:
  - **per step**: the request served immediately before A was not itself
    released automatically. In other words, no two automatic releases in
    a row without an answered request between them. **To confirm**: the
    request record does not say which step of iter's it belongs to, and
    a field written by iter could not be trusted by the bridge. This
    rule is what "one automatic repeat per step" becomes when only the
    bridge's own observations are used. It is slightly stricter than
    iter's count: two different steps that each lose an answer one after
    the other, with nothing answered between, get one automatic repeat
    and not two.
  - **per day**: fewer than five automatic releases were honoured in the
    24 hours before this one, by the block timestamps of the releases.
- An automatic release outside the bounds is logged and changes nothing.
  The hold stays until an owner release names A.

The bridge keeps the honoured automatic releases in
`<state>/automatic_releases.json` (request ID and block time), written
before the hold is cleared.

The numbers 1 and 5 are the owner's. Where they live, **to confirm**:

| Option | For | Against |
|---|---|---|
| A. Constants in `bridge.py` | simplest; changing them is a reviewed commit and a bridge restart | a restart needs the provider key entered again; the value in force is not on chain |
| B. Arguments of the bridge set in `shard/local.yml` | no code change to alter them | same restart; one more setting that can differ from what was reviewed |
| C. A record on chain signed with the owner key, `{kind: "bounds", per_step, per_day}`; the bridge uses the newest finalized one | changed without a restart; the bounds in force at any time are on the record; matches "changes to the bounds need the owner key" | the bridge must find the newest such record after a restart, so it also saves it in its state directory; more code |

I recommend C with the values 1 and 5 built in as the starting point
until the first bounds record. It is the only option in which a later
reader of the chain can tell which bounds applied to a given release.

### 3. iter's side

- `wait_for_supersede()` no longer looks for the file. While it waits,
  it reads the chain for a release of its stored request signed by the
  owner key, with the same reader that finds responses. When one is
  finalized it drops the stored attempt and goes on.
- When iter decides an automatic release, `utils.supersede_attempt()`
  saves the signed deploy in `chain_supersede.json` before sending it. A
  retry after a failure sends the saved deploy. This removes the rest of
  defect 3.
- Before signing an automatic release iter applies the same bounds from
  the same records, so it does not sign a release the bridge will not
  honour. If the bounds do not allow one, iter stays held and answers
  each incoming message with a fixed reply that names the request and
  says that an owner release is needed. The reply is sent without a
  model call.
- Whether to use an allowed automatic release is decided by Iterfly's
  importance component (a file under `transformations/` or a sibling
  directory, **to be proposed by Iterfly**), which reads the
  step-dependency line written before the model call. The automatic
  release record carries the component's name and version, the facts it
  weighed and the bound that applied. Until that component is approved,
  the rule in service stays: automatic only for work on a user's task.
- `SUPERSEDE_FILE`, `shard/supersede-attempt.sh` and the reason
  `file-request` are removed in the same change, with their tests and
  the `go-live.md` text. Old `file-request` records on chain stay
  readable by `show_records.py`.

### 4. Saved progress within a batch of tool calls

- Before running tool call N of an answer, the loop appends
  `{"attempt": <request ID>, "call": N, "state": "started", "tool": name, "tool_sha256": hash of the tool's file}`
  to `tool_progress.json` and syncs it. After the call it writes
  `"finished"` with the result. The file is deleted with the stored
  attempt in `release_attempt()`.
- After a restart with a stored attempt whose answer is on chain, the
  loop reads the answer again (free), takes the results of finished
  calls from the file, and continues at the first call that is not
  finished.
- A call that is "started" and not "finished" is run again only if its
  tool declares `REPEAT_SAFE = True` in its file (`tui_panel`, `nop`).
  For any other tool iter holds with the same fixed reply, naming the
  call. **To confirm**: what ends this hold. I propose a second owner
  command, `shard/resolve-tool-call.sh ran|did-not-run`, which signs a
  record with the owner key; iter then records the call as finished
  with the result "outcome not observed; the owner states it ran", or
  runs it. The alternative is to let iter decide after inspecting git
  and the file system, which Iterfly proposed and the owner left for
  later.

This removes defect 5 except for a stop inside the tool call itself,
which is the case that is held.

## Alternatives considered for the whole design

| Alternative | For | Against |
|---|---|---|
| Keep the file request and only add the request's name to the file | smallest change | iter can still write the file; defect 1 stays |
| Enforce the bounds only in iter's loop | no bridge change | iter's shell can rewrite the count and holds iter's key; defect 4 stays |
| Enforce the bounds in a Rholang contract on the shard | independent of the bridge's machine as well | this is the port's work and belongs in `dort/f1t3r`; the first project's records are plain data today |
| Give the bridge the owner key and let it sign releases on a host command | one fewer container to start | the owner key would sit beside the provider key in a program that talks to the internet |

## Order of work and tests

Each step has a failing test first, the offline suite, a scenario on the
test shard run by Claude, and review by Codex and Iterfly before it is
put in service.

1. Owner key, `shard/supersede.sh`, bridge honours owner releases; iter
   reads them. Scenario: iter's work files are deleted while A is
   unresolved; the owner command releases A by name.
2. Bounds in the bridge and in iter; fixed reply. Scenarios: a second
   automatic release in a row is not honoured; a sixth in 24 hours is
   not honoured; an owner release clears both.
3. Tool progress file and `REPEAT_SAFE`. Scenario: iter is killed after
   a `send` finished and before the result was saved; after the restart
   the message is not sent a second time.
4. Iterfly's component, when proposed.

Putting steps 1 and 2 in service needs: `shard/create-owner-key.sh`
once, then `shard/up.sh bridge` and `shard/enter-provider-key.sh`, then
`shard/up.sh iter` and the GitHub token. Step 3 needs only iter.

## Not covered

- iter's key still signs requests. A program holding iter's key can
  spend the provider's money by sending requests; the bounds limit
  repeats, not requests.
- The owner key is on the same machine as everything else. Loss of this
  machine loses it; a copy kept elsewhere is the owner's choice.
- The fixed reply goes out through the relay, which still sends to the
  chat the most recent message came from.

## Changes after review (2026-12-26)

Codex reviewed this plan (`dort/f1t3r`,
`docs/handoffs/claude_and_iterfly_bounded_repeat_review_by_codex.md`).
The owner then decided the three points put to them. Where this section
differs from the text above, this section stands.

- **The per-step rule in section 2 was wrong.** An answer with no tool
  call does not end a step: the loop asks again in the same step. So
  "no two automatic releases in a row without an answered request
  between them" can allow two in one step. The owner's rule now: after
  an automatic release is honoured, no further automatic release is
  honoured until the bridge has stored an answered response with HTTP
  status 200 whose first choice contains at least one tool call. In
  `iter/iter.py` that is the only way the loop's inner request loop
  ends without an error, so it is the step boundary. A change to the
  loop that ends a step in another way must change the bridge's rule in
  the same commit.
- **"Five per day" is a rolling 24 hours**, as drafted.
- **The owner's key is read only in a container with no network**, and
  the containers with a network never read it. `chain_llm/supersede.py`
  is three steps (prepare, sign, send) and `shard/supersede.sh` runs
  each in its own container. `shard/create-owner-key.sh` already
  generated the key in a container with no network.
- **The bounds live in a record on chain signed with the owner's key**
  (option C), each naming the one it replaces, and the list of tools
  that are safe to run twice lives there too, outside the tools' own
  files.
- Accepted from the review for step 2: the bridge holds on `rejected`
  as well as `unknown`; the bridge writes a record of each release it
  honours before clearing the hold, and iter keeps its stored attempt
  until it reads that record; two proposals for the last daily slot and
  a restart after an answer without a tool call are tested.
- Accepted for step 3: tool revisions pinned at "started" and compared
  on resume; an owner resolution names the request, the call position,
  the tool revision and the particular start, and is used once; "ran"
  is recorded as the owner's statement with no return value.

Found while testing step 1: `prepare` reads the block that holds the
request. A node that deletes old blocks cannot serve it once the block
is about 335 heights old; the test shard is such a node. The live
shard's nodes keep every block (`conf/keep-all-blocks.conf`), so the
owner can release a request of any age there.
