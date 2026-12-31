#!/bin/sh
# Gives the Singularity Compute API key to the running bridge container. See enter-key-for.sh.
exec "$(dirname "$0")/enter-key-for.sh" singularity
