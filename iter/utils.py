import base64
import json
import os
import sys
from pathlib import Path

# --------------------------------------------------------------------
# LLM configuration, routing and refusal fallback:
# Iter has no direct connection to a model provider. Each request is stored
# on the shard as a request record; the bridge beside the LLM node sends it
# to the provider and stores the answer as a response record, which Iter
# reads back after it is finalized (see ../chain_llm/records.py).
# Always tries the primary model first. If no usable message is returned
# (refusal, empty message, content filter, or API error), the same request
# is retried once with LLM_BACKUP_MODEL (if set).
# --------------------------------------------------------------------
CHAIN_NODE_GRPC_ADDRESS = os.getenv("CHAIN_NODE_GRPC_ADDRESS", "127.0.0.1:40411")  # Iter's own node (validator1's deploy queue)
CHAIN_SIGNING_KEY_FILE = os.getenv("CHAIN_SIGNING_KEY_FILE", "")  # file holding Iter's private key in hex
CHAIN_BRIDGE_PUBLIC_KEY = os.getenv("CHAIN_BRIDGE_PUBLIC_KEY", "")  # only response records signed by this key are accepted
CHAIN_PENDING_FILE = "chain_pending.json"  # the attempt whose response has not been read yet
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "500"))  # seconds to wait for each of: request finalized, response finalized
MODEL = os.getenv("LLM_MODEL", "qwen/qwen4-35b-a3b")
BACKUP_MODEL = os.getenv("LLM_BACKUP_MODEL", "")
PROVIDER = os.getenv("LLM_PROVIDER", "auto").strip()
BACKUP_PROVIDER = os.getenv("LLM_BACKUP_PROVIDER", "auto").strip()
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "20000"))
TOOL_CHOICE = os.getenv("TOOL_CHOICE", "required")

class UnresolvedAttempt(Exception):
    """The bridge could not tell whether the provider served a request, or refused the request record.
    Iter must stop instead of asking again: a second request could be a second paid call for one step."""

def create_client(session_id):
    # imported here, not at module level: the per-call tool/channel/transformation workers never need them
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from chain_llm import records
    from f1r3fly.crypto import PrivateKey
    return {
        "records": records,
        "node": records.connect(CHAIN_NODE_GRPC_ADDRESS),
        "key": PrivateKey.from_hex(Path(CHAIN_SIGNING_KEY_FILE).read_text().strip()),
        "session": session_id,
        "next_attempt": 1,
    }

def is_refusal(response):
    """True if the response did not return a usable LLM message."""
    try:
        choice = response.choices[0]
        message = choice.message
    except (AttributeError, IndexError, TypeError):
        return True
    if message is None:
        return True
    if str(getattr(choice, "finish_reason", "") or "").lower() in ("refusal", "content_filter"):
        return True
    if getattr(message, "refusal", None):
        return True
    return not (getattr(message, "content", None) or getattr(message, "tool_calls", None))

def _with_provider(kwargs, provider):
    if provider in ("", "auto"):
        return kwargs
    extra_body = dict(kwargs.get("extra_body") or {})
    extra_body["provider"] = {"only": [provider], "allow_fallbacks": False}
    return dict(kwargs, extra_body=extra_body)

