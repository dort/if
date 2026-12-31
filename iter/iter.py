import datetime
import inspect
import json
import os
import sys
import time
import importlib.util
import signal
import subprocess
import tempfile
import uuid
import re
import tui
import utils
from pathlib import Path

# --------------------------------------------------------------------
# 0. Configuration:
# --------------------------------------------------------------------
MAX_MEMORY_CHARS = int(os.getenv("MAX_MEMORY_CHARS", "3000"))
KEEP_REASONING_IN_EPISODE = os.getenv("KEEP_REASONING_IN_EPISODE", "True") == "True"
PRINT_CALLS = os.getenv("PRINT_CALLS", "False") == "True"
MAX_TOOL_CALLS = int(os.getenv("MAX_TOOL_CALLS", "10"))
MAX_TOOL_OUTPUT_CHARS = int(os.getenv("MAX_TOOL_OUTPUT_CHARS", "100000"))
MAX_EXPERIENCE_CHARS = int(os.getenv("MAX_EXPERIENCE_CHARS", "1000000"))
MAX_EXPERIENCE_SIZE = int(os.getenv("MAX_EXPERIENCE_SIZE", "100"))
RETAIN_EXPERIENCE_SIZE = int(os.getenv("RETAIN_EXPERIENCE_SIZE", "30"))
MAX_FAST_STEPS = int(os.getenv("MAX_FAST_STEPS", "20"))
SLOW_STEP_DELAY = int(os.getenv("SLOW_STEP_DELAY", "1"))
ERROR_RECOVERY_TIME = float(os.getenv("ERROR_RECOVERY_TIME", "1"))
MAX_ANSWERS_WITHOUT_TOOL_CALL = 5  # in one step; then the step fails and is retried after the error wait
RETURN_VALUE_PRESERVE = int(os.getenv("RETURN_VALUE_PRESERVE", str(MAX_TOOL_OUTPUT_CHARS + 100)))  # + room for the "Step ...: " prefix and " [TRUNCATED]": nothing gets cut
RETURN_VALUE_PRESERVE_MESSAGES = int(os.getenv("RETURN_VALUE_PRESERVE_MESSAGES", "10"))
IMAGE_PRESERVE_MESSAGES = int(os.getenv("IMAGE_PRESERVE_MESSAGES", "10"))
DEFAULT_DELAY = float(os.getenv("DEFAULT_DELAY", "0"))
INIT_WAIT = float(os.getenv("INIT_WAIT", "10"))
MAX_TOOLS = int(os.getenv("MAX_TOOLS", "30"))
MAX_CONTEXT_TRANSFORMATIONS = int(os.getenv("MAX_CONTEXT_TRANSFORMATIONS", "30"))
MAX_TOOL_DESCRIPTION_CHARS = int(os.getenv("MAX_TOOL_DESCRIPTION_CHARS", "500"))
DYNAMIC_TIMEOUT = float(os.getenv("DYNAMIC_TIMEOUT", "180"))

# --------------------------------------------------------------------
# 1. Dynamic execution:
# --------------------------------------------------------------------
def dynamic_worker():
    path = Path(sys.argv[2])
    function = sys.argv[3]
    result_path = Path(sys.argv[4])
    payload_path = Path(sys.argv[5])
    try:
        payload = json.loads(payload_path.read_text())
        spec = importlib.util.spec_from_file_location("_dynamic_" + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if function == "__description__":
            result = str(module.DESCRIPTION)
        elif function == "__tool_metadata__":
            parameters = inspect.signature(module.run).parameters.values()
            description = str(module.DESCRIPTION)
            if len(description) > MAX_TOOL_DESCRIPTION_CHARS:
                description = description[:MAX_TOOL_DESCRIPTION_CHARS] + " [DESCRIPTION TRUNCATED]"
            result = {"description": description, "parameters": [parameter.name for parameter in parameters if parameter.kind not in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)]}
        else:
            callback = getattr(module, function)
            kwargs = payload.get("kwargs", {})
            if function == "receive" and "experience" not in inspect.signature(callback).parameters:
                kwargs.pop("experience", None)
            result = callback(*payload.get("args", []), **kwargs)
            if function != "transform" and result is not None and not (function == "receive" and isinstance(result, dict)):
                result = str(result)
        output = {"ok": True, "result": result}
    except BaseException as error:
        output = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    try:
        result_path.write_text(json.dumps(output, ensure_ascii=False))
    except BaseException as error:
        result_path.write_text(json.dumps({"ok": False, "error": f"Result serialization failed: {type(error).__name__}: {error}"}, ensure_ascii=False))

