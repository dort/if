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
    if ! printf '%s\n' "$containers" | grep -qxF "$container"; then
        echo "$container: no such container"
        continue
    fi
    # One inspection gives the revision, the state and the start time, and its failure is not hidden.
    line=$(docker inspect -f '{{index .Config.Labels "if.revision"}}|{{.State.Status}}|{{.State.StartedAt}}' "$container") ||
        { echo "$container: exists, and docker could not inspect it" >&2; exit 1; }
    revision=${line%%|*}
    rest=${line#*|}
    echo "$container: ${revision:-unrecorded} (${rest%%|*} since ${rest#*|})"
done
