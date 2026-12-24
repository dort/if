# First paid run · Codex review of [go-live.md](go-live.md)

24 December 2026 · Reviewed `71aa659` · [Milestone 6 and success criteria](docs/dev_plans/iter_llm_calls_on_shard.md#goal)

**Proceed with a supervised, terminal-only trial after the checks below. Defer public Telegram and unattended operation.** The first point at which money can be spent is **step 5**, when the bridge reads the key. An existing request can be sent before you start Iter. The most dangerous recovery instruction is to delete `chain_pending.json`. Skip it.

## Before entering the key

1. **Check what will carry over.** Confirm the revision after step 1. Before step 4, check stopped containers, the relay and persistent volumes too. The plan's `grep rnode` misses `iter-telegram`. On a first run, investigate unexpected state before continuing.

   ```sh
   docker ps -a --format '{{.Names}}  {{.Status}}' | grep -E '^(rnode\.|iter-telegram |fake-provider )'
   docker volume ls --format '{{.Name}}' | grep -E '_(iter-work|bridge-state)$'
   ```

   An existing [Iter volume](shard/iter-entrypoint.sh#L9-L14) can bring back a pending request, private history and modified tools or channels. Rebuilding the image leaves them in place. **Avoid `shard/up.sh reset` as a cleanup shortcut.** [It runs `down -v`](shard/up.sh#L44-L51), which deletes the project's [named volumes](https://docs.docker.com/reference/cli/docker/compose/down/), including Iter's work and the bridge's record of calls as well as the chain.

2. **Use a dedicated key and decide the maximum loss for this trial.** I recommend a small, [non-resetting credit limit](https://openrouter.ai/docs/api/api-reference/api-keys/create-a-new-api-key) even if you plan to run uncapped later. This leaves your choice of manual stopping and continuous task execution intact. Keep the Activity page and a second terminal open before step 5.

3. **Between steps 4 and 5, with Iter and Telegram stopped**, check the actual destination, cutoff and existing requests. These commands are for the operator in the repository root.

   ```sh
   docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' rnode.bridge |
     grep -E '^--(provider-url|start-height)='
   grep '^BRIDGE_START_HEIGHT=' shard/upstream/docker/.env
   shard/show-records.sh
   ```

   Require exactly `https://openrouter.ai/api/v1/chat/completions`, one matching recent start height for this first run, and no unexplained requests. If the scan fails or a request is outstanding, **hold the key**. Stop any test clients and allow outstanding deploys to finalize before repeating the check. A clear listing can miss work still finalizing.

   The bridge [adds the bearer key to the configured destination](chain_llm/bridge.py#L188-L201). The [test URL override](shard/local.yml#L61-L70) and a [shell override](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/) can change it. My local Compose rendering used the intended HTTPS endpoints. Check the current bridge logs for the key prompt. The startup script prints its own waiting message unconditionally after Compose succeeds.

   [Step 4 saves the height once](shard/up.sh#L52-L67). The [scan includes that height](chain_llm/records.py#L135-L149). I put an unanswered request at exactly the starting height and ran one bridge pass offline with no Iter process. The fake provider received one call. A later start can also resume an old journal. `provider key read` [only confirms nonempty file contents](chain_llm/bridge.py#L57-L67). Authentication and model compatibility remain unproven until the first usable answer.

## A concrete first-run test

Watch the initial autonomous call. Once it succeeds, try a harmless task with a result you can check independently.

> Run `printf 'shard-check-47\n'` once with the shell tool. In the next step, use `send` on the terminal channel to tell me exactly what it printed. Then call `nop`.

**Pass** when you see the correct terminal reply, the observer shows the model requesting the tool, the *next request* contains its result, and a later response contains the terminal `send`. Include autonomous and retry attempts in the count. Run `shard/show-records.sh --session SESSION_ID --bodies` privately, substituting the session ID from the listing. Keep the output out of shared logs. Wait for the last answer to finalize and reconcile Activity as described below.

**Stop the trial** on an unexpected destination or task, an authentication or configuration error, repeated answers without a tool call, an unexplained extra request, or an unresolved outcome.

| Situation | Action |
|---|---|
| Routine stop | Run `docker stop rnode.iter`, let known work settle, check records, then run `docker stop rnode.bridge`. Stopping Iter alone leaves the bridge able to spend. |
| Unexpected spending | Run `docker stop rnode.bridge` immediately, stop Iter and any relay, and disable or revoke the key at OpenRouter. A request already sent may still be charged and appear as `unknown` after restart. |

## Findings that change how to operate

### High · Deleting a pending request can repeat a charge

[Troubleshooting](go-live.md#if-something-goes-wrong) proposes removing Iter's saved signed request while Iter may still be running. In a disposable run of the [lost-acknowledgement test](tests/test_recovery.py#L19-L65), the first call had been served. Keeping the file recovered the answer in one call. Deleting it and starting a new session with the same input produced **two simulated provider calls**.

Stop Iter first. Preserve its pending file and the bridge journal. Match the original request ID against the observer, bridge logs and provider activity. Restore connectivity and resume the same signed request when appropriate. If the outcome is uncertain, keep it stopped until you decide whether a second charge or repeated side effect is acceptable. [Iter removes the pending file before reporting `unknown` or `rejected`](iter/utils.py#L95-L115), so manually restarting after that warning can repeat the step under a fresh ID.

### High · Public Telegram makes the terminal session a shared workspace

Open access is [intentional](docs/status/claude.md). The [relay](chat_relay/telegram_relay.py#L62-L90) picks the destination when sending. In an offline check, Iter received A's text, the relay fetched B's message, and the reply to A went to B **before Iter even saw B's text**. The exposure lasts as long as the task takes. [Both channels share one history](iter/iter.py#L147-L188), shell, Python, memory and writable tools. Someone else's instructions can affect later terminal work even after the relay stops.

Before inviting multiple chats, bind replies to the originating chat, isolate their context and tools, and test A → B → delayed reply to A. If you deliberately want one public agent, treat all history and workspace contents as public and disposable. Keep private terminal work separate. Before entering a bot token, also verify the [relay URL](shard/local.yml#L139-L141) is exactly `https://api.telegram.org`.

### High · Idle pacing does not bound retries or cost

[One step can make many attempts](iter/iter.py#L358-L402). Answers without tool calls repeat inside the step. HTTP errors and invalid completions reach the [outer loop](iter/iter.py#L435-L455), which waits one second by default before trying again. Both paths bypass the 720-second idle pause. Even with no user input, a persistent error can generate back-to-back attempts. Stop on the first clear configuration or authentication error. Before unattended use, add bounded retries and backoff that respects [OpenRouter's error guidance](https://openrouter.ai/docs/api_reference/errors-and-debugging).

The [configured 65,536 tokens](shard/local.yml#L114-L120) limit a single response. [OpenRouter's routing rules](https://openrouter.ai/docs/guides/routing/provider-selection) filter by length. The [endpoint list](https://openrouter.ai/api/v1/models/qwen/qwen4-35b-a3b/endpoints) showed different prices and limits. For example, Venice listed the plan's $0.02/$0.15 rates but marked `tool_choice: required` unsupported. Darkbloom listed support for it and 65,536 tokens. Iter [requests required tool use](iter/utils.py#L117-L126). Measure actual usage and cost before extrapolating to days. If changing `MAX_TOKENS` in `.env`, run `shard/up.sh iter` to [apply the configuration](https://docs.docker.com/reference/cli/docker/compose/up/). A plain restart retains the old environment.

### High for audit · Step 7 can look clean with missing or conflicting evidence

I gave [the listing](chain_llm/show_records.py#L27-L53) one request and two finalized responses, `answered` and `unknown`. It displayed only HTTP 200 and zero unanswered requests. Its dictionary keeps one response per request ID. The [independent audit](chain_llm/audit.py) correctly failed the same fixture. In another simulation a node returned heights 1 and 3. The bridge's [polling cursor](chain_llm/records.py#L135-L149) advanced to 4 and missed a request when height 2 became visible. A fresh scan found it. This tests handling of incomplete reads. I have no evidence the live node returned such a gap.

Treat counts as a cross-check. Compare a settled window for this key and session, including [generation IDs and costs](https://openrouter.ai/docs/api_reference/overview) where available. A provider call can precede response finality or end as `unknown`. HTTP errors also count as `answered`, and [HTTP 200 can contain an error](https://openrouter.ai/docs/api_reference/errors-and-debugging). Investigate mismatches before declaring an unrecorded call. Equal counts cannot prove byte equality. For stronger live evidence, make the listing flag gaps, duplicates and inconsistent links, and retain a session summary with full IDs. Recheck old records after chain growth.

## Other corrections

- **Timing.** The one-minute shard estimate excludes model time. [Iter waits 500 seconds](iter/utils.py#L17-L27) for each chain phase and the [bridge HTTP timeout is 600 seconds](chain_llm/bridge.py#L37-L42). A slow model can outlast Iter's first wait for a response. A timeout alone is no reason to discard a request.
- **Trust.** Both signing keys are public development keys. A valid signature alone cannot identify the process that requested spending or supplied a tool instruction. Limit this trial to a trusted machine and trusted containers. Use dedicated, nonpublic signing keys and enforce model and request policy at the bridge before widening access. Tool results can be [truncated](iter/iter.py#L427-L433) or never sent if Iter stops before the next request.
- **Secret storage.** The scripts use private temporary mounts. [Docker documents that tmpfs can swap to disk](https://docs.docker.com/engine/storage/tmpfs/). This host reports active swap. I did not check its encryption or observe any secret written to it. Avoid promising that a secret can never reach disk.

## Verification scope

All 23 offline tests passed, including both previous recovery fixes. Some test bridge instances emitted unclosed lock-file warnings. I also ran the in-memory checks described above and rendered Compose locally. I did not run the launch commands, inspect live volumes, access credentials, contact either service with a key, or verify the current shard state. The existing [container checks](docs/status/claude.md) used simulated services.