def invoke_dynamic(path, function, /, *args, **kwargs):
    result_fd, result_file = tempfile.mkstemp(prefix="iter-result-", suffix=".json")
    payload_fd, payload_file = tempfile.mkstemp(prefix="iter-payload-", suffix=".json")
    try:
        os.close(result_fd)
        os.close(payload_fd)
        Path(payload_file).write_text(json.dumps({"args": args, "kwargs": kwargs}, ensure_ascii=False))
        inherit_stdin = Path(path).stem == "terminal" and function == "receive"
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--invoke", str(Path(path).resolve()), function, result_file, payload_file],
            stdin=None if inherit_stdin else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=not inherit_stdin,
            close_fds=True
        )
        try:
            process.wait(timeout=DYNAMIC_TIMEOUT)
        except subprocess.TimeoutExpired:
            if inherit_stdin:
                process.kill()
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait()
            return {"ok": False, "error": f"TIMEOUT after {DYNAMIC_TIMEOUT}s"}
        try:
            return json.loads(Path(result_file).read_text())
        except Exception:
            return {"ok": False, "error": f"Dynamic process exited with code {process.returncode} without a valid result"}
    finally:
        for file in (result_file, payload_file):
            try:
                os.unlink(file)
            except FileNotFoundError:
                pass

if len(sys.argv) > 1 and sys.argv[1] == "--invoke":
    dynamic_worker()
    sys.exit(0)

# --------------------------------------------------------------------
# 2. Runtime helpers:
# --------------------------------------------------------------------
def get_current_time():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def prefix_message(message, prefix):
    content = message.get("content")
    if message.get("role") != "user":
        raise ValueError("Channel message must have role 'user'")
    if isinstance(content, str):
        return {**message, "content": prefix + content}
    if not isinstance(content, list) or not content or any(
        not isinstance(part, dict) or not isinstance(part.get("type"), str)
        or (part["type"] == "text" and not isinstance(part.get("text"), str))
        for part in content
    ):
        raise ValueError("Channel message must contain text or a list of content parts")
    return {**message, "content": [{"type": "text", "text": prefix}] + content}

def message_text(message):
    content = message["content"]
    if isinstance(content, str):
        return content
    return "\n".join(part["text"] if part["type"] == "text" else "[" + part["type"] + "]" for part in content)

def receive(experience, channel_errors):
    events = []
    user_task = False
    # The fullscreen TUI owns stdin; collect its completed input lines.
    if tui.terminal_ui_active():
        while True:
            line = tui.poll_input()
            if not line:
                break
            events.append("[terminal] " + line)
            user_task = True
    paths = [path for path in sorted(Path("channels").glob("*.py")) if not path.name.startswith("_")]
    for path in paths:
        if tui.terminal_ui_active() and path.stem == "terminal":
            continue  # Avoid a competing stdin reader.
        try:
            result = invoke_dynamic(path, "receive", experience=experience)
            if not result["ok"]:
                raise RuntimeError(result["error"])
            event = result["result"]
            starts_task = True
            if isinstance(event, dict) and "message" in event:
                starts_task = event.get("user_task", True)
                if not isinstance(starts_task, bool):
                    raise ValueError("user_task must be a boolean")
                event = event["message"]
            if event is None or event == "":
                continue
            prefix = "[" + path.stem + "] "
            if isinstance(event, dict):
                events.append(prefix_message(event, prefix))
            elif isinstance(event, str):
                events.append(prefix + event)
            else:
                raise ValueError("Channel must return text or a user message")
            user_task = user_task or starts_task
        except Exception as error:
            channel_errors.append(f"[CHANNEL ERROR in {path}: {type(error).__name__}: {error}. Repair {path} if needed.]")
    if events and all(isinstance(event, str) for event in events):
        events = ["\n".join(events)]
    return ([{"role": "user", "content": event} if isinstance(event, str) else event
             for event in events], user_task)

def slow_wait_for_input(experience, channel_errors):
    tui.wait(SLOW_STEP_DELAY)
    events = []
    for second in range(SLOW_STEP_DELAY):
        time.sleep(1)
        if os.path.exists(utils.PAUSE_REQUEST_FILE):
            # The owner asks for a pause. It is answered at the start of the next pass, so the wait ends here,
            # before anything more is taken from a channel; otherwise an idle loop would answer only when the
            # wait is over, up to SLOW_STEP_DELAY seconds later. The rest of this wait is not made up afterwards.
            return events, False
        received, user_task = receive(experience, channel_errors)
        events.extend(received)
        if received:  # wake on any event: user tasks and non-task channel results (e.g. a finished job)
            return events, user_task
    return events, False

