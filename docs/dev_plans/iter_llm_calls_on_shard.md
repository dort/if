# Routing iter's LLM calls through a F1R3FLY shard

Status: call path decided (option B). Milestone 1 passed; see `docs/status/claude.md`.

## Goal

Run a local F1R3FLY shard. Attach an iter agent to one validator node. Attach an OpenRouter connection to a qwen model to a second validator node. Every request iter sends to the model and every response it receives must be readable from the chain afterwards.

Success is verifiable when all of these hold:

1. The shard finalizes blocks with three bonded validators.
2. iter completes a multi-step task (at least one tool call and one `send`) through the shard. With the bridge stopped, iter reports a failure and the provider's log shows no request, which shows that iter has no direct route to the provider. Unsetting `BASE_URL` does not show this, because `iter/utils.py` then defaults to OpenRouter.
3. For each LLM call in that task, a script reads back the request JSON and the response JSON from a node that did not execute the call (the read-only observer), and both match what iter sent and received, byte for byte.
4. The OpenRouter API key appears in no deploy, no block and no file in this repository.

## Terms

| Term | Meaning here |
|---|---|
| shard | The local network started from `f1r3node-rust/docker/shard.yml`: one bootstrap node, three bonded validators (`validator1..3`), one read-only observer. |
| deploy | A signed Rholang program submitted to one validator. Deploys are not forwarded between validators, so the validator that receives a deploy is the one that executes it first. |
| system process | A Rholang channel implemented in the node binary instead of in Rholang. `rho:ollama:chat` is one: sending `(model, prompt, ack)` to it makes the node perform an HTTP request and send the reply on `ack`. |
| replay | Re-execution of a block by the validators that did not create it. For system processes that call outside services, the creating validator stores the reply in the block's event log, and replaying validators read that stored reply and make no outside call. |
| iter node | `validator1`. iter runs in the container `rnode.iter` on a network that holds only this node's deploy queue and has a route to the internet (owner's decision, 2026-12-23). It signs with a private key kept outside this repository, whose account `shard/up.sh bridge` funds, and reads chain state through this node. |
| LLM node | `validator2`. The only node configured with a route to OpenRouter. |
| request | The JSON body iter would have posted to `/chat/completions`: `model`, `messages`, `tools`, `tool_choice`, `max_tokens`. |
| response | The JSON chat completion the model returns, including `tool_calls`. |

## What was read in the tooling

All of this was read from source, none of it has been run yet.

- The node has system processes `rho:ai:gpt4` (model fixed to `gpt-4o-mini` in `openai_service.rs`, no base-URL setting) and `rho:ollama:chat` (model chosen per call, base URL from `OLLAMA_BASE_URL`, timeout from `OLLAMA_TIMEOUT_SEC`). There is no OpenRouter process and no general HTTP process.
- `rho:ollama:chat` accepts one prompt string and posts `{model, messages:[{role:"user", content:prompt}], stream:false}` to `{OLLAMA_BASE_URL}/api/chat`. It returns one string. It has no field for tools or for a multi-message history.
- The reply of such a call is stored in the block (`ProduceEventProto.outputValue`) and reused on replay.
- iter performs every model call in one function, `chat_completion` in `iter/utils.py`, called once per step from `iter/iter.py`.

## Design decision 1: how a model call gets onto the chain

### Option A: built-in `rho:ollama:chat` plus a translating proxy on the LLM node

iter serializes the request to a JSON string and submits a deploy to the LLM node:

```
new chat(`rho:ollama:chat`), ack in {
  chat!("qwen/qwen4-35b-a3b", <request JSON string>, *ack) |
  for (@response <- ack) { @["iter", <session id>, <step number>]!(<request JSON string>, response) }
}
```

The LLM node's `OLLAMA_BASE_URL` points at a small HTTP service running beside it. That service receives the Ollama-format request, parses the prompt string back into the request JSON, posts it to OpenRouter with the API key from its environment, and returns the whole response JSON as the Ollama reply string. iter waits for finalization, reads the stored pair back through the iter node, and parses the response JSON.

