#!/bin/sh
# The owner's command to end the hold on a model request whose outcome on
# chain is "unknown" or "rejected".
#
# After such an outcome iter makes no further model call, and the bridge sends
# no later request of iter's to the provider: the provider may have been paid
# for the request, and asking again may pay a second time. For work on a
# user's task iter ends the hold once by itself. In every other case it waits
# for this command.
#
# The command stores a supersede record on chain that names the request and
# is signed with the owner's key (shard/create-owner-key.sh). iter and the
# bridge read it there. Run again for the same request, it sends the same
# signed record and signs nothing new.
#
# Usage:
#   shard/supersede.sh REQUEST
# REQUEST is the full deploy ID of the request. iter's notice and the bridge's
# log (docker logs rnode.bridge) print this command with the ID filled in.
set -e
[ -n "$1" ] || { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 1; }
cd "$(dirname "$0")/upstream/docker"
keys="${IF_KEYS_DIR:-$(cd ../../../.. && pwd)/learning_mcp/iterfly-keys}"
owner="${IF_OWNER_KEY_DIR:-$HOME/.config/iterfly}"
[ -s "$owner/owner.private.key" ] || { echo "No owner key in $owner. Create it with shard/create-owner-key.sh" >&2; exit 1; }
# Run as your own user, so that the key file needs no wider permissions.
exec docker run --rm --network host -u "$(id -u):$(id -g)" -v "$owner:/run/owner" \
    --entrypoint python if-bridge -m chain_llm.supersede \
    --node-grpc-address 127.0.0.1:40421 \
    --signing-key-file /run/owner/owner.private.key \
    --iter-public-key "$(cat "$keys/iter.public.key")" \
    --saved-dir /run/owner/supersedes "$1"
