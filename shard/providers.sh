# The model providers the bridge can be pointed at, and the models iter may ask
# each for. Sourced by use-provider.sh, enter-key-for.sh and the scripts that
# ask a provider a question; not run by itself.

# provider_url NAME prints the full address of the provider's chat completions
# endpoint, or nothing for a name that is not listed.
provider_url() {
    case "$1" in
        openrouter)  echo https://openrouter.ai/api/v1/chat/completions ;;
        novita)      echo https://api.novita.ai/openai/v1/chat/completions ;;
        # Singularity Compute. Address and model names from its public catalog of
        # inference models, as the owner read it on 2026-12-31.
        singularity) echo https://llm.a.singularitycompute.com/v1/chat/completions ;;
    esac
}

# provider_models NAME prints one line per model iter may ask that provider for:
# the model name and its context length in thousands of tokens. The first line
# is the default. Only models whose catalog entry lists tool calling are here,
# because iter requires a tool call in every answer.
provider_models() {
    case "$1" in
        openrouter|novita)
            echo "qwen/qwen4-35b-a3b 1000" ;;
        singularity)
            echo "deepseek/deepseek-v4-flash-0731 1000"
            echo "qwen/qwen3.8-27b 256"
            echo "minimax/minimax-m3.1-flash 256"
            echo "google/gemma-4-31b-it 256"
            echo "google/gemma-4-26b-a4b-it 256"
            echo "openai/gpt-oss-120b 128"
            echo "openai/gpt-oss-20b 128"
            echo "asi1-mini 128" ;;
    esac
}

# provider_model NAME prints the default model for that provider.
provider_model() {
    provider_models "$1" | sed -n '1s/ .*//p'
}

# model_max_tokens NAME MODEL prints the longest answer iter should ask for
# (MAX_TOKENS), or nothing if the provider does not list the model. iter's
# prompts were about 55 thousand tokens at the end of 2026 and grow. Prompt and
# answer together must fit the context, so a model with 128 thousand tokens of
# context gets half of iter's usual 65536.
model_max_tokens() {
    # The whole name is compared as text; a dot in it is not a wildcard.
    context=$(provider_models "$1" | awk -v model="$2" '$1 == model { print $2 }')
    [ -n "$context" ] || return 0
    if [ "$context" -ge 256 ]; then echo 65536; else echo 32768; fi
}
