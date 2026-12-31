#!/bin/sh
# Chooses which model provider the bridge calls and which model iter asks for.
#
#   shard/use-provider.sh                         the saved choice and what is running
#   shard/use-provider.sh NAME                    switch to NAME with its default model
#   shard/use-provider.sh NAME MODEL              switch to NAME with MODEL
#   shard/use-provider.sh --check NAME [MODEL]    say what a switch would do; change nothing
#   shard/use-provider.sh --models NAME           the models listed for NAME
#
# NAME is openrouter, novita or singularity. Addresses and models are in
# shard/providers.sh.
#
# The choice is kept as the lines PROVIDER_URL=, LLM_MODEL= and MAX_TOKENS= in
# the shard's .env file, which local.yml reads, so later runs of "shard/up.sh
# bridge" and "shard/up.sh iter" keep it. Both are built from the pinned rollout
# commit, as at every start, so a switch changes the provider address and the
# model name and nothing else.
#
# Two cases.
#
# The model stays the same (OpenRouter and Novita both offer iter's model). Only
# the bridge is restarted. iter keeps running and repeats a failed request by
# itself. Choose the moment: stopping the bridge while a call to the provider is
# in progress leaves that call's outcome unknown, and iter then holds until the
# owner's supersede record. iter's log shows each call ending; run this just
# after one.
#
# The model changes. iter reads the model name only when it starts, a request it
# has already signed keeps the old name, and the bridge sends as soon as it has a
# key. So the order is fixed, and each step is checked before the next:
#   1. wait until iter has no request outstanding, no tool call in progress and
#      no hold, and stop it at that point;
#   2. check again, now that it is stopped, that nothing is outstanding; if a
#      request slipped in, start iter again as it was and stop here;
#   3. save the choice and restart the bridge, which then waits without a key
#      unless the provider is unchanged;
#   4. start iter with the new model and check the model it is actually running
#      with; if that is not the chosen one, stop iter and stop here;
#   5. only then is the owner told to enter the key.
# iter's first request waits on the shard until the key is entered.
#
# Restarting the bridge empties the memory-backed directory that holds the
# provider key. Enter the key afterwards with "shard/enter-key-for.sh NAME",
# which refuses unless the running bridge calls that provider.

set -e
cd "$(dirname "$0")"
. ./providers.sh
env_file=upstream/docker/.env
[ -e "$env_file" ] || { echo "$env_file does not exist; start the shard with shard/up.sh first." >&2; exit 1; }

# How long to wait for iter to reach a point with nothing outstanding.
SETTLE_WAIT_SECONDS=1800

saved() { sed -n "s/^$1=//p" "$env_file" | tail -n 1; }
running_url() { docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' rnode.bridge 2>/dev/null | sed -n 's/^--provider-url=//p'; }
running_iter() { docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' rnode.iter 2>/dev/null | sed -n "s/^$1=//p"; }
iter_state() { docker inspect --format '{{.State.Status}}' rnode.iter 2>/dev/null || echo missing; }

# Prints what iter still has outstanding in its work directory, one word per
# item, or nothing. Works whether iter is running or stopped.
outstanding() {
    docker run --rm --network none --read-only -v docker_iter-work:/work:ro --entrypoint sh if-iter -c '
        [ ! -e /work/chain_pending.json ] || echo request
        [ ! -e /work/tool_progress.json ] || echo tool-call
        [ ! -e /work/hold.txt ] || echo hold'
}

check=
case "$1" in
    "")
        echo "Saved choice:  ${PROVIDER_URL_SAVED:=$(saved PROVIDER_URL)}"
        [ -n "$PROVIDER_URL_SAVED" ] || echo "               (none saved: $(provider_url openrouter))"
        echo "               model $(saved LLM_MODEL)"
        echo "Running:       bridge calls $(running_url)"
        echo "               iter ($(iter_state)) asks for $(running_iter LLM_MODEL), answers up to $(running_iter MAX_TOKENS) tokens"
        exit 0 ;;
    --models)
        [ -n "$(provider_url "$2")" ] || { echo "Usage: shard/use-provider.sh --models openrouter|novita|singularity" >&2; exit 1; }
        provider_models "$2" | while read -r name context; do echo "$name  (context ${context}K, answers up to $(model_max_tokens "$2" "$name") tokens)"; done
        exit 0 ;;
    --check) check=1; shift ;;
esac

name=$1
url=$(provider_url "$name")
[ -n "$url" ] || { echo "Usage: shard/use-provider.sh [--check] openrouter|novita|singularity [MODEL]" >&2; exit 1; }
model=${2:-$(provider_model "$name")}
max_tokens=$(model_max_tokens "$name" "$model")
[ -n "$max_tokens" ] || { echo "$name does not list the model $model. See: shard/use-provider.sh --models $name" >&2; exit 1; }

