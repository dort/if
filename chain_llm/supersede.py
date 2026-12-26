"""The owner's release of a request whose outcome is unknown.

After a model call whose outcome is unknown (the provider may have served it and
its answer cannot be read), iter makes no further call and the bridge sends no
later request of iter's to the provider. This command ends that hold for one
request: it stores a supersede record that names the request, signed with the
owner's key. Iter has no access to that key, so the record shows that the owner
decided.

The signed deploy is saved under --saved-dir before it is sent. Running the
command again for the same request sends the saved deploy and signs nothing new.

Usage:
    python -m chain_llm.supersede --node-grpc-address 127.0.0.1:40421 --signing-key-file FILE \
        --iter-public-key HEX --saved-dir DIR REQUEST_DEPLOY_ID
"""
import argparse
import sys
from pathlib import Path

from f1r3fly.client import DeployAdmissionRefused
from f1r3fly.crypto import PrivateKey

from chain_llm import records
from chain_llm.bridge import write_durably

FINALIZATION_TIMEOUT_SECONDS = 300


def supersede(client, key, iter_public_key, saved_dir, request_deploy_id):
    """Stores the owner's supersede record for the request and returns that record's deploy ID.
    Exits with a message if the ID does not name a finalized request record signed by iter."""
    status = client.deploy_finalization_status(request_deploy_id)
    if status.state != records.DEPLOY_STATE_FINALIZED:
        sys.exit(f"No finalized deploy has the ID {request_deploy_id}. Give the full ID as the bridge's log prints it.")
    block_hash = status.latestBlockHash.hex()
    signers = [deploy.deployer for deploy in client.show_block(block_hash).deploys if deploy.sig == request_deploy_id]
    record = records.read_record(client, request_deploy_id, block_hash)
    if signers != [iter_public_key] or record is None or record.get("kind") != "request":
        sys.exit(f"Deploy {request_deploy_id[:16]} is not a request record signed by iter.")

    saved_dir.mkdir(parents=True, exist_ok=True)
    saved = saved_dir / request_deploy_id
    if saved.exists():
        deploy = records.deploy_from_bytes(saved.read_bytes())
    else:
        deploy = records.sign_record(client, key, records.supersede_record(request_deploy_id, "owner"))
        write_durably(saved, deploy.SerializeToString())
    deploy_id = deploy.sig.hex()
    try:
        client.send_deploy(deploy)
    except DeployAdmissionRefused:
        # The node refuses a deploy that is already in a block, which is the case when this command is run
        # again after the record was stored. The wait below then returns at once. For any other refusal the
        # deploy is in no block, and the wait reports that.
        pass
    records.wait_finalized(client, deploy_id, FINALIZATION_TIMEOUT_SECONDS)
    return deploy_id


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--node-grpc-address", required=True, help="host:port of the gRPC API of a deploy queue")
    parser.add_argument("--signing-key-file", required=True, help="file holding the owner's private key in hex")
    parser.add_argument("--iter-public-key", required=True)
    parser.add_argument("--saved-dir", required=True, help="directory that keeps the signed supersede deploys")
    parser.add_argument("request", help="full deploy ID of the request record to supersede")
    arguments = parser.parse_args()
    key = PrivateKey.from_hex(Path(arguments.signing_key_file).read_text().strip())
    deploy_id = supersede(records.connect(arguments.node_grpc_address), key, arguments.iter_public_key,
                          Path(arguments.saved_dir), arguments.request)
    print(f"Request {arguments.request[:16]} is superseded by the owner's record {deploy_id[:16]}, finalized on chain.")


if __name__ == "__main__":
    main()
