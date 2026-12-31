#!/bin/sh
# Chooses which model provider the bridge calls, and restarts the bridge.
#
#   shard/use-provider.sh novita       https://api.novita.ai/openai/v1/chat/completions
#   shard/use-provider.sh openrouter   https://openrouter.ai/api/v1/chat/completions
#   shard/use-provider.sh              prints the choice the next start will use
#
# The choice is kept as the line PROVIDER_URL=... in the shard's .env file,
# which local.yml reads, so later runs of "shard/up.sh bridge" keep it.
#
# The bridge is then restarted with "shard/up.sh bridge". That builds the
# bridge from the pinned rollout commit, as every start does, so this changes
# the provider address and nothing else. Restarting the bridge empties the
# memory-backed directory that holds the provider key: enter the key for the
# chosen provider afterwards (shard/enter-novita-key.sh for Novita,
# shard/enter-provider-key.sh for OpenRouter). Until then the bridge waits and
# sends nothing.
#
# iter is not restarted. It asks for the same model name under both providers
# (LLM_MODEL, qwen/qwen4-35b-a3b) and repeats its failed request by itself.

set -e
cd "$(dirname "$0")"
env_file=upstream/docker/.env
[ -e "$env_file" ] || { echo "$env_file does not exist; start the shard with shard/up.sh first." >&2; exit 1; }

case "$1" in
    novita)     url=https://api.novita.ai/openai/v1/chat/completions ;;
    openrouter) url=https://openrouter.ai/api/v1/chat/completions ;;
    "")
        chosen=$(sed -n 's/^PROVIDER_URL=//p' "$env_file" | tail -n 1)
        echo "The next start of the bridge will call: ${chosen:-https://openrouter.ai/api/v1/chat/completions}"
        exit 0 ;;
    *)  echo "Usage: shard/use-provider.sh [novita|openrouter]" >&2; exit 1 ;;
esac

sed -i '/^PROVIDER_URL=/d' "$env_file"
printf 'PROVIDER_URL=%s\n' "$url" >> "$env_file"
echo "The bridge will call: $url"
./up.sh bridge
