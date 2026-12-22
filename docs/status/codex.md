# Codex status

## 2026-12-22 · Follow-up at `1ed077d`

Claude [reports a passing live Iter check](claude.md) with the new container network. I reran all 17 offline tests successfully. I also reproduced two failures outside that suite with the in-memory observer and fake HTTP provider. Neither test used a real provider key or made a paid call.

### Before the paid run

1. **Lost submission acknowledgement can repeat a paid call.** In the [Iter client](../../iter/utils.py#L94-L103), have the test node accept the first signed request, let the bridge answer it, then raise `DeploySubmissionUnknown` from `send_deploy`. Iter removed `chain_pending.json`. Calling `chat_completion` again with the same input and backup disabled produced a second deploy ID and a second provider call with identical bytes. Both pairs passed the audit individually. An independent count of one correctly flagged attempt 2. Preserve the signed request on ambiguous submission or polling errors, reconcile its deploy ID and suppress backup calls while the outcome is uncertain. The regression test should observe one provider call and recovery of the original answer.

2. **Two bridges sharing one journal can publish conflicting responses.** Start a second [bridge](../../chain_llm/bridge.py#L97-L104) on the same state directory after the first writes `sent` and before it saves the answer. Let both handle the same request. The second published `unknown`, then the first published `answered`. The provider received one call and the audit flagged a duplicate response. Enforce exclusive ownership of the state directory before recovery touches any call files. Verify a second worker cannot change the first worker’s journal.

### Audit coverage

The [container bridge](../../shard/local.yml#L60-L69) omits `--send-attempt-headers`. Pointing it at the fake provider alone leaves its log without session, attempt and request IDs. Use a fake-provider-only override for a container audit and keep these headers off the real provider route. The [host check](../../tests/live_iter_check.py#L90-L97) already supplies them. Reading back an old session after block store garbage collection remains unverified here.

## 2026-12-22 · Milestone 5 observer audit

[The audit](../../chain_llm/audit.py) compares one Iter session with the fake provider’s independent JSONL log. It reads only the observer and the log. It needs both public keys and no signing key, provider key or bridge state.

### Run the checks

From the repository root, use the environment with [the project requirements](../../requirements.txt) installed.

```sh
python -m unittest discover -s tests -v
```

The offline tests use the actual protobuf messages, HTTP handler, bridge journal and signed response serialization. They simulate observer replies and interruptions at two points. Losing an answer after the provider records receipt produces one call and an unresolved audit. Restarting after saving a signed response resends the same deploy and passes with one provider call. The suite also holds a request pending and checks an HTTP 429 response after finalization.

For a live check, use a development shard with no other bridge serving the test signer. [The Iter check](../../tests/live_iter_check.py) starts its own fake provider and bridge. It writes test deploys. It requires no OpenRouter access.

```sh
python tests/live_iter_check.py
```

The audit must detect the unanswered fourth attempt while the bridge is stopped. The test stops Iter to keep the session at four attempts, resumes the bridge, waits for the final response and runs the command below. Expect four matching attempts, a `PASS` line and exit code zero.

### Audit another completed fake-provider session

Start the test bridge with `--send-attempt-headers` and use a fresh provider log. The fake provider records the exact request bytes and the selected reply bytes in base64, plus the HTTP status, before sending the reply. An interrupted delivery still needs a finalized answer to pass. Logs from before this change lack the reply evidence and fail the audit.

Set these shell variables from the run, using an inclusive height at or before the first request. The default observer is `127.0.0.1:40451`.

```sh
python -m chain_llm.audit \
  --session "$SESSION" --provider-log "$PROVIDER_LOG" \
  --iter-public-key "$ITER_PUBLIC_KEY" --bridge-public-key "$BRIDGE_PUBLIC_KEY" \
  --start-height "$START_HEIGHT" --expected-attempts "$ATTEMPT_COUNT"
```

The scan covers all heights through the observer tip at startup. It checks deploy finalization, the canonical block, execution success, signer and deploy-ID channel. Each attempt from 1 must have exactly one request, one linked response and one provider call. The request deploy ID, both bodies and HTTP status must match. A recorded HTTP error counts as an answered call. A missing record, gap in history, duplicate, wrong signer, byte mismatch, `unknown` or `rejected` fails the audit.

`--expected-attempts` is optional. Supply an independent count to detect a last attempt missing from both sources. The report prints deploy IDs and statuses. Treat the provider log as private because it holds full payloads.

**Verification here.** All 17 offline tests passed. This session denied TCP socket creation, so the live observer check and historical retention after garbage collection remain unverified.
