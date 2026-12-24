#!/bin/sh
# Prints the conversations between iter and the model as readable text, from
# the records on the shard since the bridge was first started, read from the
# read-only observer. It runs chain_llm.transcript in the bridge image.
#
# Usage:
#   shard/show-transcript.sh                 every session, long texts shortened
#   shard/show-transcript.sh --session ID    one iter session only
#   shard/show-transcript.sh --full          nothing shortened
#   shard/show-transcript.sh --reasoning     also the model's reasoning
#   shard/show-transcript.sh --system        also the system prompt
#
# For a file of exported records no container is needed:
#   python3 -m chain_llm.transcript --export-file FILE     (from the repository root)
set -e
cd "$(dirname "$0")/upstream/docker"
height=$(sed -n 's/^BRIDGE_START_HEIGHT=//p' .env)
[ -n "$height" ] || { echo "The bridge has not been started on this chain yet: shard/up.sh bridge" >&2; exit 1; }
# The image must hold the current chain_llm. Building it does not touch the running bridge.
docker build -q -f ../../../chain_llm/Dockerfile -t if-bridge ../../.. >/dev/null
keys="${IF_KEYS_DIR:-$(cd ../../../.. && pwd)/learning_mcp/iterfly-keys}"
exec docker run --rm --network host --entrypoint python if-bridge -m chain_llm.transcript \
    --iter-public-key "$(cat "$keys/iter.public.key")" \
    --bridge-public-key "$(cat "$keys/bridge.public.key")" \
    --start-height "$height" "$@"
