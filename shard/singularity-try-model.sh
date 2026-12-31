#!/bin/sh
# Sends one harmless request, shaped like iter's, to one Singularity Compute
# model, and says whether the answer is one iter could use.
#
#   shard/singularity-try-model.sh                 tries the default model
#   shard/singularity-try-model.sh MODEL           tries MODEL
#   (the models: shard/use-provider.sh --models singularity)
#
# Run this in your own terminal before switching iter to a model. It does not
# touch the bridge, iter or the shard. It reads the key from the keyboard
# without showing it and passes it on standard input to a container that is
# started for this one request, has no connection to the shard and is removed
# when it has answered. The key is not written to a file by this script, is not
# placed in an environment variable or on a command line, and does not appear
# in the shell history.
#
# The request has the fields iter sends: a tool, a tool call required in the
# answer, thinking switched on, the answer length that use-provider.sh would
# set for the model, no streaming. Its text is a fixed sentence asking for a
# call of the one tool, "nop", which does nothing. It is sent once and never
# repeated. Printed are the HTTP status, how the answer ended, whether it holds
# a usable call of "nop", where the model put its reasoning, and the token
# counts. For an error, the status and a few named fields of the provider's
# error (type, code, param, message), each cut short, are printed, since they
# name a rejected field. One small request cannot show how the model handles
# iter's long history; it shows only that the request form is accepted.

set -e
cd "$(dirname "$0")"
. ./providers.sh

model=${1:-$(provider_model singularity)}
max_tokens=$(model_max_tokens singularity "$model")
[ -n "$max_tokens" ] || { echo "Singularity Compute does not list the model $model. See: shard/use-provider.sh --models singularity" >&2; exit 1; }
url=$(provider_url singularity)
echo "One request to $url" >&2
echo "model $model, answer up to $max_tokens tokens" >&2

if [ -t 0 ]; then
    printf 'Paste the Singularity Compute API key and press Enter (it will not be shown): ' >&2
    stty -echo
    trap 'stty echo' EXIT
fi
IFS= read -r key || true
if [ -t 0 ]; then
    stty echo
    echo >&2
fi
[ -n "$key" ] || { echo "No key entered." >&2; exit 1; }

printf '%s' "$key" | docker run --rm -i --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --entrypoint python if-bridge -c '
import json, sys, urllib.error, urllib.request

url, model, max_tokens = sys.argv[1], sys.argv[2], int(sys.argv[3])
key = sys.stdin.read().strip()
body = {
    "model": model,
    "messages": [
        {"role": "system", "content": "You are being tested. Answer only by calling a tool."},
        {"role": "user", "content": "Call the tool named nop once, with the reason set to the word test."},
    ],
    "tools": [{"type": "function", "function": {
        "name": "nop", "description": "Does nothing.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}}],
    "tool_choice": "required",
    "enable_thinking": True,
    "max_tokens": max_tokens,
    "stream": False,
}
request = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(request, timeout=600) as reply:
        status, answer = reply.status, json.load(reply)
except urllib.error.HTTPError as error:
    print(f"HTTP {error.code}. Not usable as sent.")
    try:
        problem = json.load(error)
        problem = problem.get("error", problem) if isinstance(problem, dict) else {}
    except ValueError:
        problem = {}
    # A few named fields, each cut short: enough to see which request field was refused.
    for name in ("type", "code", "param", "message"):
        value = problem.get(name) if isinstance(problem, dict) else None
        if isinstance(value, (str, int)):
            print(f"  {name}:", "".join(c for c in str(value)[:200] if c.isprintable()))
    print("RESULT: iter could NOT use this answer.")
    sys.exit(1)
except OSError as error:
    sys.exit(f"No answer: {type(error).__name__}")

print(f"HTTP {status}")
choices = answer.get("choices") if isinstance(answer, dict) else None
if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
    print("The answer has no choices in the expected form.")
    print("RESULT: iter could NOT use this answer.")
    sys.exit(1)
choice = choices[0]
message = choice.get("message") or {}
finish = choice.get("finish_reason")
print("ended with:", finish)
print("model named in the answer:", answer.get("model"))
calls = message.get("tool_calls") or []
exact = False
if len(calls) == 1 and isinstance(calls[0], dict):
    function = calls[0].get("function") or {}
    try:
        arguments = json.loads(function.get("arguments") or "")
    except ValueError:
        arguments = None
    exact = bool(calls[0].get("id")) and function.get("name") == "nop" and arguments == {"reason": "test"}
print("tool calls:", len(calls), "- one call of nop with an ID and the reason asked for" if exact else "- NOT exactly the one call asked for")
where = [name for name in ("reasoning_content", "reasoning", "reasoning_details") if message.get(name)]
if isinstance(message.get("content"), str) and "<think>" in message["content"]:
    where.append("inside content, in <think> tags")
print("reasoning returned in:", ", ".join(where) or "nowhere")
usage = answer.get("usage") or {}
print("tokens:", {name: usage[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens") if isinstance(usage.get(name), int)})
# One test decides both the last line and the exit status. iter itself refuses an answer
# that ended with no finish reason or with "error".
usable = status == 200 and finish not in (None, "error") and exact
print("RESULT:", "iter could use this answer." if usable else "iter could NOT use this answer.")
sys.exit(0 if usable else 1)
' "$url" "$model" "$max_tokens"
unset key