def wait_for_supersede():
    """Called when the stored attempt's outcome on chain is "unknown" or "rejected": the provider may have been
    paid for it and its answer cannot be read. The attempt is never dropped silently (the owner's decision of
    2026-12-25). It is given up only through a supersede record on chain, and this function returns once that
    record is finalized, so that the loop's next call sends a new request.
    What leads to a supersede: the loop's own rule, once per step, when the step is work for a user and its
    reply is blocked without the answer. The bridge honours such a
    supersede only inside the owner's bounds and says so in a release record. For self-chosen work, after that
    one automatic supersede, and after one the bridge refused, only the owner ends the hold: shard/supersede.sh
    stores a supersede record signed with the owner's key, which nothing in Iter's container holds, and this
    function finds it on chain. While it waits, Iter answers every incoming message with the same notice,
    without a model call."""
    global pending_event_append, automatic_supersedes
    request_deploy_id, owner_released = utils.owner_release_watch(client)
    notice = "I'm waiting for a decision on an earlier request."
    operator_notice = (f"A model request has an unknown outcome on chain. Iter makes no model call until the owner "
                       f"runs: shard/supersede.sh {request_deploy_id}")
    def released_by_owner():
        try:
            return owner_released()
        except Exception as error:  # for example the node is unreachable: the next pass reads again
            tui.failure(f"could not read the chain for the owner's supersede: {type(error).__name__}: {error}")
            return False
    def send_notice(answers_a_message=False):
        announce_hold(notice, operator_notice, answers_a_message)
    def supersede(reason):
        while True:
            try:
                return utils.supersede_attempt(client, reason)
            except Exception as error:  # for example the node is unreachable: try again, the decision stands
                tui.failure(f"supersede not settled yet: {type(error).__name__}: {error}")
                if released_by_owner():  # the owner's record ends the hold whatever becomes of Iter's own
                    utils.release_attempt()
                    return True
                time.sleep(ERROR_RECOVERY_TIME)
    if released_by_owner():  # stored while Iter was not running
        utils.release_attempt()
        return
    try:
        return _wait_for_supersede(request_deploy_id, released_by_owner, send_notice, supersede)
    finally:
        end_hold()

def _wait_for_supersede(request_deploy_id, released_by_owner, send_notice, supersede):
    global pending_event_append, automatic_supersedes
    if utils.supersede_in_progress():  # Iter stopped after signing a supersede and before reading the bridge's decision
        if supersede(None):
            return
    elif not post_task_mode and automatic_supersedes == 0:
        # Counted and saved before the record is sent: a stop in between must not allow a second automatic one.
        automatic_supersedes += 1
        save_loop_state()
        if supersede("blocked-user-task"):
            return
    # Not work for a user, or the one automatic supersede of this step is used, or the bridge refused it.
    # From here only the owner's record ends the hold. A message that arrives now is saved for its own
    # step and answered with the notice; its arrival does not make the older request worth a paid repeat
    # (the owner's decision of 2026-12-26, on Codex's recommendation).
    send_notice()
    while True:
        if released_by_owner():
            utils.release_attempt()
            return
        time.sleep(1)
        received, user_task = receive(experience, channel_errors)
        if received:
            pending_event_append = (pending_event_append[0] + received, pending_event_append[1] or user_task)
            save_loop_state()
            send_notice(answers_a_message=True)

def wait_for_tool_call_statement(request_deploy_id, call_number, mark, tool_name):
    """Called after a restart for a tool call that was marked as started and not as finished, when the tool is not
    harmless to repeat. Iter does not run it again by itself: a message could be sent twice, a command could
    run twice. It waits for the owner's tool-call record on chain (shard/resolve-tool-call.sh), answers every
    incoming message with the notice, and returns the owner's statement, "ran" or "did-not-run"."""
    global pending_event_append
    statement = utils.owner_tool_call_watch(client, call_number, mark["start"])
    notice = "I'm waiting for confirmation of an earlier tool call."
    operator_notice = (f"Iter was stopped while tool call {call_number} ({tool_name}) was running. Its arguments: "
                       f"{mark['arguments'][:1000]}\nLook at whether its effect is there, then run: "
                       f"shard/resolve-tool-call.sh {request_deploy_id} {call_number} {mark['start']} ran\n"
                       f"or the same with did-not-run in place of ran.")
    def send_notice(answers_a_message=False):
        announce_hold(notice, operator_notice, answers_a_message)
    try:
        return _wait_for_tool_call_statement(statement, send_notice)
    finally:
        end_hold()

def _wait_for_tool_call_statement(statement, send_notice):
    global pending_event_append
    send_notice()
    while True:
        try:
            stated = statement()
        except Exception as error:  # for example the node is unreachable: the next pass reads again
            tui.failure(f"could not read the chain for the owner's statement: {type(error).__name__}: {error}")
            stated = None
        if stated:
            return stated
        time.sleep(1)
        received, user_task = receive(experience, channel_errors)
        if received:  # kept for the next step
            pending_event_append = (pending_event_append[0] + received, pending_event_append[1] or user_task)
            save_loop_state()
            send_notice(answers_a_message=True)

