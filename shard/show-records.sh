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
# iter signs with row 2 of keys.txt ("public key,private key,address"); the bridge with the validator4 key.
exec docker run --rm --network host --entrypoint python if-bridge -m chain_llm.show_records \
    --iter-public-key "$(sed -n '2p' resources/keys.txt | cut -d, -f1)" \
    --bridge-public-key "$(sed -n 's/^VALIDATOR4_PUBLIC_KEY=//p' .env)" \
    --start-height "$height" "$@"
