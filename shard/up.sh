#!/bin/sh
# Starts the local F1R3FLY shard: one bootstrap node, three bonded validators,
# one deploy queue per validator, and one read-only observer.
#
# The compose file, node configuration, genesis files and development keys are
# not copied into this repository. They are fetched from f1r3node-rust at the
# commit below into shard/upstream/, which git ignores. The node image is
# pinned by digest so every team member runs the same binary.
#
# Usage:
#   shard/up.sh          start the shard and wait until every service is ready
#   shard/up.sh down     stop the shard and keep its chain data
#   shard/up.sh reset    stop the shard and delete its chain data

set -e

UPSTREAM_COMMIT=b622788b9b2068618e2a0ff495f9a97ad18c2d5a
export F1R3FLY_RUST_IMAGE=f1r3flyindustries/f1r3fly-rust@sha256:0339c31e86b78185ec68af5707f98f543306706103188e7ed38810c2ac7efa14
NODES="boot validator1 validator2 validator3 readonly"
READY_DEADLINE_SECONDS=300

cd "$(dirname "$0")"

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
cp -n .env.example .env
compose="docker compose -f shard.yml -f ../../local.yml"

case "$1" in
    down)  $compose down;    exit 0 ;;
    reset) $compose down -v; exit 0 ;;
esac

# Named services only: this leaves out upstream's Prometheus and Grafana.
$compose up -d $NODES deploy-queue1 deploy-queue2 deploy-queue3

# A service is ready when its own check passes: each node has logged its
# transition to the running state, and each published HTTP endpoint answers.
not_ready() {
    for node in $NODES; do
        $compose logs "$node" 2>&1 | grep -q "Making a transition to Running state" || echo "$node"
    done
    curl -fsS -o /dev/null http://127.0.0.1:40413/queue/status 2>/dev/null || echo deploy-queue1
    curl -fsS -o /dev/null http://127.0.0.1:40423/queue/status 2>/dev/null || echo deploy-queue2
    curl -fsS -o /dev/null http://127.0.0.1:40453/api/status   2>/dev/null || echo readonly-http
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
echo "All five nodes and both published deploy queues are ready."
