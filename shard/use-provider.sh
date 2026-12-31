#!/bin/sh
# Chooses which model provider the bridge calls, and restarts the bridge.
#
#   shard/use-provider.sh novita
#   shard/use-provider.sh openrouter
#   shard/use-provider.sh singularity
#   shard/use-provider.sh              prints the choice the next start will use
#
# The addresses are in shard/providers.sh.
#
# The choice is kept as the lines PROVIDER_URL=... and LLM_MODEL=... in the
# shard's .env file, which local.yml reads, so later runs of "shard/up.sh
# bridge" and "shard/up.sh iter" keep it.
#
# The bridge is then restarted with "shard/up.sh bridge". That builds the
# bridge from the pinned rollout commit, as every start does, so this changes
# the provider address and nothing else. Restarting the bridge empties the
# memory-backed directory that holds the provider key: enter the key for the
# chosen provider afterwards with "shard/enter-key-for.sh NAME", which refuses
# unless the running bridge calls that provider. Until then the bridge waits
# and sends nothing.
#
# Choose the moment. Stopping the bridge while a call to the provider is in
# progress leaves that call's outcome unknown, and iter then holds until the
# owner's supersede record. iter's log shows each call ending (FAILURE or LLM);
# run this just after one.
#
# iter is not restarted by this script. OpenRouter and Novita offer the same
# model under the same name, so between those two iter needs no restart and
# repeats its failed request by itself. Singularity Compute offers a different
# model (shard/providers.sh). While the running iter asks for another model
# than the chosen provider needs, this script refuses and changes nothing.

set -e
cd "$(dirname "$0")"
env_file=upstream/docker/.env
[ -e "$env_file" ] || { echo "$env_file does not exist; start the shard with shard/up.sh first." >&2; exit 1; }

. ./providers.sh
case "$1" in
    "")
        chosen=$(sed -n 's/^PROVIDER_URL=//p' "$env_file" | tail -n 1)
        echo "The next start of the bridge will call: ${chosen:-$(provider_url openrouter)}"
        exit 0 ;;
esac
url=$(provider_url "$1")
[ -n "$url" ] || { echo "Usage: shard/use-provider.sh [openrouter|novita|singularity]" >&2; exit 1; }

model=$(provider_model "$1")

# A change of model is not carried out by this script yet. iter reads LLM_MODEL only
# when it starts, a request it has already signed keeps the old model name, and the
# bridge sends as soon as it has a key. Changing provider and model together needs a
# settled point with no request of the old model outstanding, the new iter started and
# its model checked before the key is entered (Codex's review of 2026-12-31). Until
# that sequence is written and tested, refuse before changing anything.
running=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' rnode.iter 2>/dev/null | sed -n 's/^LLM_MODEL=//p')
if [ "$running" != "$model" ]; then
    echo "iter is running with the model ${running:-(could not be read; is iter running?)}; $1 needs $model." >&2
    echo "Changing the model as well as the provider is not supported by this script yet. Nothing was changed." >&2
    exit 1
fi

# local.yml takes PROVIDER_URL and LLM_MODEL from this shell's environment before
# the .env file. A value exported earlier in this terminal would override the choice.
unset PROVIDER_URL LLM_MODEL

# Replace the two lines in a complete copy of the file and move it into place, so
# that a last line without a line end cannot be joined to the new ones.
new_file=$(mktemp "$env_file.XXXXXX")
trap 'rm -f "$new_file"' EXIT
chmod --reference="$env_file" "$new_file"
{ sed -e '/^PROVIDER_URL=/d' -e '/^LLM_MODEL=/d' "$env_file"
  [ -z "$(tail -c 1 "$env_file")" ] || echo
  printf 'PROVIDER_URL=%s\nLLM_MODEL=%s\n' "$url" "$model"; } > "$new_file"
mv "$new_file" "$env_file"
trap - EXIT

IF_SWITCHING_PROVIDER=1 ./up.sh bridge

# What counts is what the running bridge was started with, not what the file says.
running_url=$(docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' rnode.bridge | sed -n 's/^--provider-url=//p')
if [ "$running_url" != "$url" ]; then
    echo "The running bridge calls ${running_url:-(could not be read)}, not $url. Do not enter a key." >&2
    exit 1
fi
echo
echo "The running bridge calls: $running_url"
echo "It is waiting for the $1 key. Run:"
echo "    shard/enter-key-for.sh $1"
