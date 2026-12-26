#!/bin/sh
# Stores one record signed with the owner's key (shard/create-owner-key.sh).
# Used by shard/supersede.sh and shard/resolve-tool-call.sh; see those.
#
# Three containers run one after the other, each as your own user so that the
# key file needs no wider permissions. Only the second one is given the key,
# and it has no network. The first and the third have a network and are not
# given the key. Run again with the same arguments, it sends the record that
# was signed the first time and signs nothing new.
set -e
cd "$(dirname "$0")/upstream/docker"
keys="${IF_KEYS_DIR:-$(cd ../../../.. && pwd)/learning_mcp/iterfly-keys}"
owner="${IF_OWNER_KEY_DIR:-$HOME/.config/iterfly}"
[ -s "$owner/owner.private.key" ] || { echo "No owner key in $owner. Create it with shard/create-owner-key.sh" >&2; exit 1; }
mkdir -p "$owner/records"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
run="docker run --rm -u $(id -u):$(id -g) --entrypoint python"
# 1. Check the request and fetch what signing needs from the node.
$run --network host -v "$work:/work" if-bridge -m chain_llm.owner_record prepare \
    --node-grpc-address 127.0.0.1:40421 --iter-public-key "$(cat "$keys/iter.public.key")" \
    --parameters /work/parameters.json "$@"
# 2. Sign, with no network. The signed record is kept in $owner/records.
$run --network none -v "$work:/work:ro" -v "$owner/owner.private.key:/run/owner.private.key:ro" \
    -v "$owner/records:/saved" if-bridge -m chain_llm.owner_record sign \
    --signing-key-file /run/owner.private.key --parameters /work/parameters.json --saved-dir /saved "$@"
# 3. Send the signed record and wait until it is finalized.
$run --network host -v "$owner/records:/saved:ro" if-bridge -m chain_llm.owner_record send \
    --node-grpc-address 127.0.0.1:40421 --saved-dir /saved "$@"
