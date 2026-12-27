#!/bin/sh
# Shows which commit of this repository each running container was built from.
#
# shard/up.sh builds the bridge, iter and the relay from the one commit chosen
# with "shard/up.sh pin", from that commit's tracked files only, and records the
# commit in each image. An image built before 2026-12-27 has no record and shows
# "unrecorded".
containers=$(docker ps -a --format '{{.Names}}') ||
    { echo "Could not ask docker which containers exist; nothing is known about the revisions." >&2; exit 1; }
for container in rnode.bridge rnode.iter iter-telegram; do
    if ! printf '%s\n' "$containers" | grep -qx "$container"; then
        echo "$container: no such container"
        continue
    fi
    revision=$(docker inspect -f '{{index .Config.Labels "if.revision"}}' "$container") ||
        { echo "$container: exists, and docker could not inspect it" >&2; exit 1; }
    state=$(docker inspect -f '{{.State.Status}} since {{.State.StartedAt}}' "$container" | cut -c1-33)
    echo "$container: ${revision:-unrecorded} ($state)"
done
