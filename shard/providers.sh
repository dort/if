# The model providers the bridge can be pointed at. Sourced by
# use-provider.sh, enter-key-for.sh and the scripts that ask a provider a
# question; not run by itself.
#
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

# provider_model NAME prints the model name iter asks for under that provider
# (LLM_MODEL). OpenRouter and Novita both offer qwen/qwen4-35b-a3b. Singularity
# Compute does not; its one Qwen model is qwen/qwen3.8-27b.
provider_model() {
    case "$1" in
        openrouter|novita) echo qwen/qwen4-35b-a3b ;;
        singularity)       echo qwen/qwen3.8-27b ;;
    esac
}
