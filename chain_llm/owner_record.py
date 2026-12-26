"""Records that only the owner may store, signed with the owner's key.

Iter has no access to that key, so such a record shows that the owner decided.
There are two:

    supersede REQUEST
        Ends the hold on a model request whose outcome is unknown or rejected.
        After such an outcome iter makes no further model call and the bridge
        sends no later request of iter's to the provider, because asking again
        may pay a second time.
    tool-call REQUEST CALL START ran|did-not-run
        Settles a tool call that was running when iter stopped. Iter cannot know
        whether the call took effect, and holds instead of running it a second
        time. CALL is the position of the call in the answer to REQUEST, and
        START identifies that one start of it; shard/show-hold.sh prints all three.
        "ran": iter records the call as done, with no result, and goes on.
        "did-not-run": iter runs the call.

The work is split into three steps so that the process that reads the owner's
key has no network, and the processes that have a network never read the key
(the owner's decision of 2026-12-26). shard/owner-record.sh runs each step in
its own container:

    prepare   with network, without the key: checks that REQUEST names a finalized request record
              of iter's and writes what signing needs from the node (phlo price, phlo limit,
              newest block number) to a parameters file
    sign      without network, with the key: builds the record from its own arguments, signs the
              deploy and saves it under --saved-dir. If a signed deploy for the same record is
              already saved, it signs nothing
    send      with network, without the key: sends the saved deploy and waits until it is finalized

Run again with the same arguments, the three steps send the deploy signed the first time.

Usage:
    python -m chain_llm.owner_record prepare --node-grpc-address 127.0.0.1:40421 --iter-public-key HEX \
        --parameters FILE RECORD...
    python -m chain_llm.owner_record sign --signing-key-file FILE --parameters FILE --saved-dir DIR RECORD...
    python -m chain_llm.owner_record send --node-grpc-address 127.0.0.1:40421 --saved-dir DIR RECORD...
where RECORD... is one of the two forms above.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from f1r3fly.client import DeployAdmissionRefused
from f1r3fly.crypto import PrivateKey

from chain_llm import records
from chain_llm.bridge import write_durably

FINALIZATION_TIMEOUT_SECONDS = 300
# These values become part of a file name under --saved-dir.
_DEPLOY_ID = re.compile(r"[0-9a-f]{2,200}\Z")
_START = re.compile(r"[0-9a-f]{1,64}\Z")


def owner_record(words):
    """Returns (record, name of its saved deploy) for the words given on the command line."""
    usage = "Give: supersede REQUEST   or   tool-call REQUEST CALL START ran|did-not-run"
    if len(words) == 2 and words[0] == "supersede" and _DEPLOY_ID.match(words[1]):
        return records.supersede_record(words[1], "owner"), words[1]
    if (len(words) == 5 and words[0] == "tool-call" and _DEPLOY_ID.match(words[1]) and words[2].isdigit()
            and _START.match(words[3]) and words[4] in records.TOOL_CALL_STATEMENTS):
        request, call, start, statement = words[1], int(words[2]), words[3], words[4]
        return records.tool_call_record(request, call, start, statement), f"{request}.{call}.{start}"
    sys.exit(usage)


def prepare(client, iter_public_key, record):
    """Returns the parameters for signing the record. Exits with a message if the record's request is not
    a finalized request record signed by iter."""
    request_deploy_id = record["request"]
    status = client.deploy_finalization_status(request_deploy_id)
    if status.state != records.DEPLOY_STATE_FINALIZED:
        sys.exit(f"No finalized deploy has the ID {request_deploy_id}. Give the full ID as shard/show-hold.sh prints it.")
    block_hash = status.latestBlockHash.hex()
    signers = [deploy.deployer for deploy in client.show_block(block_hash).deploys if deploy.sig == request_deploy_id]
    named = records.read_record(client, request_deploy_id, block_hash)
    if signers != [iter_public_key] or named is None or named.get("kind") != "request":
        sys.exit(f"Deploy {request_deploy_id[:16]} is not a request record signed by iter.")
    price, limit, block_number = records.signing_parameters(client, record)
    return {"price": price, "limit": limit, "block_number": block_number}


def sign(key, record, name, parameters, saved_dir):
    """Signs the deploy that stores the record and saves it, unless one is already saved. Uses no node.
    Exits with a message if a different record is already saved under the name: for one start of a tool
    call the owner makes one statement, and the opposite one is not signed beside it."""
    saved = saved_dir / name
    if not saved.exists():
        deploy = records.sign_record_offline(key, record, parameters["price"], parameters["limit"],
                                             parameters["block_number"])
        temporary = saved.with_name(saved.name + ".tmp")
        write_durably(temporary, deploy.SerializeToString())
        try:
            os.link(temporary, saved)  # fails if a second run of this command saved one in the meantime
        except FileExistsError:
            pass
        temporary.unlink()
    if records.deploy_from_bytes(saved.read_bytes()).term != records.record_term(record):
        sys.exit(f"A different record is already signed and saved as {name}. It stays as it is; "
                 "nothing new was signed.")


def send(client, saved_dir, name):
    """Sends the saved deploy, waits until it is finalized and returns its deploy ID."""
    deploy = records.deploy_from_bytes((saved_dir / name).read_bytes())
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


def store(client, key, iter_public_key, saved_dir, *words):
    """The three steps in one process, for tests. Returns the record's deploy ID."""
    record, name = owner_record(list(words))
    parameters = prepare(client, iter_public_key, record)
    saved_dir.mkdir(parents=True, exist_ok=True)
    sign(key, record, name, parameters, saved_dir)
    return send(client, saved_dir, name)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    steps = parser.add_subparsers(dest="step", required=True)
    preparing = steps.add_parser("prepare")
    preparing.add_argument("--node-grpc-address", required=True, help="host:port of the gRPC API of a deploy queue")
    preparing.add_argument("--iter-public-key", required=True)
    preparing.add_argument("--parameters", required=True, type=Path, help="file to write")
    signing = steps.add_parser("sign")
    signing.add_argument("--signing-key-file", required=True, type=Path, help="file holding the owner's private key in hex")
    signing.add_argument("--parameters", required=True, type=Path, help="file written by prepare")
    signing.add_argument("--saved-dir", required=True, type=Path, help="directory that keeps the signed deploys")
    sending = steps.add_parser("send")
    sending.add_argument("--node-grpc-address", required=True)
    sending.add_argument("--saved-dir", required=True, type=Path)
    for step in (preparing, signing, sending):
        step.add_argument("record", nargs="+", help="supersede REQUEST, or tool-call REQUEST CALL START ran|did-not-run")
    arguments = parser.parse_args()
    record, name = owner_record(arguments.record)
    if arguments.step == "prepare":
        parameters = prepare(records.connect(arguments.node_grpc_address), arguments.iter_public_key, record)
        arguments.parameters.write_text(json.dumps(parameters))
    elif arguments.step == "sign":
        sign(PrivateKey.from_hex(arguments.signing_key_file.read_text().strip()), record, name,
             json.loads(arguments.parameters.read_text()), arguments.saved_dir)
    else:
        deploy_id = send(records.connect(arguments.node_grpc_address), arguments.saved_dir, name)
        print(f"The owner's record {deploy_id[:16]} is finalized on chain: " + " ".join(arguments.record[:1])
              + f" for request {record['request'][:16]}.")


if __name__ == "__main__":
    main()