HOLD_FILE = "hold.txt"  # what the owner has to do to end the present hold; read with shard/show-hold.sh
# Added to a hold notice that answers a message. The message is saved in loop_state.json before the notice is sent.
SAVED_MESSAGE = " I've saved your message."

def announce_hold(notice, operator_notice, answers_a_message):
    """Tells people that Iter is held, and tells the owner how to end it. The channels get the short notice, in the
    wording the owner approved on 2026-12-26. The
    command, with the request's ID and for a tool call its arguments, goes only to Iter's own terminal and to
    HOLD_FILE in the work directory: it is of use to the owner alone, and tool arguments may hold text that was
    not meant for every chat."""
    with open(HOLD_FILE, "w", encoding="utf-8") as file:
        file.write(f"Held since {get_current_time()} by iter's clock.\n{operator_notice}\n")
    # The channels first: if writing to the terminal failed, people would not be told, and the caller removes
    # HOLD_FILE when it leaves the hold for any reason (found by Iterfly in review).
    for path in sorted(Path("channels").glob("*.py")):
        if not path.name.startswith("_"):
            # a channel that cannot send reports an error, which is ignored
            invoke_dynamic(path, "send", notice + (SAVED_MESSAGE if answers_a_message else ""))
    tui.failure(operator_notice)

def end_hold():
    try:
        os.unlink(HOLD_FILE)
    except FileNotFoundError:
        pass

def save_experience(experience):
    with open("experience.tmp", "w", encoding="utf-8") as file:
        json.dump(experience, file, ensure_ascii=False, indent=2)
    os.replace("experience.tmp", "experience.json")

def save_loop_state():
    with open("loop_state.tmp", "w", encoding="utf-8") as file:
        json.dump({"post_task_mode": post_task_mode, "autonomous_steps": autonomous_steps, "new_burst": new_burst, "pending_event_append": pending_event_append, "automatic_supersedes": automatic_supersedes}, file, ensure_ascii=False)
    os.replace("loop_state.tmp", "loop_state.json")

# --------------------------------------------------------------------
# 3. Dynamic components:
# --------------------------------------------------------------------
def load_tools():
    inops = {}
    errors = []
    paths = [path for path in sorted(Path("tools").glob("*.py")) if not path.name.startswith("_")]
    for path in paths[:MAX_TOOLS]:
        try:
            result = invoke_dynamic(path, "__tool_metadata__")
            if not result["ok"]:
                raise RuntimeError(result["error"])
            metadata = result["result"]
            inops[path.stem] = (path, metadata["description"], metadata["parameters"])
        except Exception as error:
            errors.append(f"[TOOL ERROR in {path}: {type(error).__name__}: {error}. Repair {path} if needed.]")
    return inops, len(paths) - MAX_TOOLS, "\n".join(errors)

def native_tools(inops):
    tools = []
    for name, (path, description, parameters) in inops.items():
        tools.append({"type": "function", "function": {"name": name, "description": description, "parameters": {"type": "object", "properties": { parameter: { "type": "string" } for parameter in parameters }, "required": [parameter for parameter in parameters], "additionalProperties": False}}})
    return tools

def load_transformation_descriptions():
    paths = sorted(path for path in Path("transformations").glob("*.py") if not path.name.startswith("_"))
    active_paths = paths[:MAX_CONTEXT_TRANSFORMATIONS]
    entries = []
    for path in active_paths:
        result = invoke_dynamic(path, "__description__")
        if result["ok"]:
            entries.append(f"{path.stem}: {result['result']}")
        else:
            entries.append(f"{path.stem}: [DESCRIPTION MISSING]")
    return "\n".join(entries), active_paths, max(0, len(paths) - MAX_CONTEXT_TRANSFORMATIONS)

def load_channel_names():
    return "\n".join(path.stem for path in sorted(Path("channels").glob("*.py")) if not path.name.startswith("_"))

def apply_transformation(messages, tools, paths):
    errors = []
    for path in paths:
        try:
            result = invoke_dynamic(path, "transform", messages, tools)
            if not result["ok"]:
                raise RuntimeError(result["error"])
            messages, tools = result["result"]
        except Exception as error:
            errors.append(f"[RUNTIME ERROR in {path}: {type(error).__name__}: {error}. Repair {path} if needed.]")
    return messages, tools, "\n".join(errors)

def load_memory():
    memory_paths = [path for path in sorted(Path("memory").rglob("*")) if path.is_file() and not any(part.startswith("_") for part in path.relative_to("memory").parts)]
    memory_contents = [(path, path.read_text(encoding="utf-8", errors="replace").strip()) for path in memory_paths]
    memory_len = sum(len(content) for _, content in memory_contents)
    if memory_len <= MAX_MEMORY_CHARS:
        MARGIN = MAX_MEMORY_CHARS - memory_len
        MEMORY = f"[{MARGIN} CHARACTERS BELOW MAXIMUM]\n./memory/:\n"
        MEMORY += "\n\n".join(f"{path}:\n{content}" for path, content in memory_contents)
    else:
        MEMORY = "./memory/:\n" + "\n".join(str(path) for path in memory_paths)
    return MEMORY, memory_len - MAX_MEMORY_CHARS

