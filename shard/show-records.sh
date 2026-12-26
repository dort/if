#!/bin/sh
# Lists the model calls recorded on the shard since the bridge was first
# started, read from the read-only observer. It runs chain_llm.show_records in
# the bridge image, so no Python environment is needed on this machine.
#
# Usage:
#   shard/show-records.sh                  one line per call
#   shard/show-records.sh --bodies         also the full request and response bodies
#   shard/show-records.sh --session ID     one iter session only
set -e
cd "$(dirname "$0")/upstream/docker"
height=$(sed -n 's/^BRIDGE_START_HEIGHT=//p' .env)
[ -n "$height" ] || { echo "The bridge has not been started on this chain yet: shard/up.sh bridge" >&2; exit 1; }
# The public keys of iter and the bridge, from the key directory that up.sh uses.
keys="${IF_KEYS_DIR:-$(cd ../../../.. && pwd)/learning_mcp/iterfly-keys}"
exec docker run --rm --network host --entrypoint python if-bridge -m chain_llm.show_records \
    --iter-public-key "$(cat "$keys/iter.public.key")" \
    --bridge-public-key "$(cat "$keys/bridge.public.key")" \
    --owner-public-key "$(cat "${IF_OWNER_KEY_DIR:-$HOME/.config/iterfly}/owner.public.key")" \
    --start-height "$height" "$@"
