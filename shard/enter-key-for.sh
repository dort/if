#!/bin/sh
# Gives one provider's API key to the running bridge container.
#
#   shard/enter-key-for.sh novita
#   shard/enter-key-for.sh singularity
#
# Run this in your own terminal, after "shard/use-provider.sh NAME". It refuses
# to read a key unless the running bridge was started to call that provider, so
# a key cannot be sent to another provider. It reads the key from the keyboard
# without showing it and writes it to a memory-backed directory inside the
# bridge container. The key is not written to any file on this machine, is not
# placed in an environment variable, and does not appear in the shell history.
#
# The key is lost whenever the bridge container stops or restarts. Run this
# script again after that.

set -e
. "$(dirname "$0")/providers.sh"

expected=$(provider_url "$1")
[ -n "$expected" ] || { echo "Usage: shard/enter-key-for.sh openrouter|novita|singularity" >&2; exit 1; }
# The check and the write below use one container, named by its ID, so that a
# bridge started in between under the same name cannot receive the key.
bridge=$(docker inspect --format '{{.Id}}' rnode.bridge)
url=$(docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' "$bridge" | sed -n 's/^--provider-url=//p')
if [ "$url" != "$expected" ]; then
    echo "The running bridge sends its key to: ${url:-(could not be read)}" >&2
    echo "That is not $expected. Run shard/use-provider.sh $1 first. No key was read." >&2
    exit 1
fi
echo "The bridge will send this key to: $url" >&2

if [ -t 0 ]; then
    printf 'Paste the %s API key and press Enter (it will not be shown): ' "$1" >&2
    stty -echo
    trap 'stty echo' EXIT
fi
IFS= read -r key || true
if [ -t 0 ]; then
    stty echo
    echo >&2
fi
[ -n "$key" ] || { echo "No key entered." >&2; exit 1; }

printf '%s' "$key" | docker exec -i "$bridge" sh -c 'umask 077 && cat > /run/provider-key/key'
unset key
echo "Key written to the bridge container." >&2
