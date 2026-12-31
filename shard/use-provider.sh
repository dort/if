#!/bin/sh
# Chooses which model provider the bridge calls, and restarts the bridge.
#
#   shard/use-provider.sh novita
#   shard/use-provider.sh openrouter
#   shard/use-provider.sh singularity  (not ready: see below)
#   shard/use-provider.sh              prints the choice the next start will use
#
# The addresses are in shard/providers.sh.
#
# The choice is kept as the line PROVIDER_URL=... in the shard's .env file,
# which local.yml reads, so later runs of "shard/up.sh bridge" keep it.
#
# The bridge is then restarted with "shard/up.sh bridge". That builds the
# bridge from the pinned rollout commit, as every start does, so this changes
# the provider address and nothing else. Restarting the bridge empties the
# memory-backed directory that holds the provider key: enter the key for the
# chosen provider afterwards (shard/enter-novita-key.sh for Novita,
# shard/enter-provider-key.sh for OpenRouter, shard/enter-singularity-key.sh
# for Singularity Compute). Until then the bridge waits and
# sends nothing.
#
# iter is not restarted. It asks for the same model name under both providers
# (LLM_MODEL, qwen/qwen4-35b-a3b) and repeats its failed request by itself.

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
    singularity)
        # iter asks for the model named by LLM_MODEL, and which names Singularity Compute
        # accepts is not known yet. Pointing the bridge there now would have every request
        # of iter's answered with an error.
        echo "Not ready: no model has been chosen for Singularity Compute." >&2
        echo "List its models with shard/singularity-models.sh, then this choice can be finished." >&2
        exit 1 ;;
esac
url=$(provider_url "$1")
[ -n "$url" ] || { echo "Usage: shard/use-provider.sh [openrouter|novita|singularity]" >&2; exit 1; }

sed -i '/^PROVIDER_URL=/d' "$env_file"
printf 'PROVIDER_URL=%s\n' "$url" >> "$env_file"
echo "The bridge will call: $url"
./up.sh bridge
