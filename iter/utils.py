import base64
import json
import os
import sys
import time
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
CHAIN_OWNER_PUBLIC_KEY = os.getenv("CHAIN_OWNER_PUBLIC_KEY", "")  # the owner's supersede records are signed by this key; Iter has no access to its private part
TOOL_PROGRESS_FILE = "tool_progress.json"  # which tool calls of the stored attempt's answer have started and finished
# Tools that are harmless to run a second time. A call that was running when Iter stopped is run again only if
# its tool is listed here and its file in the work directory still equals the file shipped with this program.
REPEAT_SAFE_TOOLS = ("nop", "tui_panel")
CHAIN_PENDING_FILE = "chain_pending.json"  # the stored attempt: kept until release_attempt or supersede_attempt
PAUSE_REQUEST_FILE = "pause_request"  # created by the owner's script to ask the loop to pause between two steps
PAUSE_ACK_FILE = "pause_ack"          # written by the loop while it is paused for that request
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
    One attempt is one request record and one response record on chain.
    The signed request deploy is saved in CHAIN_PENDING_FILE before it is sent. While that file exists, every
    call belongs to the same attempt: it waits for that attempt's response instead of sending a new request, and
    returns the same answer again if the answer is already on chain. The file stays after a usable answer (the
    caller deletes it with release_attempt once what the answer led to is saved) and after an outcome of
    "unknown" or "rejected" (only supersede_attempt deletes it then)."""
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
            # The node also refuses a deploy that is already in a block. If that block is finalized the bridge
            # may answer the request, and if it is not finalized yet it still can be, so the attempt stays open
            # in both cases. The node reports "pending" for a deploy it has never seen too, with no block.
            status = node.deploy_finalization_status(request_deploy_id)
            in_a_block = status.state == records.DEPLOY_STATE_PENDING and status.latestBlockHash
            if status.state != records.DEPLOY_STATE_FINALIZED and not in_a_block:
                raise
        records.wait_finalized(node, request_deploy_id, LLM_TIMEOUT)
    except (DeployAdmissionRefused, RuntimeError):
        # the node refused the deploy, or it failed or expired: the request was never finalized, so the bridge
        # never sent it to the provider. Any other error (a lost reply from the node, a failed status query, a
        # timeout) leaves the outcome open: the pending file is kept and the next call resumes this attempt.
        os.unlink(CHAIN_PENDING_FILE)
        raise
    response = records.wait_for_response(node, CHAIN_BRIDGE_PUBLIC_KEY, request_deploy_id, pending["start_height"], LLM_TIMEOUT)
    if response["outcome"] != "answered":
        raise UnresolvedAttempt(f"request {request_deploy_id[:16]} has outcome {response['outcome']!r} on chain")
    try:
        response_body = base64.b64decode(response["body"])
        if response["status"] != 200:
            raise RuntimeError(f"provider returned HTTP {response['status']}: {response_body[:500].decode('utf-8', 'replace')}")
        completion = ChatCompletion.model_validate_json(response_body)
        if not completion.choices or completion.choices[0].finish_reason in (None, "error"):
            raise RuntimeError("provider response has no valid finish_reason")
    except Exception:
        # the provider's answer is on chain and cannot be used. That outcome is known, so asking again is a new attempt.
        os.unlink(CHAIN_PENDING_FILE)
        raise
    return completion

def pause_between_steps(session, hold_file, announce, sleep=time.sleep):
    """Pauses the loop for as long as PAUSE_REQUEST_FILE exists, and says so in PAUSE_ACK_FILE. Returns whether it
    paused.

    The loop calls this at one place only: at the start of a pass, before it receives input or builds a request,
    and after it has made sure that the step before is saved in full. There nothing has been taken from a channel
    or signed for the next step. Stopping the process while PAUSE_ACK_FILE answers the caller's request therefore
    loses nothing and repeats nothing. Stopping it at another moment can: between the two saves at the end of a
    step a restart restores other loop state, and between taking a message and saving the queue a restart answers
    the message twice (Codex's review of 2026-12-31).

    The request file holds an identifier chosen by whoever asks, and the acknowledgement repeats it beside this
    session. A caller accepts only an acknowledgement that names its own request: one left from an earlier
    request, which the loop is about to delete, names that earlier request (Codex's cancellation race).

    A request is not answered while an attempt, a tool call or a hold is open; that work is finished first and
    the request stays for the next pass. An acknowledgement left by a loop that was stopped is removed."""
    def request():
        try:
            with open(PAUSE_REQUEST_FILE, "r", encoding="utf-8") as file:
                return file.read().strip()
        except FileNotFoundError:
            return None

    def remove_ack():
        try:
            os.unlink(PAUSE_ACK_FILE)
        except FileNotFoundError:
            pass

    paused, answered = False, None
    while True:
        asked = request()
        if asked is None:
            remove_ack()
            if request() is None:  # asked again while the acknowledgement was being removed: answer that request
                return paused
            continue
        if any(os.path.exists(path) for path in (CHAIN_PENDING_FILE, TOOL_PROGRESS_FILE, hold_file)):
            remove_ack()
            return paused
        if not paused or asked != answered:
            with open("pause_ack.tmp", "w", encoding="utf-8") as file:
                json.dump({"session": session, "request": asked,
                           "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, file)
            os.replace("pause_ack.tmp", PAUSE_ACK_FILE)
            if not paused:
                announce("Paused between steps at the owner's request")
            paused, answered = True, asked
        sleep(1)

def release_attempt():
    """Deletes the stored attempt. Called when its answer has been used: what the answer led to is saved, or the
    answer is being replaced by a new request on purpose (no tool call, refusal answered by the backup model)."""
    for path in (CHAIN_PENDING_FILE, TOOL_PROGRESS_FILE):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass

def supersede_in_progress():
    """True if the stored attempt holds a signed supersede whose decision by the bridge has not been read."""
    with open(CHAIN_PENDING_FILE, "r", encoding="utf-8") as file:
        return "supersede" in json.load(file)

def supersede_attempt(client, reason):
    """Gives up the stored attempt so that the next call sends a new request for the same step. A supersede
    record naming the old request is finalized on chain first, so the repeat is on record and the bridge will
    not send the old request to the provider any more. `reason` names the rule of the loop that led to it; it is
    not used when a signed supersede is already saved.
    The signed supersede deploy is saved in the stored attempt before it is sent. A call that follows a failed
    one sends the saved deploy, so one decision leaves one record on chain.
    The bridge honours a supersede of Iter's only inside the owner's bounds and stores its decision as a release
    record. Returns True if it was honoured: the stored attempt is deleted. Returns False if it was refused:
    the stored attempt stays, and only the owner's supersede (see owner_release_watch) ends the hold."""
    records, node = client["records"], client["node"]
    with open(CHAIN_PENDING_FILE, "r", encoding="utf-8") as file:
        pending = json.load(file)
    if "supersede" in pending:
        supersede = records.deploy_from_bytes(base64.b64decode(pending["supersede"]))
    else:
        request = records.deploy_from_bytes(base64.b64decode(pending["deploy"]))
        supersede = records.sign_record(node, client["key"], records.supersede_record(request.sig.hex(), reason))
        _write_pending(dict(pending, supersede=base64.b64encode(supersede.SerializeToString()).decode()))
    from f1r3fly.client import DeployAdmissionRefused
    try:
        try:
            node.send_deploy(supersede)
        except DeployAdmissionRefused:
            pass  # the node refuses a deploy that is already in a block; the wait below tells which case this is
        records.wait_finalized(node, supersede.sig.hex(), LLM_TIMEOUT)
    except RuntimeError:
        # the deploy failed or expired and stores no record: the next call signs a new one
        pending.pop("supersede", None)
        _write_pending(pending)
        raise
    release = records.wait_for_release(node, CHAIN_BRIDGE_PUBLIC_KEY, supersede.sig.hex(), pending["start_height"], LLM_TIMEOUT)
    # The release record is found by the supersede's deploy ID. Its decision counts for the stored attempt
    # only if it names the stored attempt's request; the bridge still holds any other.
    request_deploy_id = records.deploy_from_bytes(base64.b64decode(pending["deploy"])).sig.hex()
    if release["decision"] != "honoured" or release.get("request") != request_deploy_id:
        pending.pop("supersede", None)  # this proposal is settled as refused; a later one is a new record
        _write_pending(pending)
        return False
    os.unlink(CHAIN_PENDING_FILE)
    return True

def stored_request(client):
    """Returns (deploy ID of the stored attempt's request, a block height at or below that request)."""
    with open(CHAIN_PENDING_FILE, "r", encoding="utf-8") as file:
        pending = json.load(file)
    return client["records"].deploy_from_bytes(base64.b64decode(pending["deploy"])).sig.hex(), pending["start_height"]

def _owner_record_watch(client, kind, **fields):
    """Returns found(): it reads the blocks finalized since its last call and returns the first record signed with
    the owner's key that has the given kind and fields and names the stored attempt's request, or None.
    Iter cannot store such a record: it does not hold the owner's key."""
    request_deploy_id, start_height = stored_request(client)
    reader = client["records"].FinalizedRecords(client["node"], [CHAIN_OWNER_PUBLIC_KEY], start_height)
    wanted = dict(fields, kind=kind, request=request_deploy_id)
    def found():
        for _, _, record in reader.poll():
            if all(record.get(name) == value for name, value in wanted.items()):
                return record
        return None
    return found

def owner_release_watch(client):
    """Returns (deploy ID of the stored attempt's request, released). released() returns True once a supersede
    record signed with the owner's key names that request. The owner stores it with shard/supersede.sh."""
    found = _owner_record_watch(client, "supersede")
    return stored_request(client)[0], lambda: found() is not None

def owner_tool_call_watch(client, call, start):
    """Returns statement(): "ran" or "did-not-run" once the owner has stored a tool-call record for this call
    and this start of it in the stored attempt's answer (shard/resolve-tool-call.sh), else None."""
    found = _owner_record_watch(client, "tool-call", call=call, start=start)
    def statement():
        record = found()
        return record["statement"] if record else None
    return statement

def load_tool_progress(request_deploy_id):
    """Returns the marks for the tool calls in the answer to the given request, in the order of the calls:
    {"state": "started", "tool", "start", "arguments", "revision"} or {"state": "finished", "tool", "failed", "content"}. Marks left by another
    request are not returned."""
    try:
        with open(TOOL_PROGRESS_FILE, "r", encoding="utf-8") as file:
            progress = json.load(file)
    except FileNotFoundError:
        return []
    return progress["calls"] if progress["request"] == request_deploy_id else []

def save_tool_progress(request_deploy_id, calls):
    with open("tool_progress.tmp", "w", encoding="utf-8") as file:
        json.dump({"request": request_deploy_id, "calls": calls}, file, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    os.replace("tool_progress.tmp", TOOL_PROGRESS_FILE)

def tool_revision(tool_path):
    """Returns the SHA-256 of the tool's file, or "" if there is no such file. Stored in the "started" mark,
    so that a call is run again after a restart only with the code it started with."""
    import hashlib
    try:
        return hashlib.sha256(Path(tool_path).read_bytes()).hexdigest()
    except OSError:
        return ""

def repeat_safe(tool_name, tool_path):
    """True if running the tool a second time is harmless: it is one of REPEAT_SAFE_TOOLS and its file has not
    been changed since it was shipped. A tool can rewrite the files in the work directory, its own included,
    so the name alone is not enough."""
    shipped = Path(__file__).resolve().parent / "tools" / (tool_name + ".py")
    try:
        return tool_name in REPEAT_SAFE_TOOLS and Path(tool_path).read_bytes() == shipped.read_bytes()
    except OSError:
        return False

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
    release_attempt()  # the primary model's refusal is the answer to that attempt; the backup call is a new attempt
    return _chain_completion(client, model=backup_model, **_with_provider(kwargs, BACKUP_PROVIDER)), backup_model
