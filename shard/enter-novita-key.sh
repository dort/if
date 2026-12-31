#!/bin/sh
# Gives the Novita API key to the running bridge container.
#
# Run this in your own terminal, after "shard/use-provider.sh novita". It
# refuses to do anything unless the running bridge was started to call Novita,
# so a Novita key cannot be sent to another provider. It reads the key from the
# keyboard without showing it and writes it to a memory-backed directory inside
# the bridge container. The key is not written to any file on this machine, is
# not placed in an environment variable, and does not appear in the shell
# history.
#
# The key is lost whenever the bridge container stops or restarts. Run this
# script again after that.

set -e

novita=https://api.novita.ai/openai/v1/chat/completions
url=$(docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' rnode.bridge | sed -n 's/^--provider-url=//p')
if [ "$url" != "$novita" ]; then
    echo "The running bridge sends its key to: ${url:-(could not be read)}" >&2
    echo "That is not $novita. Run shard/use-provider.sh novita first. No key was read." >&2
    exit 1
fi
echo "The bridge will send this key to: $url" >&2

if [ -t 0 ]; then
    printf 'Paste the Novita API key and press Enter (it will not be shown): ' >&2
    stty -echo
    trap 'stty echo' EXIT
fi
IFS= read -r key
if [ -t 0 ]; then
    stty echo
    echo >&2
fi
[ -n "$key" ] || { echo "No key entered." >&2; exit 1; }

printf '%s' "$key" | docker exec -i rnode.bridge sh -c 'umask 077 && cat > /run/provider-key/key'
unset key
echo "Key written to the bridge container." >&2