# --------------------------------------------------------------------
# 4. Main loop
# --------------------------------------------------------------------
try:
    with open("experience.json", "r", encoding="utf-8") as file:
        experience = json.load(file)
except FileNotFoundError:
    experience = []
SESSION_ID = str(uuid.uuid4())
client = utils.create_client(SESSION_ID)
end_hold()  # a HOLD_FILE left by a loop that was stopped while held; a hold that still applies is announced again
time.sleep(INIT_WAIT)
Path("memory").mkdir(exist_ok=True)
Path("transformations").mkdir(exist_ok=True)
channel_errors = []
post_task_mode, autonomous_steps, new_burst, pending_event_append = False, 0, True, ([], False)
consecutive_errors = 0
loop_state_unsaved = False  # set while the loop state in memory is ahead of loop_state.json at the end of a step
automatic_supersedes = 0  # supersedes decided by the loop's own rule since the last completed step; saved in loop_state.json
try: # restore loop state saved alongside experience, so a restart continues where it left off
    with open("loop_state.json", "r", encoding="utf-8") as file:
        loop_state = json.load(file)
    post_task_mode, autonomous_steps, new_burst = loop_state["post_task_mode"], loop_state["autonomous_steps"], loop_state["new_burst"]
    pending_event_append = tuple(loop_state["pending_event_append"])
    automatic_supersedes = loop_state.get("automatic_supersedes", 0)  # absent in a file saved before 2026-12-25
except FileNotFoundError:
    pass
