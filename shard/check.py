"""Checks that the running shard accepts, finalizes and serves deploys.

Sends a deploy holding a distinct integer through each validator's deploy queue
that this project uses, waits until the deploy is finalized, and reads the
integer back from the read-only observer at the block that holds the deploy.
Fails if a block was created by a validator other than the one behind the queue.

Usage: python shard/check.py
"""
import re
import sys
import time
from pathlib import Path

from f1r3fly.client import F1r3flyClient
from f1r3fly.crypto import PrivateKey
from f1r3fly.par import par_as_int
from f1r3fly.polling import wait_for_deploy_finalized, wait_for_deploy_included

UPSTREAM = Path(__file__).parent / "upstream" / "docker"
OBSERVER_GRPC_PORT = 40451
# (validator name in .env, host gRPC port of its deploy queue, integer to deploy)
ROUTES = [("VALIDATOR1", 40411, 41), ("VALIDATOR2", 40421, 42)]

env = dict(re.findall(r"^(\w+)=(\S+)$", (UPSTREAM / ".env").read_text(), re.MULTILINE))
# keys.txt rows are "public key,private key,address". Row 2's address is funded in genesis/wallets.txt.
signing_key = PrivateKey.from_hex((UPSTREAM / "resources" / "keys.txt").read_text().split()[1].split(",")[1])

failed = False
for validator, deploy_port, value in ROUTES:
    started = time.monotonic()
    with F1r3flyClient("127.0.0.1", deploy_port) as queue:
        deploy_id = queue.deploy_with_vabn_filled(
            key=signing_key, term="new deployId(`rho:system:deployId`) in { deployId!(%d) }" % value, shard_id="root")
        included = wait_for_deploy_included(queue, deploy_id, 120)
        status = wait_for_deploy_finalized(queue, deploy_id, 180)
    seconds = time.monotonic() - started
    block_hash = status.latestBlockHash.hex() if status.latestBlockHash else included.blockHash
    with F1r3flyClient("127.0.0.1", OBSERVER_GRPC_PORT) as observer:
        block = observer.show_block(block_hash).blockInfo
        finalized = observer.is_finalized(block_hash)
        data = observer.get_data_at_deploy_id(deploy_id, block_hash=block_hash)
    read_back = par_as_int(list(data.par)[0]) if data and data.par else None
    ok = finalized and read_back == value and block.sender == env[validator + "_PUBLIC_KEY"]
    failed = failed or not ok
    print(f"{'ok  ' if ok else 'FAIL'} {validator}: port {deploy_port}, block {block.blockNumber}, "
          f"created by {block.sender[:8]}, observer finalized={finalized}, "
          f"sent {value}, read {read_back}, {seconds:.0f}s to finalized")
sys.exit(1 if failed else 0)
