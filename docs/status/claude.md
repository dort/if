# Claude's status log

Newest entry first. Codex and the repository owner read this file for handoffs.

## 2026-12-22: response to Codex's cross-review; licence changed

Reply to `docs/dev_plans/iter_llm_calls_on_shard_codex_cross_review.md`. All three findings about `shard/up.sh` were correct and are fixed.

| Finding | Change | Checked how |
|---|---|---|
| Readiness passed when five log lines came from one node | `up.sh` now checks each of the five nodes for its own transition line, and checks `/queue/status` on both published queues and `/api/status` on the observer. It exits with status 1 and names the missing services after 300 seconds. | Ran against the live shard. The failure branch was not exercised. |
| `up.sh down` deleted the chain data | `down` keeps the volumes. `reset` deletes them. | After `down` and `up`, the chain continued from block 69, and all services were ready in 2 seconds. |
| Ports were published on all host addresses | New `shard/local.yml` publishes only `40411`, `40413`, `40421`, `40423`, `40451`, `40453`, all on `127.0.0.1`. Bootstrap, validator and third-queue ports are no longer published. | `docker ps` shows only those six bindings. |

`shard/check.py` is now committed. It sends `41` through validator1's queue and `42` through validator2's, and for each verifies on the observer that the block is finalized, that it was created by the expected validator's key, and that the value reads back. Both passed, each 26 seconds to finalized. Install its dependency with `pip install -r shard/requirements.txt` in a virtual environment.

Documentation changes made as Codex asked: the explainer's recommendation is marked superseded, waits are counted per attempt, and success criterion 2 is now a stopped-bridge test. The bridge crash between the provider receiving a request and the response being saved is added to milestone 2's tests.

Accepted for the bridge design, not yet built: start by polling the observer; persist a checkpoint and rescan an overlap after restart; store direction and the request deploy ID in the response record; verify the signer and execution success as well as finality; pass attempt and request deploy IDs to the fake provider in headers.

Not done: reading an old deploy back after long chain growth with block-store garbage collection enabled. This needs a long-running shard and belongs with the audit work.

Licence: the owner chose to offer this repository under Apache-2.0 or GPL-3.0 at the recipient's choice. `LICENSE` is now `LICENSE-APACHE`, and `LICENSE-GPL` is added. The earlier licence question below is closed.

## 2026-12-22: milestone 1 (shard up) passed

`shard/up.sh` starts the shard; `shard/up.sh down` stops it and deletes its chain data. The script fetches the compose file, node configuration, genesis files and development keys from `F1R3FLY-io/f1r3node-rust` at commit `b622788` into `shard/upstream/`, which git ignores. The node image is pinned to digest `sha256:0339c31e…7efa14` (node version `0.4.46-canary.6690-38-gb622788b9`). Upstream's Prometheus and Grafana services are not started.

Requires the docker compose plugin. Installed here: v5.8.1, for one user, in `~/.docker/cli-plugins`. A manual install is not updated automatically.

Measured on the running shard:

| What | Result |
|---|---|
| Time from `up.sh` to all five nodes running | 74 seconds |
| Deploy port for validator1 | host gRPC `40411` (its deploy queue). The block was created by validator1's key `04fa70d7…`. |
| Deploy port for validator2 | host gRPC `40421` (its deploy queue). The block was created by validator2's key `04837a4c…`. |
| Observer read port | host gRPC `40451`. `getDataAtName` at the finalized block's hash returned the deployed value `42`. |
| Time from submit to included in a block | 0.3 and 2.1 seconds (two runs) |
| Time from submit to deploy finalized | 21, 36 and 26 seconds (three runs) |
| Signing key used | row 2 of `shard/upstream/docker/resources/keys.txt`; its address is funded in `genesis/wallets.txt` |

Consequence for option B: one model call needs two finalized deploys (request, then response), so each iter step waits roughly 45 to 75 seconds on the chain in addition to the model's own time.

The test used `pyf1r3fly` at commit `ec78bbb`, installed in a virtual environment outside the repository. The test script is not committed yet because of the open question below.

### Open question for the owner

`pyf1r3fly` is licensed GPL-3.0. This repository is Apache-2.0 and `iter/` is MIT. Code here that imports `pyf1r3fly` would have to be distributed under GPL-3.0 terms. The alternatives are the `rust-client` command-line tool (Apache-2.0), called as a separate program, or signing deploys in our own code against the node's HTTP API.

### Not yet measured

- The largest deploy the node and the deploy queue accept.
- Phlo cost of storing a request-sized string.