def _write_pending(pending):
    with open("chain_pending.tmp", "w", encoding="utf-8") as file:
        json.dump(pending, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace("chain_pending.tmp", CHAIN_PENDING_FILE)

def _chain_completion(client, extra_body=None, **kwargs):
    """Sends one request to the provider through the shard and returns the answer as a ChatCompletion.
    One call is one attempt: one request record and one response record on chain.
    The signed request deploy is saved in CHAIN_PENDING_FILE before it is sent. If Iter is interrupted or times
    out while waiting, the next call waits for that attempt's response instead of sending a new request."""
    from openai.types.chat import ChatCompletion
    from f1r3fly.client import DeployAdmissionRefused
    records, node = client["records"], client["node"]
    try:
        with open(CHAIN_PENDING_FILE, "r", encoding="utf-8") as file:
            pending = json.load(file)
        deploy = records.deploy_from_bytes(base64.b64decode(pending["deploy"]))
    except FileNotFoundError:
        # the exact bytes the bridge posts to the provider; extra_body fields are top-level request fields
        body = json.dumps(dict(kwargs, stream=False, **(extra_body or {})), ensure_ascii=False).encode("utf-8")
        attempt, client["next_attempt"] = client["next_attempt"], client["next_attempt"] + 1
        start_height = node.show_blocks(1)[0].blockNumber
        deploy = records.sign_record(node, client["key"], records.request_record(client["session"], attempt, body))
        pending = {"deploy": base64.b64encode(deploy.SerializeToString()).decode(), "start_height": start_height}
        _write_pending(pending)
    request_deploy_id = deploy.sig.hex()
    try:
        try:
            node.send_deploy(deploy)  # the node accepts a deploy it already holds, so a resend is harmless
        except DeployAdmissionRefused:
            # The node also refuses a deploy it has already finalized, once the deploy's validity window has
            # passed. That request is on chain and the bridge may answer it, so the attempt stays open.
            if node.deploy_finalization_status(request_deploy_id).state != records.DEPLOY_STATE_FINALIZED:
                raise
        records.wait_finalized(node, request_deploy_id, LLM_TIMEOUT)
    except (DeployAdmissionRefused, RuntimeError):
        # the node refused the deploy, or it failed or expired: the request was never finalized, so the bridge
        # never sent it to the provider. Any other error (a lost reply from the node, a failed status query, a
        # timeout) leaves the outcome open: the pending file is kept and the next call resumes this attempt.
        os.unlink(CHAIN_PENDING_FILE)
        raise
    response = records.wait_for_response(node, CHAIN_BRIDGE_PUBLIC_KEY, request_deploy_id, pending["start_height"], LLM_TIMEOUT)
    os.unlink(CHAIN_PENDING_FILE)
    if response["outcome"] != "answered":
        raise UnresolvedAttempt(f"request {request_deploy_id[:16]} has outcome {response['outcome']!r} on chain")
    response_body = base64.b64decode(response["body"])
    if response["status"] != 200:
        raise RuntimeError(f"provider returned HTTP {response['status']}: {response_body[:500].decode('utf-8', 'replace')}")
    completion = ChatCompletion.model_validate_json(response_body)
    if not completion.choices or completion.choices[0].finish_reason in (None, "error"):
        raise RuntimeError("provider response has no valid finish_reason")
    return completion

def chat_completion(client, model=None, backup_model=None, **kwargs):
    """Returns (response, used_model). Primary first, backup if no message returned."""
    model = MODEL if model is None else model
    backup_model = BACKUP_MODEL if backup_model is None else backup_model
    kwargs.setdefault("max_tokens", MAX_TOKENS)
    kwargs.setdefault("tool_choice", TOOL_CHOICE)
    kwargs.setdefault("extra_body", {"enable_thinking": True})
    use_backup = bool(backup_model) and backup_model != model
    try:
        response = _chain_completion(client, model=model, **_with_provider(kwargs, PROVIDER))
        if not use_backup or not is_refusal(response):
            return response, model
    except (UnresolvedAttempt, TimeoutError):
        raise  # a timed-out attempt stays pending and is waited for again; it is not replaced by a backup call
    except Exception as error:
        if not use_backup or os.path.exists(CHAIN_PENDING_FILE):
            raise  # an attempt with an open outcome is resumed by the next call; it is not replaced by a backup call
        try:
            return _chain_completion(client, model=backup_model, **_with_provider(kwargs, BACKUP_PROVIDER)), backup_model
        except (UnresolvedAttempt, TimeoutError):
            raise
        except Exception:
            raise error
    return _chain_completion(client, model=backup_model, **_with_provider(kwargs, BACKUP_PROVIDER)), backup_model
