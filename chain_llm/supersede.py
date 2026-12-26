"""The owner's release of a request whose outcome is unknown.

After a model call whose outcome is unknown (the provider may have served it and
its answer cannot be read), iter makes no further call and the bridge sends no
later request of iter's to the provider. This command ends that hold for one
request: it stores a supersede record that names the request, signed with the
owner's key. Iter has no access to that key, so the record shows that the owner
decided.

The work is split into three steps so that the process that reads the owner's
key has no network, and the processes that have a network never read the key
(the owner's decision of 2026-12-26). shard/supersede.sh runs each step in its
own container:

    prepare   with network, without the key: checks that the ID names a finalized request record
              of iter's and writes what signing needs from the node to a parameters file
    sign      without network, with the key: signs the supersede deploy and saves it under
              --saved-dir. If a signed deploy for the request is already saved, it signs nothing
    send      with network, without the key: sends the saved deploy and waits until it is finalized

Run again for the same request, the three steps send the deploy signed the first time.

Usage:
    python -m chain_llm.supersede prepare --node-grpc-address 127.0.0.1:40421 --iter-public-key HEX \
        --parameters FILE REQUEST_DEPLOY_ID
    python -m chain_llm.supersede sign --signing-key-file FILE --parameters FILE --saved-dir DIR
    python -m chain_llm.supersede send --node-grpc-address 127.0.0.1:40421 --saved-dir DIR REQUEST_DEPLOY_ID
"""
import argparse
import json
import re
import sys
from pathlib import Path

from f1r3fly.client import DeployAdmissionRefused
from f1r3fly.crypto import PrivateKey

from chain_llm import records
from chain_llm.bridge import write_durably

FINALIZATION_TIMEOUT_SECONDS = 300
# The request's deploy ID becomes a file name under --saved-dir.
_DEPLOY_ID = re.compile(r"[0-9a-f]{2,200}\Z")


def prepare(client, iter_public_key, request_deploy_id):
    """Returns the parameters for signing the owner's supersede of the request. Exits with a message if
    the ID does not name a finalized request record signed by iter."""
    status = client.deploy_finalization_status(request_deploy_id) if _DEPLOY_ID.match(request_deploy_id) else None
    if status is None or status.state != records.DEPLOY_STATE_FINALIZED:
        sys.exit(f"No finalized deploy has the ID {request_deploy_id}. Give the full ID as the bridge's log prints it.")
    block_hash = status.latestBlockHash.hex()
    signers = [deploy.deployer for deploy in client.show_block(block_hash).deploys if deploy.sig == request_deploy_id]
    record = records.read_record(client, request_deploy_id, block_hash)
    if signers != [iter_public_key] or record is None or record.get("kind") != "request":
        sys.exit(f"Deploy {request_deploy_id[:16]} is not a request record signed by iter.")
    price, limit, block_number = records.signing_parameters(client, records.supersede_record(request_deploy_id, "owner"))
    return {"request": request_deploy_id, "price": price, "limit": limit, "block_number": block_number}


def sign(key, parameters, saved_dir):
    """Signs the supersede deploy and saves it, unless one is already saved for the request. Uses no node."""
    saved = saved_dir / parameters["request"]
    if not saved.exists():
        deploy = records.sign_record_offline(key, records.supersede_record(parameters["request"], "owner"),
                                             parameters["price"], parameters["limit"], parameters["block_number"])
        write_durably(saved, deploy.SerializeToString())


def send(client, saved_dir, request_deploy_id):
    """Sends the saved supersede deploy, waits until it is finalized and returns its deploy ID."""
    deploy = records.deploy_from_bytes((saved_dir / request_deploy_id).read_bytes())
    deploy_id = deploy.sig.hex()
    try:
        client.send_deploy(deploy)
    except DeployAdmissionRefused:
        # The node refuses a deploy that is already in a block, which is the case when the command is run
        # again after the record was stored. The wait below then returns at once. For any other refusal the
        # deploy is in no block, and the wait reports that.
        pass
    records.wait_finalized(client, deploy_id, FINALIZATION_TIMEOUT_SECONDS)
    return deploy_id


def supersede(client, key, iter_public_key, saved_dir, request_deploy_id):
    """The three steps in one process, for tests. Returns the supersede record's deploy ID."""
    parameters = prepare(client, iter_public_key, request_deploy_id)
    saved_dir.mkdir(parents=True, exist_ok=True)
    sign(key, parameters, saved_dir)
    return send(client, saved_dir, request_deploy_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    steps = parser.add_subparsers(dest="step", required=True)
    preparing = steps.add_parser("prepare")
    preparing.add_argument("--node-grpc-address", required=True, help="host:port of the gRPC API of a deploy queue")
    preparing.add_argument("--iter-public-key", required=True)
    preparing.add_argument("--parameters", required=True, type=Path, help="file to write")
    preparing.add_argument("request", help="full deploy ID of the request record to supersede")
    signing = steps.add_parser("sign")
    signing.add_argument("--signing-key-file", required=True, type=Path, help="file holding the owner's private key in hex")
    signing.add_argument("--parameters", required=True, type=Path, help="file written by prepare")
    signing.add_argument("--saved-dir", required=True, type=Path, help="directory that keeps the signed supersede deploys")
    sending = steps.add_parser("send")
    sending.add_argument("--node-grpc-address", required=True)
    sending.add_argument("--saved-dir", required=True, type=Path)
    sending.add_argument("request")
    arguments = parser.parse_args()
    if arguments.step == "prepare":
        parameters = prepare(records.connect(arguments.node_grpc_address), arguments.iter_public_key, arguments.request)
        arguments.parameters.write_text(json.dumps(parameters))
    elif arguments.step == "sign":
        sign(PrivateKey.from_hex(arguments.signing_key_file.read_text().strip()),
             json.loads(arguments.parameters.read_text()), arguments.saved_dir)
    else:
        deploy_id = send(records.connect(arguments.node_grpc_address), arguments.saved_dir, arguments.request)
        print(f"Request {arguments.request[:16]} is superseded by the owner's record {deploy_id[:16]}, finalized on chain.")


if __name__ == "__main__":
    main()
