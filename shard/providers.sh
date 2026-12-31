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
        # Singularity Compute (ASI:Cloud). Its documentation could not be read
        # when this was written. https://inference.asicloud.cudos.org/v1/models
        # answers 401 without a key, so the service is there; the path below is
        # the usual one for this request format and is not yet confirmed by a call.
        singularity) echo https://inference.asicloud.cudos.org/v1/chat/completions ;;
    esac
}
