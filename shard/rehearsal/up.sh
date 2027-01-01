#!/bin/sh
# Starts a second F1R3FLY chain for rehearsing the move of an agent to a new
# shard (docs/dev_plans/move_rehearsal.md): one bootstrap node, three bonded
# validators, one deploy queue per validator, one read-only observer.
#
# It stands for the new shard: the same node and image as the live shard, with
# the settings decided for the new one: epoch-length = 50, and a genesis made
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

EPOCH_LENGTH=50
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
NODES="boot validator1 validator2 validator3 readonly"
OTHERS="validator1 validator2 validator3 readonly deploy-queue1 deploy-queue2 deploy-queue3"
READY_DEADLINE_SECONDS=300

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

sed "s/epoch-length = 10\$/epoch-length = $EPOCH_LENGTH/" conf/default.conf > conf/rehearsal.conf
grep -q "epoch-length = $EPOCH_LENGTH\$" conf/rehearsal.conf ||
    { echo "conf/default.conf has no line 'epoch-length = 10' to change." >&2; exit 1; }

# Keys and genesis files, once per chain. A chain whose data exists without
# its keys cannot be started: say so instead of making new keys for it.
if [ ! -e "$REHEARSAL_KEYS/bonds.txt" ]; then
    if docker volume inspect if-rehearsal_boot-data >/dev/null 2>&1; then
        echo "chain data exists but $REHEARSAL_KEYS/bonds.txt does not. Run: $0 reset" >&2; exit 1
    fi
    docker image inspect if-iter >/dev/null 2>&1 ||
        { echo "the image if-iter is missing; shard/up.sh builds it." >&2; exit 1; }
    python3 ../../genesis_files.py keys "$REHEARSAL_KEYS" "$F1R3FLY_RUST_IMAGE"
    docker run --rm --network none -u "$(id -u):$(id -g)" -v "$REHEARSAL_KEYS:/keys" \
        -v "$PWD/../../genesis_files.py:/genesis_files.py:ro" --entrypoint python if-iter \
        /genesis_files.py files /keys
fi
for n in 1 2 3; do
    key=$(tr 'A-F' 'a-f' < "$REHEARSAL_KEYS/validator$n/f1r3fly.pub.hex" | tr -d '\n')
    [ ${#key} -eq 130 ] || { echo "validator$n has no public key in $REHEARSAL_KEYS" >&2; exit 1; }
    export "VALIDATOR${n}_PUBLIC_KEY=$key"
done

# The project, the network, and each started service's network membership and
# dependencies, read from the resolved document before anything starts. The
# bootstrap node's identity is not known yet and the document does not depend
# on its value.
BOOTSTRAP_NODE_ID=unknown $compose config --format json | python3 ../../check_config.py

# The bootstrap node first. Its identity comes from the TLS key it makes on
# first start and keeps in its volume; it prints it on every start.
BOOTSTRAP_NODE_ID=unknown $compose up -d boot
waited=0
until BOOTSTRAP_NODE_ID=$(BOOTSTRAP_NODE_ID=unknown $compose logs boot 2>&1 | python3 ../../genesis_files.py node-id); do
    if [ "$waited" -ge 120 ]; then
        echo "the bootstrap node did not print its identity within 120s" >&2; exit 1
    fi
    sleep 3
    waited=$((waited + 3))
done
export BOOTSTRAP_NODE_ID

# Named services only: this leaves out upstream's Chroma, Prometheus and Grafana.
$compose up -d $OTHERS

not_ready() {
    for node in $NODES; do
        $compose logs "$node" 2>&1 | grep -q "Making a transition to Running state" || echo "$node"
    done
    curl -fsS -o /dev/null http://127.0.0.1:42413/queue/status 2>/dev/null || echo deploy-queue1
    curl -fsS -o /dev/null http://127.0.0.1:42423/queue/status 2>/dev/null || echo deploy-queue2
    curl -fsS -o /dev/null http://127.0.0.1:42433/queue/status 2>/dev/null || echo deploy-queue3
    curl -fsS -o /dev/null http://127.0.0.1:42453/api/status   2>/dev/null || echo readonly-http
}

echo "Waiting for every service to be ready (genesis takes 1 to 3 minutes)..."
waited=0
while missing=$(not_ready) && [ -n "$missing" ]; do
    if [ "$waited" -ge "$READY_DEADLINE_SECONDS" ]; then
        echo "Not ready after ${READY_DEADLINE_SECONDS}s:" $missing >&2
        exit 1
    fi
    sleep 5
    waited=$((waited + 5))
done
# After it has started: the project's containers are exactly the expected
# services, each once, running, and attached to the chain's network alone.
python3 ../../check_config.py --running
echo "The rehearsal chain is ready, and every container of it is on the network if-rehearsal alone."
