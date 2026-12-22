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
#   shard/up.sh          start the shard and wait until all five nodes run
#   shard/up.sh down     stop the shard and delete its chain data

set -e

UPSTREAM_COMMIT=b622788b9b2068618e2a0ff495f9a97ad18c2d5a
export F1R3FLY_RUST_IMAGE=f1r3flyindustries/f1r3fly-rust@sha256:0339c31e86b78185ec68af5707f98f543306706103188e7ed38810c2ac7efa14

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

if [ "$1" = down ]; then
    docker compose -f shard.yml down -v
    exit 0
fi

# Named services only: this leaves out upstream's Prometheus and Grafana.
docker compose -f shard.yml up -d \
    boot validator1 validator2 validator3 \
    deploy-queue1 deploy-queue2 deploy-queue3 readonly

echo "Waiting for the genesis ceremony (about 2 to 3 minutes)..."
until [ "$(docker compose -f shard.yml logs 2>&1 | grep -c 'Making a transition to Running state')" -ge 5 ]; do
    sleep 5
done
echo "All five nodes are running."
