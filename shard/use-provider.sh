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
# chosen provider afterwards (shard/enter-novita-key.sh for Novita,
# shard/enter-provider-key.sh for OpenRouter, shard/enter-singularity-key.sh
# for Singularity Compute). Until then the bridge waits and sends nothing.
#
# iter is not restarted by this script. OpenRouter and Novita offer the same
# model under the same name, so between those two iter needs no restart and
# repeats its failed request by itself. Singularity Compute offers a different
# model (shard/providers.sh); when the running iter asks for another model name
# than the chosen provider needs, this script says so and names the command
# that restarts iter.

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
sed -i -e '/^PROVIDER_URL=/d' -e '/^LLM_MODEL=/d' "$env_file"
printf 'PROVIDER_URL=%s\nLLM_MODEL=%s\n' "$url" "$model" >> "$env_file"
echo "The bridge will call: $url"
./up.sh bridge

# iter names the model in every request. It reads LLM_MODEL only when it starts.
running=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' rnode.iter 2>/dev/null | sed -n 's/^LLM_MODEL=//p')
if [ "$running" != "$model" ]; then
    echo
    echo "iter is running with the model name ${running:-(could not be read)}; $1 needs $model."
    echo "After entering the key, restart iter so that it asks for $model:   shard/up.sh iter"
fi
