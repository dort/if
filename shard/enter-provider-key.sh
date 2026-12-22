#!/bin/sh
# Gives the provider API key to the running bridge container.
#
# Run this in your own terminal. It reads the key from the keyboard without
# showing it and writes it to a memory-backed directory inside the bridge
# container. The key is not written to any file on this machine, is not placed
# in an environment variable, and does not appear in the shell history.
#
# The key is lost whenever the bridge container stops or restarts. Run this
# script again after that.

set -e

if [ -t 0 ]; then
    printf 'Paste the provider API key and press Enter (it will not be shown): ' >&2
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
