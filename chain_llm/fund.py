"""Gives signing accounts the funds they need to pay for their deploys.

iter and the bridge sign with keys that have no account at genesis. Every
deploy is paid for by its signer, so each account receives a transfer from an
account funded at genesis before it is first used. An account that already
holds at least MINIMUM_BALANCE is left alone, so this can be run at every start.

Usage:
    python -m chain_llm.fund --from-key-file FILE --to-public-key HEX [--to-public-key HEX ...] \
        [--node-grpc-address 127.0.0.1:40411] [--observer-grpc-address 127.0.0.1:40451]
"""
import argparse
import sys
import time
from pathlib import Path

from f1r3fly.crypto import PrivateKey, PublicKey
from f1r3fly.vault import VaultAPI

from chain_llm import records

# Storing a record costs about 3 units per character (see records.py), so the
# largest record the node accepts costs about 20,000,000 units.
AMOUNT = 10**15
MINIMUM_BALANCE = 10**13
FINALIZATION_TIMEOUT_SECONDS = 300


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--from-key-file", type=Path, required=True, help="private key, in hex, of the paying account")
    parser.add_argument("--to-public-key", action="append", required=True, help="public key, in hex, of an account to fund")
    parser.add_argument("--node-grpc-address", default="127.0.0.1:40411")
    parser.add_argument("--observer-grpc-address", default="127.0.0.1:40451")
    arguments = parser.parse_args()

    payer = PrivateKey.from_hex(arguments.from_key_file.read_text().strip())
    node = records.connect(arguments.node_grpc_address)
    observer = records.connect(arguments.observer_grpc_address)
    for public_key in arguments.to_public_key:
        address = PublicKey.from_hex(public_key).get_vault_address()
        balance = VaultAPI(observer).get_balance(address)
        if balance >= MINIMUM_BALANCE:
            print(f"account {address} holds {balance}")
            continue
        deploy_id = VaultAPI(node).transfer_ensure(payer.get_public_key().get_vault_address(), address, AMOUNT, payer)
        block_hash = records.wait_finalized(node, deploy_id, FINALIZATION_TIMEOUT_SECONDS)
        result = VaultAPI(node).read_transfer_result(deploy_id, block_hash)
        if not result.success:
            sys.exit(f"transfer to {address} failed: {result.reason}")
        # The observer finalizes the block a moment after the validator does.
        deadline = time.monotonic() + 60
        while VaultAPI(observer).get_balance(address) < MINIMUM_BALANCE:
            if time.monotonic() > deadline:
                sys.exit(f"transfer to {address} is finalized but the observer does not show the balance")
            time.sleep(2)
        print(f"account {address} received {AMOUNT}")


if __name__ == "__main__":
    main()
