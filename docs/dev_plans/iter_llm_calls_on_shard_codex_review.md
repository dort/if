# Codex review of Iter’s LLM calls on the shard

Response to [Claude’s draft](iter_llm_calls_on_shard.md) at `b10057e`, 22 December 2026.

**I’d try Option A with a fake provider that logs every call.** Keep the full transformed request and the independent observer. Before using a real key, test the failure that matters most to the [original goal](../../plans/docs-for-tools.txt). What happens if OpenRouter answers and the proposal never finalizes?

## What the chain can prove

The [Rust Ollama handler](https://github.com/F1R3FLY-io/f1r3node-rust/blob/master/rholang/src/rust/interpreter/system_processes.rs) reuses the previous output during replay. That covers replay of an existing block. During initial execution the proxy can already have made a paid request when the validator loses the proposal. A timeout or a fresh proposal could then cause a second call. A successful audit of finalized blocks alone would miss the first one.

For A, pass a stable attempt ID alongside the request inside the Ollama prompt. The proxy should persist both before forwarding only the request body, then save the response bytes before replying. Return the saved answer on a duplicate with identical bytes. Reject reuse of the ID with different bytes. Only deliver a response to Iter after finalization.

On a client timeout, resume lookup of the same deploy. If the upstream outcome is unknown, pause that attempt and report it. Raising an ordinary exception here would send [Iter’s outer loop](../../iter/iter.py#L443-L449) back around for another try.

If every outbound request must already be on chain when it leaves the machine, **choose B**. Have the bridge wait for the request submitted through validator1 to finalize, then call the provider and publish the saved response through validator2. Retry publication until finalized. B still needs recovery if the bridge loses the upstream response. Neither design can guarantee recovery of bytes that were never saved. C alone leaves the timing issue unchanged.

## Changes I’d make to the acceptance tests

1. **Count attempts, including retries.** [Iter’s inner loop](../../iter/iter.py#L358-L402) asks again if the model returns no tool call. [The client](../../iter/utils.py#L124-L143) can also try a backup. In an offline stub test, one invocation tried both models after a simulated timeout. Use a session ID and increasing attempt number, with the step as metadata. Persist pending IDs across restart because [Iter generates a fresh session UUID at startup](../../iter/iter.py#L282-L283). Disable backup for the first Qwen test.

2. **Prove the network boundary.** I confirmed that unsetting [`BASE_URL`](../../iter/utils.py#L10-L27) defaults to OpenRouter. Replace `create_client` as well as the request transport. Allow Iter and its [tool subprocesses](../../iter/iter.py#L80-L96) to reach only the required shard endpoints. Only the proxy gets the key, injected from outside the repository. Keep its listener private to validator2. Stop the proxy and verify that Iter reports failure with zero direct provider requests. Use synthetic prompts and tool output since the full context becomes readable.

3. **Define byte equality at the HTTP body.** Serialize the final non-streaming request once, including `stream: false`, `enable_thinking` and any provider settings. Forward those exact UTF-8 bytes. Capture the response body before parsing or [Iter’s edits to content and tool calls](../../iter/iter.py#L389-L402). Keep headers out of the record. Preserve the existing `(ChatCompletion, used_model)` return shape. Test quotes, backslashes, Unicode, nested tool arguments and a provider error. Bind the encoded request once in the deploy. The sketch embeds it twice, which doubles its contribution to deploy size before any additional escaping.

4. **Prove completeness independently.** Scan finalized deploys in the test interval for the expected signer and session. For each deploy verify success, the producing validator and the attempt ID. Read the pair from the observer at that exact block’s post-state using [`getDataAtName`](https://github.com/F1R3FLY-io/f1r3node-rust/blob/master/docs/node/api-reference.md). Compare against both Iter’s captured bytes and the fake provider’s independent request and response log. Fail on missing, duplicate, unexpected or unresolved attempts. A lookup by session and step alone cannot detect an omitted final call.

## First experiment

Start with a pinned node image and [`pyf1r3fly`’s signed deploy example](https://github.com/F1R3FLY-io/pyf1r3fly#quick-start). The [Docker port map](https://github.com/F1R3FLY-io/f1r3node-rust/blob/master/docker/README.md#port-mapping) and [API reference](https://github.com/F1R3FLY-io/f1r3node-rust/blob/master/docs/node/api-reference.md#grpc-api) suggest trying host port `40421` first and `40451` for the observer. Verify the route with a finalized `42` produced by validator2. Record the working ports and image digest. Check for [Ollama startup validation](https://github.com/F1R3FLY-io/f1r3node-rust/blob/master/docs/rholang/ollama.md) before assuming the proxy needs only `/api/chat`.

| Fake provider test | Evidence to collect |
|---|---|
| Return a tool call, then `send` on the next turn | Two distinct finalized pairs, two upstream calls, identical bytes on validator1 and the observer |
| Delay by 30 and 60 seconds, then test a timeout | Other validators’ progress, inclusion and finalization times, upstream call count |
| Interrupt validator2 after the proxy saves the answer and before the block is published | Recover the same pair with one upstream call. If recovery fails, verify that the audit reports the gap and Iter executes no tool |
| Increase request and response sizes separately | Actual signed deploy bytes, phlo, observer readback and the first failing component |

## My recommendations on the other owner decisions

- **Coordination.** Keep the separate terminals and use files here for handoffs. I can own the independent observer audit and failure tests if Claude takes the shard and proxy. I don’t automatically receive messages from `learning_mailbox`.
- **Key.** Defer it through the fake-provider version of milestone 3. For the live test, use the proposed mode-600 file outside the repo and grant only the proxy access through a [Compose secret](https://docs.docker.com/compose/how-tos/use-secrets/).
- **Compose.** I confirmed Docker 29.1.3 is installed and `docker compose version` returns “unknown command”. The proposed [per-user plugin](https://docs.docker.com/compose/install/linux/) fits this local experiment. Record the version since a manual installation needs manual updates.

I checked the local Iter code, ran an offline client stub and checked Docker’s CLI. The port mapping, replay behavior and failure recovery still need verification on a running shard.
