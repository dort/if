#!/bin/sh
# Starts the local F1R3FLY shard: one bootstrap node, three bonded validators,
# one deploy queue per validator, and one read-only observer.
#
# The compose file, node configuration, genesis files and development keys are
# not copied into this repository. They are fetched from f1r3node-rust at the
# commit below into shard/upstream/, which git ignores. The node image is
# pinned by digest so every team member runs the same binary.
#
# iter and the bridge sign with private keys that are kept outside this
# repository: in ../learning_mcp/iterfly-keys beside this repository, or in the
# directory named by IF_KEYS_DIR. See the README.md in that directory.
#
# The owner's key is kept apart from those, in ~/.config/iterfly or in the
# directory named by IF_OWNER_KEY_DIR, and is created with
# shard/create-owner-key.sh. Only its public part is read here.
#
# Usage:
#   shard/up.sh          start the shard and wait until every service is ready
#   shard/up.sh pin [COMMIT]  choose the commit of this repository that the bridge, iter and the relay
#                        are built from (default: the checkout's HEAD). Do this once per rollout,
#                        with the commit that was reviewed; the three builds below all use it
#   shard/up.sh bridge   build and start the bridge beside validator2 (the shard must be up);
#                        then enter the provider key with shard/enter-provider-key.sh
#   shard/up.sh iter     build and start iter beside validator1 (the shard must be up);
#                        then use its terminal interface with: docker attach rnode.iter
#   shard/up.sh telegram build and start the relay between iter and a Telegram bot;
#                        then enter the bot token with shard/enter-telegram-token.sh
#   shard/up.sh down     stop everything, and keep the chain data, bridge state and iter's files
#   shard/up.sh reset    stop everything and delete the chain data, bridge state and iter's files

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
[ -e .env ] || cp .env.example .env
compose="docker compose -f shard.yml -f ../../local.yml"

# The nodes must keep every block. Upstream's configuration deletes the body of
# a finalized block once it lies about 335 blocks below the newest ones (about
# half an hour), and with it the request and response records it holds.
# local.yml mounts this copy, with that deletion switched off, into every node.
sed 's/enable-block-store-gc = true/enable-block-store-gc = false/' conf/default.conf > conf/keep-all-blocks.conf
grep -q 'enable-block-store-gc = false' conf/keep-all-blocks.conf ||
    { echo "conf/default.conf has no line 'enable-block-store-gc = true' to switch off." >&2; exit 1; }

# Read by local.yml. The public keys are empty until the key files exist;
# "bridge" and "iter" below refuse to start without them.
export KEYS_DIR="${IF_KEYS_DIR:-$(cd ../../../.. && pwd)/learning_mcp/iterfly-keys}"
export ITER_PUBLIC_KEY="$(cat "$KEYS_DIR/iter.public.key" 2>/dev/null || true)"
export BRIDGE_PUBLIC_KEY="$(cat "$KEYS_DIR/bridge.public.key" 2>/dev/null || true)"
export OWNER_PUBLIC_KEY="$(cat "${IF_OWNER_KEY_DIR:-$HOME/.config/iterfly}/owner.public.key" 2>/dev/null || true)"
require_keys() {
    [ -n "$OWNER_PUBLIC_KEY" ] || { echo "No owner key yet. Create it with shard/create-owner-key.sh" >&2; exit 1; }
    for file in iter.private.key iter.public.key bridge.private.key bridge.public.key; do
        [ -s "$KEYS_DIR/$file" ] || { echo "Signing key file missing: $KEYS_DIR/$file" >&2; exit 1; }
    done
}

