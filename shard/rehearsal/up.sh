#!/bin/sh
# Starts a second F1R3FLY chain for rehearsing the move of an agent to a new
# shard (docs/dev_plans/move_rehearsal.md): one bootstrap node, three bonded
# validators, one deploy queue per validator, one read-only observer.
#
# It stands for the new shard: the same node and image as the live shard, with
# the settings decided for the new one. Today that is one setting,
# epoch-length = 50. Its validators still use upstream's public development
# keys; a genesis with private keys is a later step of the rehearsal.
#
# It is separate from the live shard and from the test shard in dort/f1t3r: its
# own compose project (if-rehearsal), container names (rehearsal.*), Docker
# network (if-rehearsal), data volumes and host ports. It must never share a
# network with either, because all three use the same public development keys
# and would act as the same validators. Before starting, check_config.py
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
#   shard/rehearsal/up.sh reset    stop it and delete the chain data

set -e

EPOCH_LENGTH=50
cd "$(dirname "$0")"
UPSTREAM_COMMIT=$(sed -n 's/^UPSTREAM_COMMIT=//p' ../up.sh)
F1R3FLY_RUST_IMAGE=$(sed -n 's/^export F1R3FLY_RUST_IMAGE=//p' ../up.sh)
[ -n "$UPSTREAM_COMMIT" ] && [ -n "$F1R3FLY_RUST_IMAGE" ] ||
    { echo "could not read the commit and the image from shard/up.sh" >&2; exit 1; }
export F1R3FLY_RUST_IMAGE
export BOOTSTRAP_HOST=rehearsal.bootstrap VALIDATOR1_HOST=rehearsal.validator1 \
       VALIDATOR2_HOST=rehearsal.validator2 VALIDATOR3_HOST=rehearsal.validator3 \
       READONLY_HOST=rehearsal.readonly
NODES="boot validator1 validator2 validator3 readonly"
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
[ -e .env ] || cp .env.example .env
compose="docker compose -p if-rehearsal -f shard.yml -f ../../rehearsal.yml"

case "$1" in
    down)  $compose down;    exit 0 ;;
    reset) $compose down -v; exit 0 ;;
esac

sed "s/epoch-length = 10\$/epoch-length = $EPOCH_LENGTH/" conf/default.conf > conf/rehearsal.conf
grep -q "epoch-length = $EPOCH_LENGTH\$" conf/rehearsal.conf ||
    { echo "conf/default.conf has no line 'epoch-length = 10' to change." >&2; exit 1; }

# Before anything starts: the project, the network, and each started service's
# network membership and dependencies, read from the resolved document.
$compose config --format json | python3 ../../check_config.py

# Named services only: this leaves out upstream's Chroma, Prometheus and Grafana.
$compose up -d $NODES deploy-queue1 deploy-queue2 deploy-queue3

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
# After it has started: every expected service once, running, and attached to
# the chain's network alone. A listing that fails or comes back short stops here.
ids=$(docker ps -aq --filter label=com.docker.compose.project=if-rehearsal) ||
    { echo "could not list the chain's containers" >&2; exit 1; }
[ -n "$ids" ] || { echo "no container of the chain was listed" >&2; exit 1; }
docker inspect $ids | python3 ../../check_config.py --running
echo "The rehearsal chain is ready, and every container of it is on the network if-rehearsal alone."
