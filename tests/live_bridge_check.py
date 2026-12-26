"""End-to-end check of the bridge against the running shard and the fake provider.

Starts the fake provider and the bridge with empty state, then acts as iter:
  1. one request: the response read from the observer equals the fake provider's
     answer, and the request the provider logged equals the request body sent;
  2. the same (session, attempt) and body again: a second response record with
     the same body, and no second provider call;
  3. the same (session, attempt) with a different body: outcome "rejected", and
     no further provider call;
  4. the bridge is restarted with its state kept: it answers a new attempt and
     does not answer the three earlier requests again.

Needs the shard from shard/up.sh. Usage: python tests/live_bridge_check.py
"""
import base64
import json
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from f1r3fly.crypto import PrivateKey  # noqa: E402

from chain_llm import fake_provider, records  # noqa: E402

UPSTREAM = ROOT / "shard" / "upstream" / "docker"
ITER_NODE, BRIDGE_NODE, OBSERVER, PROVIDER_PORT = "127.0.0.1:40411", "127.0.0.1:40421", "127.0.0.1:40451", 8089
TIMEOUT_SECONDS = 300

env = dict(re.findall(r"^(\w+)=(\S+)$", (UPSTREAM / ".env").read_text(), re.MULTILINE))
# iter signs with row 2 of keys.txt ("public key,private key,address"), whose address is funded at genesis.
iter_key = PrivateKey.from_hex((UPSTREAM / "resources" / "keys.txt").read_text().split()[1].split(",")[1])
# The bridge signs with the validator4 development key: funded at genesis, and no validator4 runs in this shard.
bridge_key_hex = env["VALIDATOR4_PRIVATE_KEY"]
bridge_public_key = PrivateKey.from_hex(bridge_key_hex).get_public_key().to_hex()

work = Path(tempfile.mkdtemp(prefix="bridge-check-"))
(work / "bridge.key").write_text(bridge_key_hex)
provider_log = work / "provider.jsonl"


def start_bridge():
    return subprocess.Popen(
        [sys.executable, "-m", "chain_llm.bridge", "--state-dir", str(work / "state"),
         "--node-grpc-address", BRIDGE_NODE, "--signing-key-file", str(work / "bridge.key"),
         "--iter-public-key", iter_key.get_public_key().to_hex(),
         # No owner takes part in this check. The bridge needs the public key of one, so a new key is made.
         "--owner-public-key", PrivateKey.generate().get_public_key().to_hex(),
         # Requests left unanswered on chain by earlier runs are not served.
         "--start-height", str(start_height),
         "--provider-url", f"http://127.0.0.1:{PROVIDER_PORT}/chat/completions", "--send-attempt-headers"],
        cwd=ROOT)


def provider_calls():
    return [json.loads(line) for line in provider_log.read_text().splitlines()] if provider_log.exists() else []


def response_records_on_observer(observer, start_height):
    found = records.FinalizedRecords(observer, [bridge_public_key], start_height).poll()
    return [record for _, _, record in found if record.get("kind") == "response"]


failures = []


def check(description, condition):
    print(("ok   " if condition else "FAIL ") + description, flush=True)
    if not condition:
        failures.append(description)


start_height = records.connect(OBSERVER).show_blocks(1)[0].blockNumber
provider = subprocess.Popen([sys.executable, "-m", "chain_llm.fake_provider", "--port", str(PROVIDER_PORT),
                             "--log", str(provider_log)], cwd=ROOT)
bridge = start_bridge()
try:
    session = str(uuid.uuid4())
    # Quotes, backslashes, a newline and non-ASCII text: the characters a Rholang string would need escaped.
    body = json.dumps({"model": "fake", "messages": [{"role": "user", "content": 'say "hi" \\ \n ünïcödé 模型'}]},
                      ensure_ascii=False).encode()
    iter_node, observer = records.connect(ITER_NODE), records.connect(OBSERVER)

    def call(attempt, request_body):
        started = time.monotonic()
        deploy_id, response = records.call_provider_through_chain(
            iter_node, iter_key, bridge_public_key, session, attempt, request_body, TIMEOUT_SECONDS)
        print(f"     attempt {attempt}: outcome {response['outcome']}, {time.monotonic() - started:.0f}s", flush=True)
        return deploy_id, response

    first_id, first = call(1, body)
    check("1. outcome is answered with HTTP status 200", first["outcome"] == "answered" and first["status"] == 200)
    check("1. response body equals the fake provider's answer",
          base64.b64decode(first["body"]) == fake_provider.COMPLETION)
    logged = provider_calls()
    check("1. provider logged exactly one call", len(logged) == 1)
    check("1. provider received the exact request body", base64.b64decode(logged[0]["body"]) == body)
    check("1. provider was told the request deploy ID", logged[0]["request_deploy_id"] == first_id)
    block_hash = records.wait_finalized(observer, first_id, TIMEOUT_SECONDS)
    check("1. observer returns the exact request body",
          base64.b64decode(records.read_record(observer, first_id, block_hash)["body"]) == body)

    second_id, second = call(1, body)
    check("2. repeated request gets the same response body",
          second["outcome"] == "answered" and second["body"] == first["body"] and second["request"] == second_id)
    check("2. no second provider call", len(provider_calls()) == 1)

    _, third = call(1, body + b" ")
    check("3. different body under the same attempt is rejected", third["outcome"] == "rejected")
    check("3. no further provider call", len(provider_calls()) == 1)

    bridge.terminate()
    bridge.wait()
    bridge = start_bridge()
    _, fourth = call(2, body)
    check("4. restarted bridge answers a new attempt", fourth["outcome"] == "answered")
    check("4. two provider calls in total", len(provider_calls()) == 2)
    time.sleep(10)  # time for a wrongly repeated response deploy to be included
    on_observer = response_records_on_observer(observer, start_height)
    mine = [record for record in on_observer if record["session"] == session]
    check("4. observer holds exactly four response records for this session", len(mine) == 4)
finally:
    bridge.terminate()
    provider.terminate()

print("FAILED: " + "; ".join(failures) if failures else "all checks passed")
sys.exit(1 if failures else 0)