# The bridge, iter and the relay are built from one commit of this repository, chosen with "up.sh pin" and
# kept in the file rollout-revision beside .env. Each image is built from that commit's tracked files only
# (git archive), so files in the checkout that are untracked, ignored or changed since do not get into an
# image, and a commit pulled between two builds does not make the images differ. The commit is recorded in
# the image (see the Dockerfiles) and shown by shard/show-revision.sh.
repository="$(cd ../../.. && pwd)"
build() {  # build DOCKERFILE-PATH-IN-THE-REPOSITORY IMAGE
    IF_REVISION="$(cat rollout-revision 2>/dev/null)"
    [ -n "$IF_REVISION" ] || { echo "Choose the commit to build from first: shard/up.sh pin [COMMIT]" >&2; exit 1; }
    git -C "$repository" archive --format=tar "$IF_REVISION" |
        docker build -q --build-arg IF_REVISION="$IF_REVISION" -f "$1" -t "$2" - >/dev/null ||
        { echo "Building $2 from $IF_REVISION failed." >&2; exit 1; }
    echo "$2 built from $IF_REVISION"
}

case "$1" in
    pin)
        commit="$(git -C "$repository" rev-parse --verify "${2:-HEAD}^{commit}")" || exit 1
        echo "$commit" > rollout-revision
        echo "The bridge, iter and the relay will be built from:"
        git -C "$repository" log --format='    %H%n    %s' -1 "$commit"
        exit 0 ;;
    down)
        $compose down
        exit 0 ;;
    reset)
        $compose down -v
        sed -i '/^BRIDGE_START_HEIGHT=/d' .env
        exit 0 ;;
    bridge)
        require_keys
        # The bridge never serves request records below BRIDGE_START_HEIGHT. It is
        # set once per chain, to the height above the last finalized block when
        # the bridge is first started, so that requests left on chain by earlier
        # experiments are not sent to the provider. A request that was submitted
        # earlier and is finalized later still lies above it: check with
        # shard/show-records.sh before entering the key. Later starts keep the value.
        if ! grep -q '^BRIDGE_START_HEIGHT=' .env; then
            height=$(curl -fsS http://127.0.0.1:40453/api/last-finalized-block |
                     sed -n 's/.*"blockNumber":\([0-9]*\).*/\1/p')
            [ -n "$height" ] || { echo "Could not read the last finalized block from the observer." >&2; exit 1; }
            printf '\nBRIDGE_START_HEIGHT=%s\n' "$((height + 1))" >> .env
        fi
        build chain_llm/Dockerfile if-bridge
        # The accounts of iter's, the bridge's and the owner's keys pay for their deploys. They
        # are funded from the account of the development key in row 2 of
        # keys.txt ("public key,private key,address"), which holds funds from genesis.
        sed -n '2p' resources/keys.txt | cut -d, -f2 > funding.key
        docker run --rm --network host -v "$PWD/funding.key:/run/funding.key:ro" --entrypoint python if-bridge \
            -m chain_llm.fund --from-key-file /run/funding.key \
            --to-public-key "$ITER_PUBLIC_KEY" --to-public-key "$BRIDGE_PUBLIC_KEY" \
            --to-public-key "$OWNER_PUBLIC_KEY"
        $compose up -d bridge
        # use-provider.sh names the helper for the provider it chose.
        [ -n "$IF_SWITCHING_PROVIDER" ] ||
            echo "The bridge is waiting for the provider key. Run shard/enter-provider-key.sh in your own terminal."
        exit 0 ;;
    iter)
        # iter sends its first request as soon as it starts. A request finalized
        # before the bridge's first start lies below the bridge's start height
        # and is never answered, and iter would wait for it indefinitely.
        if [ "$(docker inspect -f '{{.State.Running}}' rnode.bridge 2>/dev/null)" != true ]; then
            echo "Start the bridge first: shard/up.sh bridge" >&2
            exit 1
        fi
        require_keys
        build shard/iter.Dockerfile if-iter
        $compose up -d iter
        echo "iter is running. Use it with: docker attach rnode.iter   (leave with Ctrl-p Ctrl-q)"
        exit 0 ;;
    telegram)
        build chat_relay/Dockerfile if-telegram-relay
        $compose up -d telegram
        echo "The relay is waiting for the bot token. Run shard/enter-telegram-token.sh in your own terminal."
        exit 0 ;;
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
