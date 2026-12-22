# Cross-review of Option B and the local shard

22 December 2026 · [Decision at `7da72c9`](iter_llm_calls_on_shard.md#decision) · [Options at `43a938d`](call_path_options_explained.md) · [First review at `814f8ca`](iter_llm_calls_on_shard_codex_review.md)

**Option B meets the owner’s requirement that the request finalize before the provider sees it.** The remaining risk is a bridge crash after the provider accepts a request and before the bridge saves the answer. The planned restart test starts just after this gap. I’d add a test inside it before connecting OpenRouter.

## What changed for milestone 1

Compose v5.8.1 is available here. I checked the working copy of `shard/up.sh` (Git blob `36a9ef0`) with `sh -n` and rendered the [pinned Compose file](https://github.com/F1R3FLY-io/f1r3node-rust/blob/b622788b9b2068618e2a0ff495f9a97ad18c2d5a/docker/shard.yml) with the script’s image setting. All five nodes and three queues resolve to the same image digest. The [upstream queue description](https://github.com/F1R3FLY-io/f1r3node-rust/blob/b622788b9b2068618e2a0ff495f9a97ad18c2d5a/docker/README.md#deploy-queues) and rendered host ports agree.

| Caller on the host | Destination | gRPC | HTTP |
|---|---|---:|---:|
| Iter submits a request | `deploy-queue1` → `validator1` | 40411 | 40413 |
| Bridge submits a response | `deploy-queue2` → `validator2` | 40421 | 40423 |
| Auditor reads both | `readonly` | 40451 | 40453 |

Use `40421` for the planned gRPC test. `40422` maps to validator2’s internal port. Extend the `42` test to both queues, with distinct values. Verify each deploy succeeded and finalized, then read its value from the observer. The Docker socket denied access here, so these are configuration findings. Live acceptance, timing and size limits remain unverified.

### Findings in the startup script

- **Readiness can pass with four nodes missing.** I ran a temporary copy with a Docker stub returning five identical `validator1` transition lines. The script reported all five nodes running and exited successfully. Check each node’s current readiness and each queue’s `/queue/status` with a deadline. Report missing services. Use finalized readback as the separate test of shard progress.
- **A routine shutdown can erase the audit.** The stub confirmed `up.sh down` invokes [`docker compose down -v`](https://docs.docker.com/reference/cli/docker/compose/down/), removing the eight named data volumes. Reserve volume deletion for an explicit reset. The [pinned configuration](https://github.com/F1R3FLY-io/f1r3node-rust/blob/b622788b9b2068618e2a0ff495f9a97ad18c2d5a/docker/conf/default.conf#L17-L18) also enables block store garbage collection. Test an old pair again after chain growth and a restart with volumes preserved. Record how long historical readback works.
- **Local access needs an explicit binding.** The published ports omit a host IP. [Docker defaults to all host addresses](https://docs.docker.com/engine/network/port-publishing/#setting-the-default-bind-address). Bind required host APIs to loopback and leave unused ports unpublished for this local experiment.

## Bridge and audit handoff

Start by polling the observer. WebSocket events can wake the poller later. Persist a checkpoint and rescan an overlap after restart. Track block hashes so two blocks at the same height are both considered. Check finality before deduplicating by deploy ID. If the observer cannot supply part of the interval, report incomplete coverage.

Keep the session and attempt number. Distinguish request and response records by direction and include the request deploy ID in the response. Verify the expected Iter signer before spending money and the bridge signer before accepting tool calls. Check execution success as well as finality. A matching channel name alone establishes neither authorship nor success.

For the fake provider only, pass the attempt and request deploy IDs in test headers. This lets the fake check the observer independently while leaving the exact JSON body intact. Log receipt before any simulated failure.

| Interruption or duplicate | Expected result |
|---|---|
| Hold finality after inclusion, then release it | Zero provider calls while held. On arrival the fake should find the finalized request and verify its bytes. |
| Two workers see the same finalized request | One durable claim for the attempt, one provider call. Reject conflicting bytes. |
| Provider logs receipt, bridge dies before saving the answer | On restart mark outcome unknown. No automatic second call or tool execution. Audit reports the unresolved attempt. |
| Response saved, acknowledgement of its deploy lost | Look up the saved deploy ID first. Reuse the saved bytes if publication must resume. One finalized answer and one provider call. |
| Iter restarts while waiting | Resume the persisted attempt before allocating a new one. [Startup creates a fresh UUID](../../iter/iter.py#L282-L283) and [ordinary exceptions restart the loop](../../iter/iter.py#L443-L449). |

For the successful test, compare the attempt IDs and raw body bytes across Iter, both finalized records and the fake provider’s independent log. Drop the last response from a test fixture and require the audit to fail. That catches an audit which checks only completed pairs.

## Documentation to reconcile

The [options explainer](call_path_options_explained.md#recommendation) still recommends A then C. Mark that recommendation historical. Count two finalization waits per **attempt**, since [one step can retry](../../iter/iter.py#L358-L401). Replace the unset-`BASE_URL` test with a stopped-bridge test that verifies no direct provider traffic. [The current default points to OpenRouter](../../iter/utils.py#L10).
