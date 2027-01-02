"""Print the conversations between iter and the model as readable text.

The source is a raw export of the request and response records
(chain_llm.export_records): a saved one, or one made now from the observer.
Either way it is a whole export from one complete read, or no transcript is
printed (exit status 2). Each request and response is printed with the height
of its block and the time the node gives for that block.

Every request carries iter's whole history, so most of a request repeats the
one before it. For each attempt this prints only what is new: the messages
that were not in the previous request of the session (user input, tool
results, iter's own notes to the model), then the model's answer (its text
and the tools it calls). The model's earlier answers are not repeated.

Iter trims old messages and rewrites some, so a request is aligned with the
previous one message by message: a message kept across a trim is not printed
again, and the number of messages that left the request is stated. Where a
new message is equal to another one in view, the output says that it cannot
tell which of them is the new one. An answer of the model that appears in a
later request without any response record showing it is printed and marked.
Two request records for one attempt are both shown and said to be one
attempt. One response record accounts for one such appearance; iter's own changes to
a saved answer (its nondelivery note, fewer tool calls, no reasoning) are
recognised, any other difference is not.

A printed tool call shows that the model asked for a tool. It does not show
that the tool ran or that anything was delivered.

Usage:
    python -m chain_llm.transcript --iter-public-key HEX --bridge-public-key HEX \
        [--observer-grpc-address 127.0.0.1:40451] [--start-height N] [options]
    python -m chain_llm.transcript --export-file FILE [options]

Options:
    --session ID   only this session
    --full         do not shorten long texts
    --reasoning    also print the model's reasoning
    --system       also print the system prompt whenever it changes
"""
import argparse
import base64
import datetime
import json
import sys
import time

from chain_llm import export_records
from chain_llm.identity import attempt_identity

SHORTENED_CHARACTERS = 1500
REASONING_FIELDS = ("reasoning", "reasoning_content", "reasoning_details")
# What iter appends to the model's text before saving an answer in its history (iter/iter.py).
NOT_DELIVERED_NOTE = "\n[NOT DELIVERED TO ANY CHANNEL. IF THIS WAS INTENDED AS COMMUNICATION, USE send.]"


READS_FROM_NODE = 5


def from_observer(arguments):
    """The rows and closing line of an export made now from the observer: one complete read, or nothing."""
    from chain_llm import records  # needs the node client; reading an export file does not
    observer = records.connect(arguments.observer_grpc_address)
    signers = {arguments.iter_public_key: "iter", arguments.bridge_public_key: "bridge"}
    for attempt in range(READS_FROM_NODE):
        try:
            return export_records.read(export_records.export(observer, signers, arguments.start_height))
        except export_records.Incomplete as problem:
            waits = str(problem)
            time.sleep(6 if attempt + 1 < READS_FROM_NODE else 0)
    sys.exit(stop(f"no transcript: after {READS_FROM_NODE} reads the last one still waited for: {waits}"))


def from_export(path):
    with open(path, encoding="utf-8") as file:
        text = file.read()
    try:
        return export_records.read(text)
    except ValueError as problem:
        sys.exit(stop(f"no transcript: {path} is {problem}"))


def stop(message):
    print(message, file=sys.stderr)
    return 2


def placed(row):
    """Where and when a record was finalized: its block's height and the time the node gives for the block."""
    moment = datetime.datetime.fromtimestamp(row["time"] / 1000, datetime.timezone.utc)
    return f"block {row['height']} · {moment:%Y-%m-%d %H:%M:%S} UTC"


