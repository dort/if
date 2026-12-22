"""List the request and response records stored on the shard, read from the observer.

Each line is one attempt, which is one call to the model provider: the request
record signed by iter and the response record signed by the bridge that names
that request's deploy ID. Only finalized records are shown.

Usage:
    python -m chain_llm.show_records --iter-public-key HEX --bridge-public-key HEX \
        [--observer-grpc-address 127.0.0.1:40451] [--start-height N] [--session ID] [--bodies]
"""
import argparse
import base64

from chain_llm import records


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--iter-public-key", required=True)
    parser.add_argument("--bridge-public-key", required=True)
    parser.add_argument("--observer-grpc-address", default="127.0.0.1:40451")
    parser.add_argument("--start-height", type=int, default=1, help="lowest block height to read")
    parser.add_argument("--session", help="show only this session")
    parser.add_argument("--bodies", action="store_true", help="also print each request and response body in full")
    arguments = parser.parse_args()

    observer = records.connect(arguments.observer_grpc_address)
    found = records.FinalizedRecords(observer, [arguments.iter_public_key, arguments.bridge_public_key],
                                     arguments.start_height).poll()
    responses = {record.get("request"): (deploy_id, record) for deploy_id, signer, record in found
                 if signer == arguments.bridge_public_key and record.get("kind") == "response"}
    requests = [(deploy_id, record) for deploy_id, signer, record in found
                if signer == arguments.iter_public_key and record.get("kind") == "request"
                and arguments.session in (None, record.get("session"))]
    unanswered = 0
    for deploy_id, request in sorted(requests, key=lambda item: (str(item[1].get("session")), item[1].get("attempt", 0))):
        request_body = base64.b64decode(request.get("body", ""))
        line = (f"session {request.get('session')} attempt {request.get('attempt')}: "
                f"request {deploy_id[:16]} ({len(request_body)} bytes)")
        response_deploy_id, response = responses.get(deploy_id, (None, None))
        if response is None:
            unanswered += 1
            print(line + ", no response record")
        else:
            response_body = base64.b64decode(response.get("body", ""))
            print(line + f", response {response_deploy_id[:16]} outcome {response.get('outcome')} "
                         f"HTTP {response.get('status')} ({len(response_body)} bytes)")
        if arguments.bodies:
            print("  request body:  " + request_body.decode("utf-8", "replace"))
            if response is not None:
                print("  response body: " + response_body.decode("utf-8", "replace"))
    print(f"{len(requests)} request records, {unanswered} without a response record, "
          f"read from block {arguments.start_height} upward")


if __name__ == "__main__":
    main()