old_url=$(running_url)
old_model=$(running_iter LLM_MODEL)
state=$(iter_state)
echo "Now:    bridge calls ${old_url:-(no bridge)}; iter ($state) asks for ${old_model:-(unknown)}"
echo "Chosen: bridge calls $url; iter asks for $model, answers up to $max_tokens tokens"

if [ "$old_model" = "$model" ] && [ "$(running_iter MAX_TOKENS)" = "$max_tokens" ]; then
    change_model=
    echo "The model stays the same: only the bridge is restarted."
else
    change_model=1
    echo "The model changes: iter is stopped at a settled point and started with the new model."
    if [ "$state" != running ]; then
        echo "iter is not running ($state). This script changes the model only from a running iter, because" >&2
        echo "starting a stopped one resumes its spending. Start it yourself first (shard/up.sh iter) or leave it." >&2
        exit 1
    fi
    held=$(outstanding | grep -x hold || true)
    if [ -n "$held" ]; then
        echo "iter is held. End the hold first (shard/show-hold.sh says how). Nothing was changed." >&2
        exit 1
    fi
fi

if [ -n "$check" ]; then
    [ -z "$change_model" ] || echo "Outstanding in iter's work directory now: $(outstanding | tr '\n' ' ')"
    echo "Check only: nothing was changed."
    exit 0
fi

# local.yml takes these from this shell's environment before the .env file. A
# value exported earlier in this terminal would override the choice, here and in
# the starts below.
unset PROVIDER_URL LLM_MODEL MAX_TOKENS

if [ -n "$change_model" ]; then
    echo "Waiting for iter to have nothing outstanding (up to $((SETTLE_WAIT_SECONDS / 60)) minutes)..."
    waited=0
    while [ -n "$(outstanding)" ]; do
        [ "$waited" -lt "$SETTLE_WAIT_SECONDS" ] ||
            { echo "iter still has work outstanding: $(outstanding | tr '\n' ' '). Nothing was changed; try again later." >&2; exit 1; }
        sleep 5
        waited=$((waited + 5))
    done
    docker stop rnode.iter >/dev/null
    left=$(outstanding | tr '\n' ' ')
    if [ -n "$left" ]; then
        docker start rnode.iter >/dev/null
        echo "iter began new work as it was being stopped ($left). It is running again as before." >&2
        echo "Nothing was changed; try again." >&2
        exit 1
    fi
    echo "iter is stopped with nothing outstanding."
fi

# Replace the lines in a complete copy of the file and move it into place, so
# that a last line without a line end cannot be joined to the new ones.
new_file=$(mktemp "$env_file.XXXXXX")
trap 'rm -f "$new_file"' EXIT
chmod --reference="$env_file" "$new_file"
{ sed -e '/^PROVIDER_URL=/d' -e '/^LLM_MODEL=/d' -e '/^MAX_TOKENS=/d' "$env_file"
  [ -z "$(tail -c 1 "$env_file")" ] || echo
  printf 'PROVIDER_URL=%s\nLLM_MODEL=%s\nMAX_TOKENS=%s\n' "$url" "$model" "$max_tokens"; } > "$new_file"
mv "$new_file" "$env_file"
trap - EXIT

bridge_before=$(docker inspect --format '{{.Id}}' rnode.bridge 2>/dev/null || true)
IF_SWITCHING_PROVIDER=1 ./up.sh bridge

# What counts is what the running bridge was started with, not what the file says.
if [ "$(running_url)" != "$url" ]; then
    echo "The running bridge calls $(running_url), not $url. Do not enter a key." >&2
    [ -z "$change_model" ] || echo "iter is stopped. Saved choice and running bridge disagree; see shard/use-provider.sh" >&2
    exit 1
fi
if [ "$(docker inspect --format '{{.Id}}' rnode.bridge)" = "$bridge_before" ]; then
    need_key=
else
    need_key=1
fi

if [ -n "$change_model" ]; then
    ./up.sh iter >/dev/null
    actual=$(running_iter LLM_MODEL)
    if [ "$actual" != "$model" ] || [ "$(running_iter MAX_TOKENS)" != "$max_tokens" ]; then
        docker stop rnode.iter >/dev/null
        echo "iter started asking for ${actual:-(unknown)}, not $model. It has been stopped. Do not enter a key." >&2
        exit 1
    fi
    echo "iter is running and asks for $actual."
fi

echo
echo "The running bridge calls: $url"
if [ -n "$need_key" ]; then
    echo "It is waiting for the $name key. Run:"
    echo "    shard/enter-key-for.sh $name"
else
    echo "The bridge was not restarted and still holds its key. Do not enter one."
fi
