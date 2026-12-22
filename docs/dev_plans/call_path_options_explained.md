# The call-path options, explained

This file expands design decision 1 of `iter_llm_calls_on_shard.md`: how each request from iter to the qwen model, and each response, gets written into a block. It exists so the repository owner can answer the first item under "Decisions awaiting the owner" in that plan.

The options differ in one thing: which program makes the HTTP request to OpenRouter, and how the request and response get written into a block.

Everything below about the node was read from the `f1r3node-rust` source. None of it has been run yet.

## Background

Three facts about the node explain why the options look the way they do.

- **A deploy stays on the validator that receives it.** A deploy is a signed Rholang program. Validators do not forward deploys to each other, so the validator a deploy is submitted to is the one that executes it while building its next block.
- **A system process is a channel implemented inside the node binary.** Sending a message to `rho:ollama:chat` makes the node itself perform an HTTP request and send the reply back on a channel the sender names.
- **Outside calls are made once and then replayed.** The validator that builds the block stores the reply inside the block. The other validators re-execute the block to check it, and when they reach that call they read the stored reply and make no HTTP request.

The node ships no OpenRouter process. Its OpenAI process, `rho:ai:gpt4`, has the model fixed to `gpt-4o-mini`. Its Ollama process, `rho:ollama:chat`, lets the caller pick the model, but it accepts one prompt string and returns one string. It has no fields for tool definitions or for a message history, and iter needs both.

In this file, validator1 is the node iter is attached to and validator2 is the node that holds the route to OpenRouter.

## Option A: built-in Ollama process plus a proxy

1. iter builds its normal request (model, message history, tool definitions) and serializes it to one JSON string.
2. iter signs a deploy and submits it to validator2. The deploy sends that string to `rho:ollama:chat`.
3. Validator2, while building its block, posts to the address in its `OLLAMA_BASE_URL` setting. That address is a small proxy program written for this project, running beside validator2.
4. The proxy unpacks the string back into the real request, adds the API key, calls OpenRouter, and returns the whole response as one string.
5. The deploy writes the request and response pair to a channel named by session and step number.
6. iter waits for the block to finalize, reads the pair back through validator1, and parses the response.

The request is on chain in the deploy text, signed by iter's key. The response is on chain twice: in the block's stored reply and in the channel.

The cost is that structured data travels as text inside a string, and the proxy presents OpenRouter to the node as if it were Ollama.

## Option B: bridge program outside the node

1. iter submits a deploy to validator1 that only stores the request on a channel.
2. A separate bridge program beside validator2 watches the chain for new requests and calls OpenRouter itself.
3. The bridge signs a second deploy, storing the response, and submits it to validator2.

No node makes the model call, so block building never waits on the model. The cost is two deploys and two finalization waits per provider call. One iter step can make more than one provider call, because iter retries when the model returns no tool call. The response is vouched for by the bridge's signing key, not by a validator executing a call.

## Option C: new system process in a forked node

`f1r3node-rust` is forked and given a new process, for example `rho:openrouter:chat`. It takes the request as structured Rholang data and reads the base URL, key and timeout from node configuration. The steps are the same as in option A, with no proxy and no string packing.

Two costs:

- **Custom build.** The project builds and maintains its own node image.
- **The whole shard runs the fork.** Every validator and the observer must run it, because replaying a block that uses the new channel requires a node that knows the channel. The change also touches the code that decides which calls are stored and replayed. A mistake there makes validators disagree about blocks.

## A then C

Option A is built first, and option C is decided afterwards with measurements in hand. Three numbers come out of A that cannot be obtained by reading source:

- how long a 30 to 60 second model call delays validator2's block, and whether the shard keeps finalizing during it;
- the largest deploy the node accepts, given that iter resends its whole message history on every step;
- the phlo cost and the wait time per iter step.

Moving from A to C keeps the shard setup, iter's chain client (sign, submit, wait, read back), the channel layout and the audit script. It discards the proxy and the string packing, and it replaces the node image on every node.

Option C does not fix a block-delay problem, because in both A and C the model call happens during block building. If that delay stops the shard from finalizing, the measurements point to option B.

## Comparison

| | A | B | C |
|---|---|---|---|
| Who calls OpenRouter | validator2, through the proxy | the bridge program | validator2, directly |
| Node image | published, unmodified | published, unmodified | the fork, on every node |
| Deploys per iter step | 1 | 2 | 1 |
| Model call delays block building | yes | no | yes |
| Structured request on chain | no, JSON inside a string | yes | yes |
| Uses the node's store-and-replay | yes | no | yes |

In every option only one party sees the model's real answer, and the chain records what that party reported.

## Recommendation (superseded)

The owner chose option B on 2026-12-22; see the decision in `iter_llm_calls_on_shard.md`. The recommendation below is kept as a record of what was proposed before that decision.

A then C. Option A is the cheapest way to learn whether the design in which a node makes the model call works at all, and most of what it builds carries over to C.