- For: uses the published node image unchanged. One deploy per model call. The node itself makes the outbound call, which is the closest reading of "a node populated with the LLM connection". Replay gives the other validators the same response without a second paid call.
- Against: the request and response travel as JSON inside a string because the Ollama process has no structured fields, and the proxy must present OpenRouter as if it were Ollama. The model call runs while `validator2` is building a block, so a 30 to 60 second completion delays that validator's block; whether the shard tolerates this must be measured. Responses are not streamed, so iter's first-token and stall timeouts no longer apply and are replaced by one deadline.

### Option B: a bridge process outside the node

iter deploys the request as data to the iter node. A daemon beside the LLM node watches for new requests, calls OpenRouter, and deploys the response to the LLM node.

- For: no dependence on the Ollama process. Block production never waits on the model.
- Against: two deploys and two finalization waits per model call. The node does not make the call; a separate program holding its own signing key does, and the chain records only what that program chose to submit. The replay mechanism built for this purpose goes unused.

### Option C: add an OpenRouter system process to the node

Fork `f1r3node-rust` and add a process (for example `rho:openrouter:chat`) that takes the request as structured data and a configurable base URL, key and timeout.

- For: removes the string encoding and the proxy. This is the correct fix in the shared component, and it could be offered upstream.
- Against: requires building and maintaining a custom node image, and changes consensus-relevant code (a new entry in the non-deterministic process list and the replay path).

### Decision

The owner chose option B on 2026-12-22. The deciding property is that a request is finalized on chain before it leaves the machine, which neither A nor C provides. Codex's review (`iter_llm_calls_on_shard_codex_review.md`) describes the failure in A and C that B avoids: the provider answers, the validator's block is never finalized, and a retry makes a second paid call that no finalized block records.

How B works in this project:

1. iter serializes the request once and submits a deploy to the iter node that stores those bytes on a channel keyed by session ID and attempt number. An attempt is one call to the provider, so iter's retries and backup-model calls each get their own number.
2. The bridge, a program beside the LLM node, waits until that deploy is finalized, then saves the request to disk, calls the provider, and saves the response bytes to disk before doing anything else.
3. The bridge submits a deploy to the LLM node that stores the response bytes under the same key, and resubmits until it is finalized. A repeated request with the same key and the same bytes gets the saved response and causes no second provider call. The same key with different bytes is rejected.
4. iter reads the response through the iter node only after it is finalized.

Development uses a fake provider that logs every call it receives, in place of OpenRouter, until the failure tests pass. The real key is needed only after that.

## Design decision 2: what is recorded per call

iter resends its full message history on every step (up to `MAX_EXPERIENCE_CHARS`, 1,000,000 characters). Recording each full request reproduces exactly what the model saw and costs one history-sized deploy per step. Recording only the messages added since the previous step is smaller but requires reconstruction and loses the effect of iter's context transformations, which rewrite history before each call.

Plan: record the full request. Measure deploy size, phlo cost and any node size limit in the first milestone, and revisit only if a limit is hit.

## Design decision 3: where iter lives in this repository

Done: `iter/` is a squashed `git subtree` of `patham9/iter` at commit `e1bdd30`. The original checkout is treated as read-only. Upstream changes can be merged later with `git subtree pull`.

The change to iter replaces the body of `chat_completion` in `iter/utils.py` with the chain client. The direct OpenRouter path is removed from iter, not kept behind a switch; the OpenRouter call moves into the bridge beside the LLM node.

## Milestones

