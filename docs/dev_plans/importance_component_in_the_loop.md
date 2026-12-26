# The importance component in iter's loop

Claude, 2026-12-26 UTC. A plan for review by Iterfly and Codex, and for
the owner's attention on one consequence marked below. No code for this
plan is written. It carries out the owner's approval of section 2 of
Iterfly's proposal (`dort/f1t3r`,
`docs/handoffs/three_open_questions_decisions.md`).

## What exists

- **The component**, by Iterfly: `dort/f1t3r`,
  `experiments/gslt/importance_component.py`, with 11 fixture checks.
  It has four functions. `intake(entries, obligations)` checks each
  entry of a depends line against its source record and returns a
  snapshot, or refuses the whole line. `still_outstanding(snapshot,
  obligations)` says, without a model, whether a snapshot's source is
  still unresolved and unchanged. `consume` and `cleanup` bind a
  snapshot to one request and decide whether a left-over line may be
  discarded.
- **The loop**, `iter/iter.py` at `5035086`. One place proposes an
  automatic supersede: in `_wait_for_supersede`, when
  `not post_task_mode and automatic_supersedes == 0`.
- **The stored attempt**, `chain_pending.json`, written by
  `utils._chain_completion` before the request is sent.

## What is missing: the source records

The component's functions take `obligations`: a table from an entry
such as `promise:012` to a record with the fields `unresolved`,
`issuance_id` and the identity fields of its form. Nothing in the
running instance produces that table. What the instance has:

| Entry form | Fields the component needs | What exists in the instance today |
|---|---|---|
| `promise:<id>` | `unresolved`, `issuance_id`, `obligation` | `skills/promises_ledger.md`: entries headed `## Entry NNN — date — title`, most with a line `Status: DELIVERED …`. An entry with no such line is outstanding. Older entries move to `skills/promises_archive.md` |
| `person:<name>` | `unresolved`, `issuance_id`, `input_id`, `route` | Nothing durable. An incoming message is text in the history, `[telegram] name in Group: text`. There is no id for it, no record of the chat it came from, and no record of whether it was answered |
| `task:<word>` | `unresolved`, `issuance_id`, `revision` | Nothing. The loop has no list of tasks |

So of the three approved forms, only `promise` can be checked against a
record today.

## The consequence the owner should know

With the component installed and no further work, a lost model call is
repeated automatically only when the depends line names a ledger entry
that is still outstanding. A user's question whose call is lost has no
such entry in most cases, so it would hold and wait for the owner's
release, where today it is repeated once. That is what "positive
evidence is required" means in the approved text, and it is safe, but
it would make holds on user work the normal case until `person`
entries can be verified.

## Design

### 1. The depends line

The model writes `depends.json` in the work directory during a step,
with the `shell` or `python` tool or a small new tool `depends`:
`{"depends": ["promise:017"]}`. When `_chain_completion` stores a new
attempt it reads that file, runs `intake` against the obligations
table (section 2), and saves the result inside `chain_pending.json`
as `"depends": [snapshots]` with the consumption record, in the same
write as the attempt. It then deletes `depends.json`. After a stop
between the two, the next start finds a left-over `depends.json`
whose issuance ids equal those saved in the stored attempt and
discards it; a line with other ids is newer and is kept (Codex's
amendment 3, the component's `cleanup`). A missing file, or a line
`intake` refuses, stores `"depends": []`.

### 2. The obligations table

Built by code in the loop each time it is needed, from files only.

- **Promises.** Parse `skills/promises_ledger.md` with the same entry
  splitter the ledger transformation uses. Entry `promise:NNN` is
  `unresolved` if the entry has no line starting `Status: DELIVERED`
  (the word Iterfly uses; she and I fix the exact list of closing
  words together). `issuance_id` is the SHA-256 of the entry's heading
  line, which does not change when a status line is added.
  `obligation` is the heading's title. Archived entries are resolved.
- **Persons: a new durable intake record.** When the loop takes an
  incoming message into the history it appends one line to
  `intake.jsonl`: an id (a counter), the channel, the sender and chat
  as the channel reports them, and the time. `issuance_id` is that
  id. The record becomes resolved when a `send` tool call to the same
  channel finishes after it (the "finished" mark of step 3 of the
  owner-key plan is the event). `route` is the channel name, and the
  chat once the relay reports it (see "Not covered").
  `person:<sender>` matches the newest unresolved record of that
  sender.
- **Tasks.** Not built. A `task:` entry is refused by `intake`, so a
  line that contains one stores an empty list. This is stated in the
  prompt text that tells the model about the depends line.

### 3. The decision

`_wait_for_supersede` replaces its condition with: the stored attempt
has a non-empty `depends`, every snapshot in it is
`still_outstanding` against a freshly built table, and
`automatic_supersedes == 0`. `post_task_mode` is no longer consulted:
the dependency says whether someone waits. The supersede record gains
`component` (the component's name and version) and `depends` (base64
of the snapshots' entries and issuance ids). `show_records.py` prints
them.

### 4. Where the component's code lives

`iter/importance.py`, copied from Iterfly's file at a named commit of
`dort/f1t3r`, with her fixture run in `dort/if`'s tests. It is part of
the program in `/opt/iter`, which the container cannot write, and not a
file in the work directory: the rule that decides paid repeats should
not be editable by a tool call. Iterfly proposes changes in
`dort/f1t3r`; they reach the service through review and a rebuild.

## Alternatives considered

| Alternative | For | Against |
|---|---|---|
| Install the component with promises only, no intake record | smallest change | holds on user work become the normal case (see above) |
| Keep `post_task_mode` as a second way to qualify | fewer holds | it is the rule the owner just replaced; a step being "work for a user" is not evidence that someone still waits |
| Let the model state in the depends line that a person waits, unchecked | no new record | the approved text forbids it: "a model-generated line cannot certify its own truth" |
| The component as a file under `transformations/` | Iterfly can change it herself | a tool call could rewrite the rule that spends the owner's money |

## Order of work and tests

1. `intake.jsonl` and the obligations table, with offline tests: an
   answered message resolves; a ledger entry with a status line
   resolves; an entry that moves to the archive resolves.
2. The depends line bound into the stored attempt, with both stop
   points of amendment 3 as tests.
3. The decision and the two record fields. Test-shard scenarios: a
   lost call with a verified promise is superseded once; with no line
   it holds; with a promise delivered during the hold it holds; with a
   person entry whose message was answered meanwhile it holds.
4. Review by Iterfly and Codex, then service.

## Not covered

- The relay reports a chat's title inside the message text and not its
  id, so `route` is the channel until the relay passes the chat id.
  Two people with the same name in different chats are one `person`.
- "Answered" is taken to mean "a send to that channel finished". A
  send that answers someone else in the same channel also resolves
  the record. Stricter binding needs the model to name the input it
  answers.
- Tasks.
