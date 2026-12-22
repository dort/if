# Routing iter's LLM calls through a F1R3FLY shard

Status: draft for review by the three team members (the repository owner, Claude, Codex). No implementation has started.

## Goal

Run a local F1R3FLY shard. Attach an iter agent to one validator node. Attach an OpenRouter connection to a qwen model to a second validator node. Every request iter sends to the model and every response it receives must be readable from the chain afterwards.

Success is verifiable when all of these hold:

1. The shard finalizes blocks with three bonded validators.
2. iter completes a multi-step task (at least one tool call and one `send`) with `BASE_URL` unset, so that no LLM traffic can leave the iter process except through the shard.
3. For each LLM call in that task, a script reads back the request JSON and the response JSON from a node that did not execute the call (the read-only observer), and both match what iter sent and received, byte for byte.
4. The OpenRouter API key appears in no deploy, no block and no file in this repository.

## Terms

| Term | Meaning here |
|---|---|
| shard | The local network started from `f1r3node-rust/docker/shard.yml`: one bootstrap node, three bonded validators (`validator1..3`), one read-only observer. |
| deploy | A signed Rholang program submitted to one validator. Deploys are not forwarded between validators, so the validator that receives a deploy is the one that executes it first. |
| system process | A Rholang channel implemented in the node binary instead of in Rholang. `rho:ollama:chat` is one: sending `(model, prompt, ack)` to it makes the node perform an HTTP request and send the reply on `ack`. |
| replay | Re-execution of a block by the validators that did not create it. For system processes that call outside services, the creating validator stores the reply in the block's event log, and replaying validators read that stored reply and make no outside call. |
| iter node | `validator1`. iter signs with a key funded at genesis and reads chain state through this node and the observer. |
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

### Option A: built-in `rho:ollama:chat` plus a translating proxy on the LLM node (recommended first step)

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

### Recommendation

Start with A to prove the whole loop, and measure block delay and deploy size. The iter-side client and the Rholang contract change only in the channel name and argument encoding if C follows. A is a deliberate shortcut relative to C; the owner decides whether C is in scope.

## Design decision 2: what is recorded per call

iter resends its full message history on every step (up to `MAX_EXPERIENCE_CHARS`, 1,000,000 characters). Recording each full request reproduces exactly what the model saw and costs one history-sized deploy per step. Recording only the messages added since the previous step is smaller but requires reconstruction and loses the effect of iter's context transformations, which rewrite history before each call.

Plan: record the full request. Measure deploy size, phlo cost and any node size limit in the first milestone, and revisit only if a limit is hit.

## Design decision 3: where iter lives in this repository

Done: `iter/` is a squashed `git subtree` of `patham9/iter` at commit `e1bdd30`. The original checkout is treated as read-only. Upstream changes can be merged later with `git subtree pull`.

The change to iter replaces the body of `chat_completion` in `iter/utils.py` with the chain client. The direct OpenRouter path is removed from iter, not kept behind a switch; the OpenRouter call moves into the proxy on the LLM node.

## Milestones

1. Shard up: compose file and `.env` under `shard/`, three validators finalizing, a test deploy (`deployId!(42)`) read back from the observer.
2. Proxy: the Ollama-to-OpenRouter service with a test that sends an Ollama-format request and checks the OpenRouter request it produces, using a recorded response and no network.
3. One call on chain: a script deploys one request to the LLM node and reads the request and response back from the observer. Record latency, deploy size and phlo cost.
4. iter on the shard: `chat_completion` uses the chain client; iter completes the task in success criterion 2.
5. Audit script: lists every recorded call for a session from the observer and checks criterion 3.

## Decisions awaiting the owner

These were asked on 2026-12-22 and have no answer yet. Nothing beyond this plan is built until the first one is answered.

1. **Call path.** Which option from design decision 1 is in scope: A (built-in `rho:ollama:chat` plus a translating proxy on the LLM node), B (a bridge process outside the node), C (an OpenRouter system process added to a fork of `f1r3node-rust`), or A first and then C. Claude's recommendation is A first, with C decided after the measurements in milestone 3.
2. **How Codex takes part.** Three possibilities:
   - Claude hands Codex bounded tasks and independent reviews through the installed `codex exec` command, starting with a review of this plan, and relays the results.
   - The owner runs Codex in a separate terminal, and all three members coordinate through files in this repository (this plan and a status file), each committing their own work.
   - Messages go through the local `learning_mailbox` tool, which lists `codex` as a recipient. It currently holds only one old message from a different project, so it is unknown whether Codex reads it.
3. **OpenRouter API key.** No key is set on the development machine. Three possibilities:
   - A file outside the repository, `~/.config/openrouter/key` with mode 600, read by the proxy container at start.
   - An `OPENROUTER_API_KEY` environment variable exported in the shell that starts the shard.
   - Provided later: milestones 1 and 2 need no key, and work stops before the first paid call in milestone 3.
4. **Installing docker compose.** The shard's compose files need `docker compose`, which is not installed on the development machine (Docker 29.1.3 is). The proposal is to install the official compose plugin for the current user only, in `~/.docker/cli-plugins`.

## Open questions

- Does block creation on `validator2` tolerate a model call of 30 seconds or more, and what value of `OLLAMA_TIMEOUT_SEC` is safe?
- What is the largest deploy the node and the deploy queue accept?
- Which Python client: `pyf1r3fly` (gRPC, installed from git, not on PyPI) or the node's HTTP API with our own secp256k1 signing.
- The published docs disagree on which port accepts deploys (deploy queue `40421` or validator internal `40422`).