def text_of(content):
    """A message's content as text. Content is a string or a list of parts (text, images)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "\n".join(part["text"] if part.get("type") == "text" else f"[{part.get('type')}]" for part in content)


def shown(text, full):
    text = text.strip()
    if full or len(text) <= SHORTENED_CHARACTERS:
        return text
    return text[:SHORTENED_CHARACTERS] + f"\n... [{len(text) - SHORTENED_CHARACTERS} more characters; use --full]"


def entry(label, text):
    lines = text.split("\n") or [""]
    return "\n".join([f"{label}: {lines[0]}"] + ["    " + line for line in lines[1:]])


def what_is_new(previous, current):
    """(new, gone): the messages of `current` that are not carried over from `previous`, and how many
    messages of `previous` are no longer there.

    Iter trims old messages and rewrites some in place, so `current` is not always `previous` plus a
    tail. The two lists are aligned on a longest common subsequence: as many messages as possible
    are carried over in their order, wherever they now stand. Each new message comes with a flag
    that is true when an equal message is also in view in either list, because the alignment then
    cannot tell which of the equal ones is the new one."""
    def key(message):
        # Iter's cleanup removes the reasoning from older answers; the answer stays the same occurrence.
        if message.get("role") == "assistant":
            message = {name: value for name, value in message.items() if name not in REASONING_FIELDS}
        return json.dumps(message, sort_keys=True)
    before, now = [key(message) for message in previous], [key(message) for message in current]
    # longest[i][j] is the length of a longest common subsequence of before[i:] and now[j:].
    longest = [[0] * (len(now) + 1) for _ in range(len(before) + 1)]
    for i in range(len(before) - 1, -1, -1):
        for j in range(len(now) - 1, -1, -1):
            longest[i][j] = (longest[i + 1][j + 1] + 1 if before[i] == now[j]
                             else max(longest[i + 1][j], longest[i][j + 1]))
    carried, i, j = set(), 0, 0
    while i < len(before) and j < len(now):
        if before[i] == now[j]:
            carried.add(j)
            i, j = i + 1, j + 1
        elif longest[i + 1][j] >= longest[i][j + 1]:
            i += 1
        else:
            j += 1
    new = [(message, before.count(now[index]) + now.count(now[index]) > 1)
           for index, message in enumerate(current) if index not in carried]
    return new, len(previous) - len(carried)


def saved_form_of(saved, answer):
    """"exact", "shortened" or None: whether `saved`, an assistant message in a request, is the form
    in which iter saves `answer`.

    Iter appends NOT_DELIVERED_NOTE to the model's text when there is text, keeps only the first
    tool calls ("shortened" when it kept fewer), and may leave out the reasoning. Any other
    difference means another message."""
    text, kept = answer.get("content") or "", saved.get("content") or ""
    calls, kept_calls = answer.get("tool_calls") or [], saved.get("tool_calls") or []
    if kept not in ((text, text + NOT_DELIVERED_NOTE) if text else (text,)):
        return None
    if kept_calls == calls:
        return "exact"
    return "shortened" if kept_calls and kept_calls == calls[:len(kept_calls)] else None


def claim(saved, unclaimed):
    """Take from `unclaimed` the response answer that `saved` is the saved form of.

    Returns None if there is none, else whether the choice was certain. An exact form is taken
    before a shortened one; a shortened form that fits several answers takes the first of them
    and is not certain."""
    forms = [(saved_form_of(saved, answer), answer) for answer in unclaimed]
    exact = [answer for form, answer in forms if form == "exact"]
    shortened = [answer for form, answer in forms if form == "shortened"]
    if not exact and not shortened:
        return None
    unclaimed.remove((exact or shortened)[0])
    return bool(exact) or len(shortened) == 1


def same_attempt(response, request):
    """Whether a response record names, in well-formed fields, the session and attempt of the request."""
    named = attempt_identity(response)
    return named is not None and named == attempt_identity(request)


def print_answer(message, arguments):
    if arguments.reasoning and message.get("reasoning"):
        print(entry("  model's reasoning", shown(message["reasoning"], arguments.full)))
    if message.get("content"):
        print(entry("  model (text, not delivered to anyone)", shown(message["content"], arguments.full)))
    for call in message.get("tool_calls") or []:
        function = call.get("function", {})
        try:
            parameters = json.loads(function.get("arguments") or "{}")
        except ValueError:
            parameters = function.get("arguments")
        if function.get("name") == "send" and isinstance(parameters, dict):
            print(entry(f"  iter says on {parameters.get('channel')}", shown(str(parameters.get("content")), arguments.full)))
        else:
            print(entry(f"  model calls {function.get('name')}", shown(json.dumps(parameters, ensure_ascii=False), arguments.full)))


def messages_of(request):
    body = json.loads(base64.b64decode(request["body"]))
    return body.get("messages", [])


def print_session(session, attempts, arguments):
    """`attempts` maps an attempt number to its request records in the order of the export:
    [(request row, [response rows])], rows as export_records.read returns them. Usually there is one."""
    print(f"\n{'=' * 78}\nSession {session}\n{'=' * 78}")
    # unclaimed: the answers of response records not yet found again in a later request. Each
    # accounts for one assistant message in the history and no more.
    previous, system, unclaimed, request_count = [], None, [], 0
    disagreeing = 0  # response records that name a request of another session or attempt
    costs = {}  # attempt -> the cost reported in each of its response records that is a completion
    responses_of = {}  # attempt -> how many response records it has, of any outcome
    response_count = 0
    for attempt in sorted(attempts):
        requests = attempts[attempt]
        request_count += len(requests)
        if len(requests) > 1:
            same = len({row["record"].get("body") for row, _ in requests}) == 1
            print(f"\n  [{len(requests)} request records for attempt {attempt}, with "
                  f"{'the same bytes' if same else 'different bytes'}: each is shown; they are one attempt, "
                  "and how many calls the provider received is not shown by these records]")
        for request_row, answers in requests:
            request_id, request = request_row["deploy_id"], request_row["record"]
            print(f"\n--- attempt {attempt} · request {request_id[:16]} · {placed(request_row)}")
            try:
                messages = messages_of(request)
            except ValueError:
                print("  [the request body is not JSON]")
                messages = []
            if messages and messages[0].get("role") == "system":
                if arguments.system and text_of(messages[0].get("content")) != system:
                    system = text_of(messages[0].get("content"))
                    print(entry("  system prompt", shown(system, arguments.full)))
                messages = messages[1:]
            new, gone = what_is_new(previous, messages)
            if gone:
                print(f"  [{gone} earlier message{' is' if gone == 1 else 's are'} no longer in this request]")
            for message, doubtful in new:
                label = {"user": "  to the model", "tool": "  tool result"}.get(message.get("role"))
                if message.get("role") == "assistant":
                    certain = claim(message, unclaimed)
                    if certain is False:
                        print("  [a saved answer in this request fits more than one response record; "
                              "it is counted as the earliest of them]")
                    if certain is not None:
                        continue
                elif label is None:
                    continue
                if doubtful:
                    print("  [the next message is equal to another message in view; which of them is new cannot be told]")
                if label:
                    print(entry(label, shown(text_of(message.get("content")), arguments.full)))
                else:
                    print("  [an answer of the model that is in this request but was not seen in any response record:]")
                    print_answer(message, arguments)
            previous = messages
            agreeing = [row for row in answers if same_attempt(row["record"], request)]
            for response_row in answers:
                if response_row not in agreeing:
                    # It names this request's deploy ID and another session or attempt. Which of the two
                    # is wrong is not known, so it is shown and is nobody's answer.
                    disagreeing += 1
                    print(f"  [response {response_row['deploy_id'][:16]} · {placed(response_row)} names this request "
                          f"but says session {response_row['record'].get('session')}, attempt "
                          f"{response_row['record'].get('attempt')}; it is not counted as an answer to any attempt]")
            answers = agreeing
            if not answers:
                print("  [no response record]")
            for response_row in answers:
                response_id, response = response_row["deploy_id"], response_row["record"]
                response_count += 1
                responses_of[attempt] = responses_of.get(attempt, 0) + 1
                raw = base64.b64decode(response.get("body", ""))
                if response.get("outcome") != "answered" or response.get("status") != 200:
                    print(f"  [response {response_id[:16]} · {placed(response_row)}: outcome {response.get('outcome')}, HTTP {response.get('status')}] "
                          + shown(raw.decode("utf-8", "replace"), arguments.full))
                    continue
                try:
                    completion = json.loads(raw)
                    message = completion["choices"][0]["message"]
                except (ValueError, LookupError, TypeError):
                    print(f"  [response {response_id[:16]} · {placed(response_row)} is not a chat completion] " + shown(raw.decode("utf-8", "replace"), arguments.full))
                    continue
                usage = completion.get("usage") or {}
                costs.setdefault(attempt, []).append(usage.get("cost") or 0)
                print(f"  (response {response_id[:16]} · {placed(response_row)} · {completion.get('model')} via {completion.get('provider')} · "
                      f"{usage.get('prompt_tokens')} tokens in, {usage.get('completion_tokens')} out)")
                unclaimed.append(message)
                print_answer(message, arguments)
    total = sum(sum(reported) for reported in costs.values())
    print(f"\n{len(attempts)} attempt{'' if len(attempts) == 1 else 's'} in this session, {request_count} request "
          f"record{'' if request_count == 1 else 's'}; cost reported in its {response_count} response "
          f"record{'' if response_count == 1 else 's'}: ${total:.6f}")
    # What follows says what the records carry. It bounds nothing about what the provider charged:
    # a call can be charged and leave no amount here, and two records can stand for one charge.
    repeated = sum(1 for count in responses_of.values() if count > 1)
    if repeated:
        least = sum(max(reported) for reported in costs.values())
        print(f"{repeated} attempt{' has' if repeated == 1 else 's have'} more than one response record. These records "
              f"do not show whether the provider was called once or more for such an attempt. Counting for "
              f"each attempt only its costliest completed response, or all of its completed responses, the "
              f"costs in these records add up to between ${least:.6f} and ${total:.6f}")
    if disagreeing:
        print(f"{disagreeing} response record{' disagrees' if disagreeing == 1 else 's disagree'} with the request "
              f"{'it names' if disagreeing == 1 else 'they name'} about the session or the attempt. "
              f"{'It is' if disagreeing == 1 else 'They are'} shown above and counted nowhere")
    without = len(attempts) - len(costs)
    if without:
        print(f"{without} attempt{' has' if without == 1 else 's have'} no completed response. A call for such an "
              f"attempt may have reached the provider and been charged, and no amount for it is in these records")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--export-file", help="read exported records from this file, not from the observer")
    parser.add_argument("--iter-public-key")
    parser.add_argument("--bridge-public-key")
    parser.add_argument("--observer-grpc-address", default="127.0.0.1:40451")
    parser.add_argument("--start-height", type=int, default=1, help="lowest block height to read")
    parser.add_argument("--session", help="show only this session")
    parser.add_argument("--full", action="store_true", help="do not shorten long texts")
    parser.add_argument("--reasoning", action="store_true", help="also print the model's reasoning")
    parser.add_argument("--system", action="store_true", help="also print the system prompt whenever it changes")
    arguments = parser.parse_args()
    if not arguments.export_file and not (arguments.iter_public_key and arguments.bridge_public_key):
        parser.error("give --export-file, or --iter-public-key and --bridge-public-key")
    if not arguments.export_file:
        if arguments.iter_public_key == arguments.bridge_public_key:
            parser.error("the two public keys must differ")
        if arguments.start_height < 0:
            parser.error("--start-height must be 0 or more")

    rows, closing = from_export(arguments.export_file) if arguments.export_file else from_observer(arguments)
    print(f"{closing['records']} record{'' if closing['records'] == 1 else 's'} from block {closing['from_height']} "
          f"to the last finalized block {closing['tip_height']} ({closing['tip_block'][:16]})")
    answers = {}  # request deploy ID -> [response rows]
    for row in rows:
        if row["signer"] == "bridge" and row["record"].get("kind") == "response":
            answers.setdefault(row["record"].get("request"), []).append(row)
    sessions = {}  # session -> {attempt: [(request row, response rows)]}, in the order sessions first appear
    known, ambiguous, malformed = set(), [], []
    for row in rows:
        record = row["record"]
        if row["signer"] != "iter" or record.get("kind") != "request":
            continue
        if row.get("ambiguous"):
            # Nothing can refer to one of several request records of a deploy: none of them is an attempt.
            ambiguous += [row["deploy_id"]] if row["deploy_id"] not in ambiguous else []
            continue
        known.add(row["deploy_id"])
        if attempt_identity(record) is None:
            # It belongs to no attempt that can be named, so it is grouped with none.
            malformed.append(row["deploy_id"])
            continue
        if arguments.session in (None, record.get("session")):
            sessions.setdefault(record.get("session"), {}).setdefault(record.get("attempt"), []).append(
                (row, answers.get(row["deploy_id"], [])))
    for session, attempts in sessions.items():
        print_session(session, attempts, arguments)
    if not sessions:
        print("no request records found")
    if ambiguous:
        print(f"\n{len(ambiguous)} deploy{'' if len(ambiguous) == 1 else 's'} stored more than one request record; "
              f"none of those records is shown as an attempt: " + ", ".join(deploy_id[:16] for deploy_id in ambiguous))
    if malformed:
        print(f"\n{len(malformed)} request record{' has' if len(malformed) == 1 else 's have'} no well-formed session "
              f"and attempt and {'is' if len(malformed) == 1 else 'are'} shown as no attempt: "
              + ", ".join(deploy_id[:16] for deploy_id in malformed))
    orphans = sum(len(responses) for request_id, responses in answers.items() if request_id not in known)
    if orphans:
        print(f"\n{orphans} response record{' names' if orphans == 1 else 's name'} a request that is not among these records")
    return 0


if __name__ == "__main__":
    sys.exit(main())
