"""Print the conversations between iter and the model as readable text.

The source is the request and response records: read from the observer, or
from a file of exported records (one JSON object per line with the fields
"deploy_id", "signer" ("iter" or "bridge") and "record").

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
import difflib
import json

SHORTENED_CHARACTERS = 1500


def from_observer(arguments):
    from chain_llm import records  # needs the node client; reading an export file does not
    observer = records.connect(arguments.observer_grpc_address)
    signers = {arguments.iter_public_key: "iter", arguments.bridge_public_key: "bridge"}
    found = records.FinalizedRecords(observer, list(signers), arguments.start_height).poll()
    return [(deploy_id, signers[signer], record) for deploy_id, signer, record in found]


def from_export(path):
    with open(path, encoding="utf-8") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    return [(row["deploy_id"], row["signer"], row["record"]) for row in rows]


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
    tail. The two lists are aligned on their longest common subsequence: a message kept across a
    trim is carried over wherever it now stands. Each new message comes with a flag that is true
    when an equal message is also in view in either list, because the alignment then cannot tell
    which of the equal ones is the new one."""
    def key(message):
        return json.dumps(message, sort_keys=True)
    before, now = [key(message) for message in previous], [key(message) for message in current]
    carried = set()
    for block in difflib.SequenceMatcher(None, before, now, autojunk=False).get_matching_blocks():
        carried.update(range(block.b, block.b + block.size))
    new = [(message, before.count(now[index]) + now.count(now[index]) > 1)
           for index, message in enumerate(current) if index not in carried]
    return new, len(previous) - len(carried)


def spoken(message):
    """What of an assistant message identifies it as one answer: its text and the tools it calls."""
    return json.dumps([message.get("content") or "", message.get("tool_calls") or []], sort_keys=True)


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


def print_session(session, attempts, arguments):
    print(f"\n{'=' * 78}\nSession {session}\n{'=' * 78}")
    previous, system, cost, answered = [], None, 0.0, set()
    for attempt in sorted(attempts):
        request_id, request, answers = attempts[attempt]
        print(f"\n--- attempt {attempt} · request {request_id[:16]}")
        try:
            body = json.loads(base64.b64decode(request["body"]))
            messages = body.get("messages", [])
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
            if doubtful:
                print("  [the next message is equal to another message in view; which of them is new cannot be told]")
            if message.get("role") == "user":
                print(entry("  to the model", shown(text_of(message.get("content")), arguments.full)))
            elif message.get("role") == "tool":
                print(entry("  tool result", shown(text_of(message.get("content")), arguments.full)))
            elif message.get("role") == "assistant" and spoken(message) not in answered:
                print("  [an answer of the model that is in this request but was not seen in any response record:]")
                print_answer(message, arguments)
        previous = messages
        if not answers:
            print("  [no response record]")
        for response_id, response in answers:
            raw = base64.b64decode(response.get("body", ""))
            if response.get("outcome") != "answered" or response.get("status") != 200:
                print(f"  [response {response_id[:16]}: outcome {response.get('outcome')}, HTTP {response.get('status')}] "
                      + shown(raw.decode("utf-8", "replace"), arguments.full))
                continue
            try:
                completion = json.loads(raw)
                message = completion["choices"][0]["message"]
            except (ValueError, LookupError, TypeError):
                print(f"  [response {response_id[:16]} is not a chat completion] " + shown(raw.decode("utf-8", "replace"), arguments.full))
                continue
            usage = completion.get("usage") or {}
            cost += usage.get("cost") or 0
            print(f"  (response {response_id[:16]} · {completion.get('model')} via {completion.get('provider')} · "
                  f"{usage.get('prompt_tokens')} tokens in, {usage.get('completion_tokens')} out)")
            answered.add(spoken(message))
            print_answer(message, arguments)
    print(f"\n{len(attempts)} attempts in this session; cost reported by the provider: ${cost:.6f}")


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

    found = from_export(arguments.export_file) if arguments.export_file else from_observer(arguments)
    answers = {}  # request deploy ID -> [(response deploy ID, record)]
    for deploy_id, signer, record in found:
        if signer == "bridge" and record.get("kind") == "response":
            answers.setdefault(record.get("request"), []).append((deploy_id, record))
    sessions = {}  # session -> {attempt: (request deploy ID, record, responses)}, in the order sessions first appear
    for deploy_id, signer, record in found:
        if signer == "iter" and record.get("kind") == "request" and arguments.session in (None, record.get("session")):
            sessions.setdefault(record.get("session"), {})[record.get("attempt")] = (deploy_id, record, answers.get(deploy_id, []))
    for session, attempts in sessions.items():
        print_session(session, attempts, arguments)
    if not sessions:
        print("no request records found")


if __name__ == "__main__":
    main()
