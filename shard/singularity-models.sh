#!/bin/sh
# Lists the models a Singularity Compute API key can call.
#
# Run this in your own terminal. It does not touch the bridge, iter or the
# shard. It reads the key from the keyboard without showing it and passes it on
# standard input to a container that is started for this one question, has no
# connection to the shard, asks https://llm.a.singularitycompute.com/v1/models
# and is removed when it has answered. The key is not written to any file, is
# not placed in an environment variable or on a command line, and does not
# appear in the shell history. Only what the provider says about its models is
# printed.

set -e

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

key = sys.stdin.read().strip()
request = urllib.request.Request("https://llm.a.singularitycompute.com/v1/models",
                                 headers={"Authorization": "Bearer " + key})
try:
    with urllib.request.urlopen(request, timeout=30) as reply:
        answer = json.load(reply)
except urllib.error.HTTPError as error:
    # Only the status: what a provider puts in an error body is not known in advance.
    sys.exit(f"The provider answered HTTP {error.code}.")
models = answer.get("data", answer) if isinstance(answer, dict) else answer
if not isinstance(models, list):
    sys.exit("The provider answered, but not with a list of models. Nothing can be concluded from this.")
shown_count = 0
for model in models:
    # Only the model name and a few plain fields, not whatever else the entry holds.
    if isinstance(model, dict) and isinstance(model.get("id"), str):
        shown = {name: model[name] for name in ("owned_by", "context_length", "context_size", "max_tokens")
                 if isinstance(model.get(name), (str, int))}
        print(model["id"], json.dumps(shown) if shown else "")
        shown_count += 1
    elif isinstance(model, str):
        print(model)
        shown_count += 1
if not shown_count:
    sys.exit("The provider answered with a list that holds no model names. Nothing can be concluded from this.")
print(f"{shown_count} models", file=sys.stderr)
'
unset key
