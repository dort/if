#!/bin/sh
# Gives the Telegram bot token to the running relay container.
#
# Run this in your own terminal. It reads the token from the keyboard without
# showing it and writes it to a memory-backed directory inside the relay
# container. The token is not written to any file on this machine, is not
# placed in an environment variable, and does not appear in the shell history.
#
# The token is lost whenever the relay container stops or restarts. Run this
# script again after that.

set -e

# Show where the relay will send the token, as the running container was started.
echo "The relay will send this token to:" >&2
docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' iter-telegram | sed -n 's/^--api-url=/    /p' >&2
echo "Press Ctrl-c now if that is not https://api.telegram.org" >&2

if [ -t 0 ]; then
    printf 'Paste the bot token and press Enter (it will not be shown): ' >&2
    stty -echo
    trap 'stty echo' EXIT
fi
IFS= read -r token
if [ -t 0 ]; then
    stty echo
    echo >&2
fi
[ -n "$token" ] || { echo "No token entered." >&2; exit 1; }

printf '%s' "$token" | docker exec -i iter-telegram sh -c 'umask 077 && cat > /run/telegram-token/token'
unset token
echo "Token written to the relay container." >&2