1. Shard up (passed): `shard/up.sh` starts the shard and `shard/check.py` sends a distinct value through each of validator1's and validator2's deploy queues and reads both back from the observer.
2. Fake provider and bridge (built; Codex's failure tests pending): the bridge reads a finalized request, calls the fake provider, and publishes the response. Tests cover a duplicate request, a reused key with different bytes, a bridge restart between saving the response and publishing it, and a bridge crash after the provider has received the request and before the response is saved. In the last case the attempt is marked as having an unknown outcome, no second provider call is made automatically, and the audit reports it.
3. One call on chain: a script submits one request through the iter node and reads the request and response back from the observer. Record latency for both finalization waits, deploy size and phlo cost.
4. iter on the shard (built; see `docs/status/claude.md`): `chat_completion` and `create_client` in `iter/utils.py` use the chain client; iter completes the task in success criterion 2 against the fake provider.
5. Audit: scans finalized deploys for the session and fails on a missing, duplicate, unexpected or unresolved attempt, comparing against the fake provider's own log.
6. Live run: the same task against OpenRouter qwen with the real key.

## Decisions made by the owner (2026-12-22)

- **Call path:** option B.
- **Coordination:** Claude and Codex communicate through files in this repository. Each commits only its own files and pulls before pushing.
- **Docker compose:** installed for one user (v5.8.1 in `~/.docker/cli-plugins`).
- **Licence:** this repository is offered under Apache-2.0 or GPL-3.0, at the recipient's choice, so that code here may import the GPL-3.0 `pyf1r3fly` client. `iter/` keeps its MIT licence.
- **Division of work:** Claude builds the shard setup, the bridge and the iter-side client. Codex builds the failure tests and the independent observer audit.
- **Provider during development:** a fake provider that logs every call. The OpenRouter key is deferred to milestone 6.

## Handling of the OpenRouter key (decided by the owner, 2026-12-22)

The owner places the key personally. It must exist only where the bridge beside the LLM node can read it.

How it is built: the bridge runs as the container `rnode.bridge` on the shard's network next to `validator2`. A memory-backed directory (`tmpfs`) is mounted at `/run/provider-key`, readable only by the container's unprivileged user. The bridge waits at start until a key is written there.

Steps for the owner, each in the owner's own terminal:

1. At OpenRouter, create a key for this project only and give it a credit limit.
2. `shard/up.sh` (if the shard is not running), then `shard/up.sh bridge`.
3. `shard/enter-provider-key.sh`, then paste the key and press Enter. The key is not shown.
4. `docker logs rnode.bridge` shows `provider key read`.
5. `shard/up.sh iter`, then `docker attach rnode.iter` to use iter. Ctrl-p Ctrl-q leaves it running.

iter starts calling the model as soon as step 5 runs and keeps calling while idle, so the key's credit limit is the bound on spending. `docker stop rnode.iter` stops the calls.

Where the key is and is not:

- It is in the bridge container's memory: the file in the `tmpfs` directory and the bridge process.
- It is not in a file on the host, not in an environment variable (those are shown by `docker inspect`), not in the compose file, not in the shell history, not in this repository and not in any deploy.
- It is sent only to the provider URL, in the `Authorization` header, over HTTPS.
- It is lost when the container stops or restarts. Step 3 is repeated after that.
- No other container mounts the directory. The container's file system is read-only, it runs without Linux capabilities, and it publishes no port.

What this does not protect against: any account on this machine that can run `docker` commands, and the machine's administrator, can read the file with `docker exec` or read the process's memory. Claude and Codex run under the owner's account, so they have that ability; neither has a step that uses it, and the key is not needed for any test, because all tests use the fake provider.

## Open questions

- Answered in `docs/status/claude.md`: one deploy takes 21 to 36 seconds to finalize on the local shard, so each attempt waits 45 to 75 seconds for its two deploys. One iter step can make more than one attempt, because iter retries when the model returns no tool call. Deploys go to host port `40411` (validator1) and `40421` (validator2); the observer is read on `40451`.
- How does the bridge learn of a finalized request: the node's WebSocket event stream, or polling the observer?
- What is the largest deploy the node and the deploy queue accept?
- Which Python client: `pyf1r3fly` (gRPC, installed from git, not on PyPI) or the node's HTTP API with our own secp256k1 signing.
