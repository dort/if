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
# The model changes. NOT ENABLED YET: the script says what it would do and
# refuses (see the note in the code). iter reads the model name only when it starts, a request it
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
# item, or nothing. Works whether iter is running or stopped. Fails, printing
# nothing, if the work directory cannot be read: a failed look must never count
# as "nothing outstanding".
outstanding() {
    volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/work"}}{{.Name}}{{end}}{{end}}' rnode.iter) || return 1
    [ -n "$volume" ] || return 1
    seen=$(docker run --rm --network none --read-only -v "$volume:/work:ro" --entrypoint sh if-iter -c '
        [ -r /work/experience.json ] || exit 1
        [ ! -e /work/chain_pending.json ] || echo request
        [ ! -e /work/tool_progress.json ] || echo tool-call
        [ ! -e /work/hold.txt ] || echo hold
        echo read') || return 1
    # "read" is printed last, after iter's own saved experience was found readable.
    [ "$(printf '%s\n' "$seen" | tail -n 1)" = read ] || return 1
    printf '%s\n' "$seen" | sed '$d'
}
cannot_read() {
    echo "iter's work directory could not be read, so what is outstanding is not known. Nothing was changed." >&2
    exit 1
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
    items=$(outstanding) || cannot_read
    if printf '%s\n' "$items" | grep -qx hold; then
        echo "iter is held. End the hold first (shard/show-hold.sh says how). Nothing was changed." >&2
        exit 1
    fi
fi

if [ -n "$check" ]; then
    [ -z "$change_model" ] || echo "Outstanding in iter's work directory now: $(printf '%s' "$items" | tr '\n' ' ')"
    echo "Check only: nothing was changed."
    exit 0
fi

if [ -n "$change_model" ]; then
    # Not enabled. Codex's review of 2026-12-31 (dort/f1t3r, claude_model_change_review_by_codex.md)
    # found that the three files being absent does not mark a point at which iter may be stopped:
    # between its two saves at the end of a step a restart restores different loop state, and
    # between taking a queued message and saving the queue a restart answers the message twice.
    # A request whose first send had an uncertain outcome can also leave no file behind. iter has
    # to offer a pause between complete steps before this sequence can be trusted, and that is a
    # change to iter and a rollout. The steps below are kept as the procedure to finish then.
    echo "Changing the model is not enabled yet: iter cannot yet be paused between complete steps." >&2
    echo "Nothing was changed. The trial of a model does not need it: shard/singularity-try-model.sh" >&2
    exit 1
fi

# local.yml takes these from this shell's environment before the .env file. A
# value exported earlier in this terminal would override the choice, here and in
# the starts below.
unset PROVIDER_URL LLM_MODEL MAX_TOKENS

if [ -n "$change_model" ]; then
    echo "Waiting for iter to have nothing outstanding (up to $((SETTLE_WAIT_SECONDS / 60)) minutes)..."
    iter_id=$(docker inspect --format '{{.Id}}' rnode.iter)
    waited=0
    while items=$(outstanding) || cannot_read; [ -n "$items" ]; do
        [ "$waited" -lt "$SETTLE_WAIT_SECONDS" ] ||
            { echo "iter still has work outstanding: $(printf '%s' "$items" | tr '\n' ' '). Nothing was changed; try again later." >&2; exit 1; }
        sleep 5
        waited=$((waited + 5))
    done
    # The same container, still running: the owner may have stopped or replaced it during the wait.
    if [ "$(docker inspect --format '{{.Id}} {{.State.Status}}' rnode.iter 2>/dev/null)" != "$iter_id running" ]; then
        echo "iter was stopped or replaced while this script waited. Nothing was changed." >&2
        exit 1
    fi
    docker stop "$iter_id" >/dev/null
    if ! items=$(outstanding); then
        echo "iter is stopped and its work directory could not be read. It is left stopped; nothing else was changed." >&2
        exit 1
    fi
    if [ -n "$items" ]; then
        docker start "$iter_id" >/dev/null
        echo "iter began new work as it was being stopped ($(printf '%s' "$items" | tr '\n' ' ')). It is running again as before." >&2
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
if [ "$(docker inspect --format '{{.Id}}' rnode.bridge)" != "$bridge_before" ]; then
    need_key=1
elif [ -n "$change_model" ]; then
    # Same provider, so the bridge was not recreated and still holds its key. It must not
    # send while iter is being started and checked: restarting it empties the key directory.
    docker restart rnode.bridge >/dev/null
    need_key=1
else
    need_key=
fi

if [ -n "$change_model" ]; then
    ./up.sh iter >/dev/null
    actual=$(running_iter LLM_MODEL)
    if [ "$(iter_state)" != running ] || [ "$actual" != "$model" ] || [ "$(running_iter MAX_TOKENS)" != "$max_tokens" ]; then
        docker stop rnode.iter >/dev/null 2>&1 || true
        echo "iter is $(iter_state) and was started asking for ${actual:-(unknown)}; wanted: running, $model." >&2
        echo "It has been stopped. Do not enter a key." >&2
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
