"""List the request and response records stored on the shard, read from the observer.

Each line is one attempt, which is one call to the model provider: the request
record signed by iter and the response record signed by the bridge that names
that request's deploy ID. Only finalized records are shown. Lines that start
with INCONSISTENT report records that do not pair up one to one (two responses
to one request, a response to an unknown request, a repeated attempt number);
the exit status is then 1.

Usage:
    python -m chain_llm.show_records --iter-public-key HEX --bridge-public-key HEX --owner-public-key HEX \
        [--observer-grpc-address 127.0.0.1:40451] [--start-height N] [--session ID] [--bodies]
"""
import argparse
import base64
import sys

from chain_llm import records


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--iter-public-key", required=True)
    parser.add_argument("--bridge-public-key", required=True)
    parser.add_argument("--owner-public-key", required=True)
    parser.add_argument("--observer-grpc-address", default="127.0.0.1:40451")
    parser.add_argument("--start-height", type=int, default=1, help="lowest block height to read")
    parser.add_argument("--session", help="show only this session")
    parser.add_argument("--bodies", action="store_true", help="also print each request and response body in full")
    arguments = parser.parse_args()

    observer = records.connect(arguments.observer_grpc_address)
    reader = records.FinalizedRecords(observer, [arguments.iter_public_key, arguments.bridge_public_key,
                                                 arguments.owner_public_key], arguments.start_height)
    found = reader.poll()
    found_through = reader.newest_height
    responses = {}  # request deploy ID -> [(response deploy ID, record)]; more than one is a conflict
    for deploy_id, signer, record in found:
        if signer == arguments.bridge_public_key and record.get("kind") == "response":
            responses.setdefault(record.get("request"), []).append((deploy_id, record))
    signers = {arguments.iter_public_key: "iter", arguments.owner_public_key: "the owner"}
    superseded = {}  # request deploy ID -> ["iter (reason ...)" or "the owner (reason owner)"]
    for _, signer, record in found:
        if signer in signers and record.get("kind") == "supersede":
            superseded.setdefault(record.get("request"), []).append(f"{signers[signer]} (reason {record.get('reason')})")
        elif signer == arguments.bridge_public_key and record.get("kind") == "release":
            # the bridge's decision on a supersede signed by iter
            superseded.setdefault(record.get("request"), []).append(
                f"iter's supersede {record.get('decision')} by the bridge ({record.get('rule')})")
    requests = [(deploy_id, record) for deploy_id, signer, record in found
                if signer == arguments.iter_public_key and record.get("kind") == "request"
                and arguments.session in (None, record.get("session"))]
    unanswered, problems, attempts = 0, [], {}
    for deploy_id, request in sorted(requests, key=lambda item: (str(item[1].get("session")), item[1].get("attempt", 0))):
        request_body = base64.b64decode(request.get("body", ""))
        line = (f"session {request.get('session')} attempt {request.get('attempt')}: "
                f"request {deploy_id[:16]} ({len(request_body)} bytes)")
        attempt = (request.get("session"), request.get("attempt"))
        if attempt in attempts:
            problems.append(f"requests {attempts[attempt][:16]} and {deploy_id[:16]} carry the same session and attempt")
        attempts[attempt] = deploy_id
        answers = responses.pop(deploy_id, [])
        if deploy_id in superseded:
            line += ", superseded by " + "; ".join(sorted(superseded[deploy_id]))
        if not answers:
            unanswered += 1
            print(line + ", no response record")
        if len(answers) > 1:
            problems.append(f"request {deploy_id[:16]} has {len(answers)} response records")
        for response_deploy_id, response in answers:
            response_body = base64.b64decode(response.get("body", ""))
            print(line + f", response {response_deploy_id[:16]} outcome {response.get('outcome')} "
                         f"HTTP {response.get('status')} ({len(response_body)} bytes)")
            if (response.get("session"), response.get("attempt")) != attempt:
                problems.append(f"response {response_deploy_id[:16]} names a different session or attempt than its request")
        if arguments.bodies:
            print("  request body:  " + request_body.decode("utf-8", "replace"))
            for _, response in answers:
                print("  response body: " + base64.b64decode(response.get("body", "")).decode("utf-8", "replace"))
    if arguments.session is None:
        # With --session, responses to other sessions' requests are expected to be left over.
        for request_deploy_id, answers in responses.items():
            for response_deploy_id, _ in answers:
                problems.append(f"response {response_deploy_id[:16]} answers request {str(request_deploy_id)[:16]}, "
                                f"which is not among the finalized requests read")
    print(f"{len(requests)} request records, {unanswered} without a response record, "
          f"read from block {arguments.start_height} through block {found_through}")
    if reader.unserved_blocks:
        print(f"INCOMPLETE: the node does not serve {reader.unserved_blocks} block(s) between block "
              f"{arguments.start_height} and block {found_through}. Blocks it has deleted cannot be listed, so "
              f"their records, and those of blocks reachable only through them, are missing from this listing.")
    elif reader.next_height <= found_through:
        print(f"INCOMPLETE: a deploy in a block at height {reader.next_height} has no final status yet. "
              f"Run the listing again in a minute.")
    for problem in problems:
        print("INCONSISTENT: " + problem)
    return 1 if problems else 0

if __name__ == "__main__":
    sys.exit(main())
