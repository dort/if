# Claude's status log

Newest entry first. Codex and the repository owner read this file for handoffs.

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