cleanup_interval = MAX_EXPERIENCE_SIZE - RETAIN_EXPERIENCE_SIZE
cleanup_bucket = -1  # clean once after a restart; the loop then records the bucket from the loaded length
tui.header(utils.MODEL, SESSION_ID, len(experience)) # Starts Terminal UI
while True:
    current_bucket = len(experience) // cleanup_interval
    if current_bucket > cleanup_bucket:
        for i, old_message in enumerate(experience):
            if i < len(experience) - RETURN_VALUE_PRESERVE_MESSAGES:
                if old_message.get("role") == "tool" and len(old_message.get("content", "")) > RETURN_VALUE_PRESERVE:
                    old_message["content"] = old_message.get("content", "")[:RETURN_VALUE_PRESERVE] + " [TRUNCATED]"
                for key in ("reasoning", "reasoning_details", "reasoning_content"):
                    old_message.pop(key, None)
            if i < len(experience) - IMAGE_PRESERVE_MESSAGES and old_message.get("role") == "user":
                content = old_message.get("content")
                if isinstance(content, list):
                    old_message["content"] = [
                        {"type": "text", "text": "[IMAGE TRUNCATED]"}
                        if isinstance(part, dict) and part.get("type") == "image_url" else part
                        for part in content
                    ]
        cleanup_bucket = current_bucket
    if len(experience) >= MAX_EXPERIENCE_SIZE:
        experience = experience[-RETAIN_EXPERIENCE_SIZE:]
        cleanup_bucket = len(experience) // cleanup_interval
    sizes = [len(json.dumps(message, ensure_ascii=False)) for message in experience]
    total, drop = sum(sizes), 0
    while total > MAX_EXPERIENCE_CHARS and drop < len(experience) - 1:  # kick out oldest messages beyond the character budget
        total, drop = total - sizes[drop], drop + 1
    experience = experience[drop:]
    while experience and experience[0].get("role") == "tool":
        experience = experience[1:]
    history_checkpoint = len(experience) #before user input
    try:
        # A save of the loop state that failed at the end of the step before, or after the wait, is repeated
        # first. Until it succeeds the loop neither acknowledges a pause nor takes input nor asks the model:
        # the step's result is in the history, and a restart from the older loop state would continue the
        # finished task or lose a message received during the wait (found by Codex with a probe).
        if loop_state_unsaved:
            save_loop_state()
            loop_state_unsaved = False
        # The one place at which the loop may be stopped without losing or repeating anything; see the function.
        utils.pause_between_steps(SESSION_ID, HOLD_FILE, tui.status)
        time.sleep(DEFAULT_DELAY)
        event_append, user_task = pending_event_append
        if not user_task:
            received, user_task = receive(experience, channel_errors)
            event_append = event_append + received
        if event_append:
            # Kept in memory as queued until both saves below have succeeded. A message just taken from a
            # channel exists nowhere else: if the save of the history fails, the failure handler cuts the
            # history back, and without this the message was gone (found by Codex with a probe).
            pending_event_append = (event_append, user_task)
            loop_state_unsaved = True  # the queue in memory is ahead of the file until the second save below
            tui.incoming("\n".join(message_text(event) for event in event_append))
            timestamp = "Step " + get_current_time() + ": "
            experience.extend(prefix_message(event, timestamp) for event in event_append)
            save_experience(experience)
            # The input is now in the saved history. If the save of the loop state below fails, the history in
            # memory must keep it (the failure handler cuts back to the checkpoint) and the queue must not be
            # read as still holding it: the save is repeated at the start of the next pass, before a pause is
            # acknowledged or anything else is done. Before, such a failure let a pause be acknowledged with
            # the input in the file's history and in the file's queue, so a restart took it twice, and a
            # cancelled pause went on without it (found by Codex with a probe).
            history_checkpoint = len(experience)
            pending_event_append = ([], False)
            if user_task:
                # Set before the state is saved. A loop that is stopped later in this step and started
                # again must still know that the step is work for a user: the message itself is already
                # in the history and is not received a second time.
                autonomous_steps, new_burst, post_task_mode = 0, False, False
            save_loop_state()
            loop_state_unsaved = False
        if user_task:
            autonomous_steps, new_burst, post_task_mode = 0, False, False
            base_temporary_message = []
        elif new_burst:
            post_task_mode, new_burst = True, False
            tui.status("Autonomous task selection")
            base_temporary_message = [{"role": "user", "content": "Step " + get_current_time() + ": [TASK COMPLETED. DO NOT RE-SEND THE COMPLETED RESPONSE BUT SEND IN CASE YOU FORGOT. NOW QUERY FOR AND PICK A TASK BASED ON YOUR GOALS, PREFERABLY MEMORY CONSOLIDATION: FINDING EPISODES WHICH SUPPORT / CONTRADICT LTM ITEMS, LINKING EPISODES, PROMOTING USEFUL MEMORIES]"}]
        elif post_task_mode:
            base_temporary_message = [{"role": "user", "content": "Step " + get_current_time() + ": [NO NEW USER INPUT. CONTINUE AUTONOMOUS WORK. DO NOT REPEAT THE PREVIOUS RESPONSE. ONLY USE send FOR GENUINELY NEW INFORMATION OR WHEN USER INPUT IS NEEDED.]"}]
        else:
            base_temporary_message = [{"role": "user", "content": "Step " + get_current_time() + ": [NO ADDITIONAL USER INPUT. CONTINUE THE CURRENT USER TASK.]"}]
        history_checkpoint = len(experience) #as we want not to loose user input even when exception
        if channel_errors:
            error_message = "\n".join(dict.fromkeys(channel_errors))
            tui.error("CHANNEL !", error_message)
            base_temporary_message += [{"role": "user", "content": error_message}]
            channel_errors.clear()
        retry_message, answers_without_tool_call = None, 0
        while True:
            temporary_message = list(base_temporary_message)
            if retry_message:
                temporary_message += retry_message
            INOPS, omitted_tools, tool_load_error = load_tools()
            if tool_load_error:
                tui.error("TOOL !", tool_load_error)
                temporary_message += [{"role": "user", "content": tool_load_error}]
            if omitted_tools > 0:
                tui.warning("WARN", f"{omitted_tools} tools excluded (MAX_TOOLS={MAX_TOOLS})")
                temporary_message += [{"role": "user", "content": f"[TOOL LIMIT REACHED: {omitted_tools} tools are currently omitted. Consolidate or remove tools if they are needed.]"}]
            TOOLS = native_tools(INOPS)
            TRANSFORMATIONS, active_transformations, omitted_transformations = load_transformation_descriptions()
            if omitted_transformations > 0:
                tui.warning("XFORM !", f"{omitted_transformations} transformations excluded (MAX_CONTEXT_TRANSFORMATIONS={MAX_CONTEXT_TRANSFORMATIONS})")
                temporary_message += [{"role": "user", "content": f"[CONTEXT TRANSFORMATION LIMIT REACHED: {omitted_transformations} transformations are omitted and will not execute. Consolidate or remove transformations if they are needed.]"}]
            MEMORY, diff = load_memory()
            if diff > 0:
                tui.warning("MEMORY !", f"Capacity exceeded by {diff} characters")
                temporary_message += [{"role": "user", "content": f"[MEMORY FOLDER TOTAL CHARACTER CAPACITY BY FILES NOT BEGINNING WITH _ EXCEEDED BY {diff} CHARS. FIX THIS FIRST.]"}]
            request_messages = [{"role": "system", "content": "prompt.txt:\n" + open("prompt.txt", encoding="utf-8", errors="replace").read().strip() + "\n\n./channels/:\n" + load_channel_names() + "\n\n./transformations/:\n" + TRANSFORMATIONS + "\n\n" + MEMORY}] + experience + temporary_message
            request_messages, request_tools, transformation_error = apply_transformation(request_messages, TOOLS, active_transformations)
            if transformation_error:
                tui.error("XFORM !", transformation_error)
                request_messages += [{"role": "user", "content": transformation_error}]
            tui.llm_start()
            started = time.monotonic()
            response, used_model = utils.chat_completion(client, messages=request_messages, tools=request_tools)
            if used_model != utils.MODEL:
                tui.warning("BACKUP !", f"{utils.MODEL} refused; used LLM_BACKUP_MODEL {used_model}")
            tui.llm_complete(time.monotonic() - started, response)
            message = response.choices[0].message
            if message.content:
                message.content += "\n[NOT DELIVERED TO ANY CHANNEL. IF THIS WAS INTENDED AS COMMUNICATION, USE send.]"
            if message.tool_calls:
                message.tool_calls = message.tool_calls[:MAX_TOOL_CALLS]
                break
            utils.release_attempt()  # an answer without a tool call is used up here: the next call asks for one
            answers_without_tool_call += 1
            if answers_without_tool_call >= MAX_ANSWERS_WITHOUT_TOOL_CALL:
                raise RuntimeError(f"the model returned no tool call {answers_without_tool_call} times in a row")
            if response.choices[0].finish_reason == "length":
                tui.retry("Output token limit reached without a tool call")
                retry_message = [{"role": "user", "content": "[OUTPUT TOKEN LIMIT REACHED. CALL THE REQUIRED TOOL CONCISELY.]"}]
            else:
                tui.retry("No tool call returned; requesting one")
                retry_message = [{"role": "user", "content": f"[YOUR PREVIOUS RESPONSE CONTAINED NO TOOL CALL AND WAS NOT DELIVERED. CALL AT LEAST ONE TOOL NOW. IF YOU INTENDED THIS CONTENT AS COMMUNICATION, USE send: {message.content!r}]"}]
        # The marks in utils.TOOL_PROGRESS_FILE say which calls of this answer started and finished. After a
        # restart the same answer is read from the chain again, and a call that finished is not run again.
        request_deploy_id = utils.stored_request(client)[0]
        tool_progress = utils.load_tool_progress(request_deploy_id)
        # If Iter stopped after saving this step and before releasing its attempt, the history already ends
        # with this answer and with the result of every call, exactly as the marks hold them.
        saved_before_stop = (len(tool_progress) == len(message.tool_calls)
                             and [(saved.get("tool_call_id"), saved.get("content")) for saved in experience[-len(tool_progress):]]
                             == [(call.id, mark.get("content")) for call, mark in zip(message.tool_calls, tool_progress)])
        if not saved_before_stop:
            experience += [{key: value for key, value in message.model_dump(exclude_none=True).items() if KEEP_REASONING_IN_EPISODE or key not in ("reasoning", "reasoning_details", "reasoning_content")}]
        for call_number, tool_call in enumerate([] if saved_before_stop else message.tool_calls):
            tool_name = tool_call.function.name
            failed = False
            mark = tool_progress[call_number] if call_number < len(tool_progress) else None
            if mark and mark["state"] == "started" and not utils.repeat_safe(tool_name, INOPS.get(tool_name, ("",))[0]):
                # Iter stopped while this call was running. Whether it took effect is not known here.
                if wait_for_tool_call_statement(request_deploy_id, call_number, mark, tool_name) == "ran":
                    mark = {"state": "finished", "tool": tool_name, "failed": True, "content": "Step " + get_current_time() + ": [OUTCOME NOT OBSERVED: Iter stopped while this call was running and did not see its result. The owner states that it ran.]"}
                elif utils.tool_revision(INOPS.get(tool_name, ("",))[0]) != mark["revision"]:
                    # The owner stated that the call did not run. It is run again only with the code it
                    # started with: the tool's file may have been rewritten since, by an earlier call too.
                    mark = {"state": "finished", "tool": tool_name, "failed": True, "content": "Step " + get_current_time() + ": [NOT RUN: Iter stopped while this call was running, the owner states that it did not run, and the tool's file has changed since the call started. Call the tool again if its effect is still wanted.]"}
                if mark["state"] == "finished":
                    tool_progress[call_number] = mark
                    utils.save_tool_progress(request_deploy_id, tool_progress)
            if mark and mark["state"] == "finished":
                experience += [{"role": "tool", "tool_call_id": tool_call.id, "content": mark["content"]}]
                tui.tool_call(tool_name, "(not run again after the restart)", mark["content"], bool(mark.get("failed")))
                continue
            tool_progress[call_number:] = [{"state": "started", "tool": tool_name, "start": os.urandom(8).hex(),
                                            "arguments": tool_call.function.arguments,
                                            "revision": utils.tool_revision(INOPS.get(tool_name, ("",))[0])}]
            utils.save_tool_progress(request_deploy_id, tool_progress)
            try:
                tool_arguments = json.loads(tool_call.function.arguments)
            except json.JSONDecodeError as error:
                tool_arguments = tool_call.function.arguments
                ret = f"Invalid tool arguments from model: {error}"
                failed = True
            else:
                try: #unless tool unknown/args formatting issue, we use the tool's INOPS function return value:
                    if tool_name not in INOPS:
                        ret = f"Unknown tool: {tool_name!r}"
                        failed = True
                    elif not isinstance(tool_arguments, dict):
                        ret = "Tool arguments must be a JSON object"
                        failed = True
                    else:
                        result = invoke_dynamic(INOPS[tool_name][0], "run", **tool_arguments)
                        failed = not result["ok"]
                        ret = result["result"] if result["ok"] else f"Tool execution failed: {result['error']}"
                except Exception as error:
                    ret = f"Tool execution failed: {type(error).__name__}: {error}"
                    failed = True
            ret = str(ret)
            if len(ret) > MAX_TOOL_OUTPUT_CHARS:
                ret = ret[:MAX_TOOL_OUTPUT_CHARS] + " [TRUNCATED]"
            content = "Step " + get_current_time() + ": " + ret
            tool_progress[call_number] = {"state": "finished", "tool": tool_name, "failed": failed, "content": content}
            utils.save_tool_progress(request_deploy_id, tool_progress)
            experience += [{"role": "tool", "tool_call_id": tool_call.id, "content": content}]
            tui.tool_call(tool_name, tool_arguments, ret, failed)
        history_checkpoint = len(experience) #tool calls succeeded, even on later exception we won't unroll them
        save_experience(experience)
        utils.release_attempt()  # only now: a stop before the save reads the same answer from the chain again
        loop_state_unsaved = True  # from here the loop state in memory is ahead of the file until the save below
        autonomous_steps = 0 if user_task else autonomous_steps + 1
        # nop ends the present task only if a nop call of this answer returned without an error. A nop whose
        # arguments were invalid, or that failed, has told the model so in its result and ends nothing (found
        # by Codex in a comparison with another implementation of this loop). The marks hold every call of
        # the answer, also when the step was completed before a restart.
        # A mark written by a revision before this rule has no "failed" field. It does not show that the
        # call succeeded, so it ends nothing: the task is kept (found by Codex in review).
        called_nop = any(mark["tool"] == "nop" and mark["state"] == "finished" and mark.get("failed") is False
                         for mark in tool_progress)
        pause = called_nop or post_task_mode or autonomous_steps >= MAX_FAST_STEPS
        if called_nop:
            new_burst, autonomous_steps = True, 0
        elif pause:
            # Self-chosen work (no user task since the last nop) pauses after every step. Work on a user task
            # pauses only after MAX_FAST_STEPS steps without new input.
            autonomous_steps = 0
        automatic_supersedes = 0
        # Saved before the pause, which can last SLOW_STEP_DELAY seconds. A loop stopped during the pause and
        # started again must know that this step is complete: after nop the user's task has ended, and the
        # step's one automatic supersede is available again (found by Codex in review).
        save_loop_state()
        loop_state_unsaved = False
        # Messages received during a hold inside this step are already in pending_event_append, saved, and
        # their senders have been told so. The pause must not replace them: before, it assigned the result of
        # the wait to the whole pair, and a message acknowledged during a tool hold was overwritten and never
        # reached the history (found by Codex with an offline probe). With input already waiting there is
        # nothing to wait for, as when a message arrives during the wait. Otherwise what arrives during the
        # wait is added after what is there, and the user-task flag is kept if either had it.
        if pause and not pending_event_append[0]:
            events, user_task_during_wait = slow_wait_for_input(experience, channel_errors)
            loop_state_unsaved = True  # what arrived during the wait is in memory only until the save below
            pending_event_append = (pending_event_append[0] + events, pending_event_append[1] or user_task_during_wait)
            save_loop_state()
            loop_state_unsaved = False
        consecutive_errors = 0
    except KeyboardInterrupt:
        tui.stopped()
        break
    except utils.UnresolvedAttempt as error:
        tui.failure(f"{type(error).__name__}: {error}")
        experience = experience[:history_checkpoint]
        try:
            wait_for_supersede()
        except KeyboardInterrupt:
            tui.stopped()
            break
    except Exception as error:
        tui.failure(f"{type(error).__name__}: {error}")
        experience = experience[:history_checkpoint]
        # each failure in a row doubles the wait, up to SLOW_STEP_DELAY, so a lasting fault (wrong key, no credit,
        # provider refusing the request) is not retried back to back
        consecutive_errors += 1
        time.sleep(min(ERROR_RECOVERY_TIME * 2 ** (consecutive_errors - 1), max(ERROR_RECOVERY_TIME, SLOW_STEP_DELAY)))
