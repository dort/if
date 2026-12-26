"""End-to-end check that iter works with the shard as its only route to the model.

Starts the fake provider with three scripted answers (a `shell` tool call, a
`send` tool call, then `nop`), the bridge, and iter in a temporary copy of
iter/. Gives iter one task on its standard input and checks:
  1. iter ran the scripted shell command and the `send`, and each of the three
     provider calls matches a request record and a response record read from
     the observer, byte for byte;
  2. iter's second request contains the shell command's output, so iter acted
     on the answer it read from the chain;
  3. with the bridge stopped, iter reports a failure, the provider receives no
     request, and iter stores no second request record for the waiting attempt;
  4. the audit detects the missing answer, then verifies all four attempts
     after the bridge restarts and its last answer finalizes.

Needs the shard from shard/up.sh. Usage: python tests/live_iter_check.py
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from f1r3fly.crypto import PrivateKey  # noqa: E402

from chain_llm import audit, records  # noqa: E402

UPSTREAM = ROOT / "shard" / "upstream" / "docker"
ITER_NODE, BRIDGE_NODE, OBSERVER, PROVIDER_PORT = "127.0.0.1:40411", "127.0.0.1:40421", "127.0.0.1:40451", 8089
ITER_WAIT_SECONDS = 90  # iter's LLM_TIMEOUT: how long it waits for each finalization before reporting a failure
MARKER = "chain-check-7391"


def tool_call_completion(name, arguments):
    return {"id": "fake", "object": "chat.completion", "created": 0, "model": "fake",
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "call_" + name, "type": "function",
                                "function": {"name": name, "arguments": json.dumps(arguments)}}]}}]}


SCRIPT = [tool_call_completion("shell", {"cmd": "echo " + MARKER}),
          tool_call_completion("send", {"channel": "terminal", "content": "the command printed " + MARKER}),
          tool_call_completion("nop", {})]

env = dict(re.findall(r"^(\w+)=(\S+)$", (UPSTREAM / ".env").read_text(), re.MULTILINE))
iter_key_hex = (UPSTREAM / "resources" / "keys.txt").read_text().split()[1].split(",")[1]
iter_public_key = PrivateKey.from_hex(iter_key_hex).get_public_key().to_hex()
bridge_key_hex = env["VALIDATOR4_PRIVATE_KEY"]
bridge_public_key = PrivateKey.from_hex(bridge_key_hex).get_public_key().to_hex()

work = Path(tempfile.mkdtemp(prefix="iter-check-"))
(work / "bridge.key").write_text(bridge_key_hex)
(work / "iter.key").write_text(iter_key_hex)
(work / "responses.json").write_text(json.dumps(SCRIPT))
shutil.copytree(ROOT / "iter", work / "iter")
provider_log, iter_log = work / "provider.jsonl", work / "iter.log"

failures = []


def check(description, condition):
    print(("ok   " if condition else "FAIL ") + description, flush=True)
    if not condition:
        failures.append(description)


def provider_calls():
    return [json.loads(line) for line in provider_log.read_text().splitlines()] if provider_log.exists() else []


def wait_until(description, condition, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(1)
    print(f"     timed out waiting for: {description}", flush=True)
    return False


def start_bridge():
    return subprocess.Popen(
        [sys.executable, "-m", "chain_llm.bridge", "--state-dir", str(work / "state"),
         "--node-grpc-address", BRIDGE_NODE, "--signing-key-file", str(work / "bridge.key"),
         "--iter-public-key", iter_public_key,
         # No owner takes part in this check. The bridge needs the public key of one, so a new key is made.
         "--owner-public-key", PrivateKey.generate().get_public_key().to_hex(),
         # Requests left unanswered on chain by earlier runs are not served.
         "--start-height", str(start_height),
         "--provider-url", f"http://127.0.0.1:{PROVIDER_PORT}/chat/completions", "--send-attempt-headers"],
        cwd=ROOT, stdout=open(work / "bridge.log", "a"), stderr=subprocess.STDOUT)


def session_records(start_height):
    """Request and response records on the observer since start_height, as two dicts keyed by request deploy ID."""
    found = records.FinalizedRecords(observer, [iter_public_key, bridge_public_key], start_height).poll()
    requests = {deploy_id: record for deploy_id, signer, record in found
                if signer == iter_public_key and record.get("kind") == "request"}
    responses = {record["request"]: record for _, signer, record in found
                 if signer == bridge_public_key and record.get("kind") == "response"}
    return requests, responses


observer = records.connect(OBSERVER)
start_height = observer.show_blocks(1)[0].blockNumber
provider = subprocess.Popen([sys.executable, "-m", "chain_llm.fake_provider", "--port", str(PROVIDER_PORT),
                             "--log", str(provider_log), "--responses", str(work / "responses.json")], cwd=ROOT)
bridge = start_bridge()
# iter gets no provider address and no provider key: only its node, its signing key and the bridge's public key.
iter_env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT), "INIT_WAIT": "0",
            "LLM_TIMEOUT": str(ITER_WAIT_SECONDS), "CHAIN_NODE_GRPC_ADDRESS": ITER_NODE,
            "CHAIN_SIGNING_KEY_FILE": str(work / "iter.key"), "CHAIN_BRIDGE_PUBLIC_KEY": bridge_public_key}
iter_process = subprocess.Popen([sys.executable, "iter.py"], cwd=work / "iter", env=iter_env,
                                stdin=subprocess.PIPE, stdout=open(iter_log, "w"), stderr=subprocess.STDOUT)
try:
    iter_process.stdin.write(b"Run the shell command and tell me what it printed.\n")
    iter_process.stdin.flush()

    answered = lambda: (work / "bridge.log").read_text().count("answered request")  # noqa: E731
    wait_until("three answered attempts", lambda: answered() >= 3, 400)
    bridge.terminate()
    bridge.wait()

    calls = provider_calls()
    check("1. provider received exactly three requests", len(calls) == 3)
    requests, responses = session_records(start_height)
    for number, call in enumerate(calls, 1):
        request, response = requests.get(call["request_deploy_id"]), responses.get(call["request_deploy_id"])
        check(f"1. call {number}: request record on the observer equals what the provider received",
              request is not None and request["body"] == call["body"])
        check(f"1. call {number}: response record on the observer equals the scripted answer",
              response is not None and base64.b64decode(response["body"]) == json.dumps(SCRIPT[number - 1]).encode())
    experience = (work / "iter" / "experience.json").read_text()
    check("1. iter ran the scripted shell command", "SUCCESS, RETURN: " + MARKER in experience)
    check("1. iter executed the scripted send", "the command printed " + MARKER in experience)
    if len(calls) >= 2:
        second_request = json.loads(base64.b64decode(calls[1]["body"]))
        check("2. iter's second request carries the shell output",
              any(MARKER in str(message.get("content")) for message in second_request["messages"]
                  if message.get("role") == "tool"))
        check("2. requests are not streamed", second_request.get("stream") is False)

    # iter's fourth attempt is now waiting for a bridge that is not running.
    wait_until("iter reports a failure", lambda: "TimeoutError" in iter_log.read_text(), 3 * ITER_WAIT_SECONDS)
    check("3. with the bridge stopped, iter reports a timeout", "TimeoutError" in iter_log.read_text())
    check("3. with the bridge stopped, the provider received nothing more", len(provider_calls()) == 3)
    time.sleep(ITER_WAIT_SECONDS / 2)  # iter is now waiting for the same attempt a second time
    requests, responses = session_records(start_height)
    check("3. iter stored exactly one request record for the waiting attempt", len(requests) == 4 and len(responses) == 3)

    # Keep Iter from submitting a fifth request while the fourth finalizes.
    iter_process.terminate()
    iter_process.wait(timeout=10)
    session = calls[0]["session"]
    try:
        audit.audit_session(observer, session, iter_public_key, bridge_public_key, provider_log, start_height, 4)
    except audit.AuditError as error:
        check("3. audit detects the unanswered final attempt", "attempt 4: missing response" in str(error))
    else:
        check("3. audit detects the unanswered final attempt", False)

    bridge = start_bridge()
    wait_until("the waiting attempt is answered", lambda: len(provider_calls()) >= 4, 200)
    waiting = [deploy_id for deploy_id in requests if deploy_id not in responses]
    check("4. after the bridge restarts, the provider receives the waiting attempt",
          len(provider_calls()) >= 4 and len(waiting) == 1 and provider_calls()[3]["request_deploy_id"] == waiting[0])
    check("4. final response visible on observer",
          wait_until("four finalized responses", lambda: len(session_records(start_height)[1]) == 4, 200))
    check("5. independent audit matches all four calls",
          audit.main(["--session", session, "--provider-log", str(provider_log),
                      "--iter-public-key", iter_public_key, "--bridge-public-key", bridge_public_key,
                      "--start-height", str(start_height), "--expected-attempts", "4"]) == 0)
finally:
    iter_process.kill()
    bridge.terminate()
    provider.terminate()

print(f"logs kept in {work}")
print("FAILED: " + "; ".join(failures) if failures else "all checks passed")
sys.exit(1 if failures else 0)
