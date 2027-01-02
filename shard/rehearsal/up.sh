#!/bin/sh
# Starts a second F1R3FLY chain for rehearsing the move of an agent to a new
# shard (docs/dev_plans/move_rehearsal.md): one bootstrap node, three bonded
# validators, one deploy queue per validator, one read-only observer.
#
# It stands for the new shard: the same node and image as the live shard, with
# the settings decided for the new one: epoch-length = 50, validators that wait
# different lengths of time before proposing a block when idle, and a genesis made
# with keys from the node's own keygen in place of upstream's public
# development keys. The keys are throwaway keys, made on first start in
# shard/rehearsal/keys/, which git ignores; genesis_files.py says how their
# password is handled and why that is acceptable for a rehearsal only.
#
# It is separate from the live shard and from the test shard in dort/f1t3r: its
# own compose project (if-rehearsal), container names (rehearsal.*), Docker
# network (if-rehearsal), data volumes and host ports. It must never share a
# network with either: the other two use the same public development keys as
# each other, and a node that reaches a second chain's peers can disturb it.
# Before starting, check_config.py
# refuses a resolved configuration in which the project, the network or any
# started service's network membership is not as intended; after starting,
# this script reads what each container is actually attached to.
#
# The compose file, node configuration and genesis files are fetched from
# f1r3node-rust at the commit below into shard/rehearsal/upstream/, which git
# ignores. Commit and image digest are the ones shard/up.sh names.
#
# Host ports, on the loopback address only:
#   validator1's deploy queue: gRPC 42411, HTTP 42413
#   validator2's deploy queue: gRPC 42421, HTTP 42423
#   validator3's deploy queue: gRPC 42431, HTTP 42433
#   observer:                  gRPC 42451, HTTP 42453
#
# Usage:
#   shard/rehearsal/up.sh          start the chain and wait until every service is ready
#   shard/rehearsal/up.sh down     stop it and keep the chain data
#   shard/rehearsal/up.sh reset    stop it and delete the chain data and its keys
#
# Needs the image if-iter, which shard/up.sh builds, to derive vault addresses.

set -e

cd "$(dirname "$0")"
UPSTREAM_COMMIT=$(sed -n 's/^UPSTREAM_COMMIT=//p' ../up.sh)
F1R3FLY_RUST_IMAGE=$(sed -n 's/^export F1R3FLY_RUST_IMAGE=//p' ../up.sh)
[ -n "$UPSTREAM_COMMIT" ] && [ -n "$F1R3FLY_RUST_IMAGE" ] ||
    { echo "could not read the commit and the image from shard/up.sh" >&2; exit 1; }
export F1R3FLY_RUST_IMAGE
# Upstream's shard.yml requires these to be set. rehearsal.yml replaces every
# command that used them, so no node receives them.
export BOOTSTRAP_PRIVATE_KEY=unused VALIDATOR1_PRIVATE_KEY=unused \
       VALIDATOR2_PRIVATE_KEY=unused VALIDATOR3_PRIVATE_KEY=unused
export REHEARSAL_KEYS="$PWD/keys"
export BOOTSTRAP_HOST=rehearsal.bootstrap VALIDATOR1_HOST=rehearsal.validator1 \
       VALIDATOR2_HOST=rehearsal.validator2 VALIDATOR3_HOST=rehearsal.validator3 \
       READONLY_HOST=rehearsal.readonly
OTHERS="validator1 validator2 validator3 readonly deploy-queue1 deploy-queue2 deploy-queue3"

if [ ! -d upstream/.git ]; then
    git init -q upstream
    git -C upstream remote add origin https://github.com/F1R3FLY-io/f1r3node-rust.git
    git -C upstream sparse-checkout set docker
fi
if [ "$(git -C upstream rev-parse -q --verify HEAD)" != "$UPSTREAM_COMMIT" ]; then
    git -C upstream fetch -q --depth 1 --filter=blob:none origin "$UPSTREAM_COMMIT"
    git -C upstream checkout -q "$UPSTREAM_COMMIT"
fi

cd upstream/docker
compose="docker compose -p if-rehearsal -f shard.yml -f ../../rehearsal.yml"

# down and reset name no node, so placeholders satisfy the compose files.
case "$1" in down|reset)
    export BOOTSTRAP_NODE_ID=unused VALIDATOR1_PUBLIC_KEY=unused VALIDATOR2_PUBLIC_KEY=unused \
           VALIDATOR3_PUBLIC_KEY=unused
    mkdir -p "$REHEARSAL_KEYS"; [ -e "$REHEARSAL_KEYS/password.env" ] || : > "$REHEARSAL_KEYS/password.env" ;;
esac
case "$1" in
    down)  $compose down;    exit 0 ;;
    reset) $compose down -v; cd ../..; rm -rf keys; exit 0 ;;
esac

# The nodes' configuration: the new shard's epoch length, and for validators 2 and 3 a longer
# wait before they propose a block when nothing is finalized (genesis_files.py says which).
python3 ../../genesis_files.py conf conf

# Keys and genesis files, once per chain. genesis_files.py refuses when chain
# data exists without its genesis files, and checks existing genesis files
# against the public keys before they are used again.
docker image inspect if-iter >/dev/null 2>&1 ||
    { echo "the image if-iter is missing; shard/up.sh builds it." >&2; exit 1; }
python3 ../../genesis_files.py prepare "$REHEARSAL_KEYS" "$F1R3FLY_RUST_IMAGE"
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$REHEARSAL_KEYS:/keys" \
    -v "$PWD/../../genesis_files.py:/genesis_files.py:ro" --entrypoint python if-iter \
    /genesis_files.py files /keys
for n in 1 2 3; do
    key=$(tr 'A-F' 'a-f' < "$REHEARSAL_KEYS/validator$n/f1r3fly.pub.hex" | tr -d '\n')
    [ ${#key} -eq 130 ] || { echo "validator$n has no public key in $REHEARSAL_KEYS" >&2; exit 1; }
    export "VALIDATOR${n}_PUBLIC_KEY=$key"
done

# The project, the network, and each started service's network membership and
# dependencies, read from the resolved document before anything starts. The
# bootstrap node's identity is not known yet and the document does not depend
# on its value.
export BOOTSTRAP_NODE_ID=unknown
python3 ../../check_config.py -- $compose config --format json

# The bootstrap node first. Its identity comes from the TLS key it makes on
# first start and keeps in its volume; it prints it on every start.
$compose up -d boot
BOOTSTRAP_NODE_ID=$(python3 ../../genesis_files.py node-id -- $compose logs boot)
export BOOTSTRAP_NODE_ID

# Named services only: this leaves out upstream's Chroma, Prometheus and Grafana.
$compose up -d $OTHERS

# Ready means: exactly the expected containers, each on the chain's network
# alone, each running and passing its own health check now. check_config.py
# waits for that and names what is not ready at the deadline.
echo "Waiting for every service to be ready (genesis takes 1 to 3 minutes)..."
python3 ../../check_config.py --ready
echo "The rehearsal chain is ready, and every container of it is on the network if-rehearsal alone."
