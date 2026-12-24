#!/bin/sh
# Gives a GitHub access token to the running iter container, so that iter can
# push to the project's public repository as the GitHub user named below.
#
# Run this in your own terminal. It reads the token from the keyboard without
# showing it and writes it to git's credential file in the container's
# memory-backed home directory. The token is not written to any file on this
# machine, is not placed in an environment variable, and does not appear in
# the shell history.
#
# Unlike the provider key and the bot token, this token is readable by iter's
# model: iter's shell runs as the user that owns the file. Enter only a token
# whose loss is acceptable: a classic token with the single scope
# "public_repo". Such a token cannot read or write private repositories.
#
# The token is lost whenever the iter container stops or restarts. Run this
# script again after that.

set -e

GITHUB_USER=peep-sys
GITHUB_USER_ID=338681657

if [ -t 0 ]; then
    printf 'Paste the GitHub token for %s and press Enter (it will not be shown): ' "$GITHUB_USER" >&2
    stty -echo
    trap 'stty echo' EXIT
fi
IFS= read -r token
if [ -t 0 ]; then
    stty echo
    echo >&2
fi
[ -n "$token" ] || { echo "No token entered." >&2; exit 1; }

printf 'https://%s:%s@github.com\n' "$GITHUB_USER" "$token" \
    | docker exec -i rnode.iter sh -c 'umask 077 && cat > "$HOME/.git-credentials"'
unset token
docker exec rnode.iter git config --global credential.helper store
docker exec rnode.iter git config --global user.name "$GITHUB_USER"
docker exec rnode.iter git config --global user.email "$GITHUB_USER_ID+$GITHUB_USER@users.noreply.github.com"
echo "Token written to the iter container. git there pushes as $GITHUB_USER." >&2
