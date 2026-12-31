#!/bin/sh
# Lists the models a Singularity Compute API key can call.
#
# Run this in your own terminal. It does not touch the bridge, iter or the
# shard. It reads the key from the keyboard without showing it and passes it on
# standard input to a container that is started for this one question, has no
# connection to the shard, asks https://inference.asicloud.cudos.org/v1/models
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
request = urllib.request.Request("https://inference.asicloud.cudos.org/v1/models",
                                 headers={"Authorization": "Bearer " + key})
try:
    with urllib.request.urlopen(request, timeout=30) as reply:
        answer = json.load(reply)
except urllib.error.HTTPError as error:
    text = error.read()[:400].decode("utf-8", "replace")
    sys.exit(f"The provider answered HTTP {error.code}: {text}")
models = answer.get("data", answer) if isinstance(answer, dict) else answer
if not isinstance(models, list):
    sys.exit("Unexpected answer: " + json.dumps(answer)[:600])
for model in models:
    if not isinstance(model, dict):
        print(model)
        continue
    rest = {name: value for name, value in model.items() if name not in ("id", "object") and value not in (None, "", [], {})}
    print(model.get("id"), json.dumps(rest, ensure_ascii=False) if rest else "")
print(f"{len(models)} models", file=sys.stderr)
'
unset key
