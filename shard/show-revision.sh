#!/bin/sh
# Shows which revision of this repository each running container was built from.
#
# shard/up.sh records the commit in every image it builds. An image built
# before 2026-12-27 has no record and shows "unrecorded"; an image built from a
# checkout with uncommitted changes says so after the commit.
for container in rnode.bridge rnode.iter iter-telegram; do
    revision=$(docker inspect -f '{{index .Config.Labels "if.revision"}}' "$container" 2>/dev/null) ||
        { echo "$container: not present"; continue; }
    started=$(docker inspect -f '{{.State.StartedAt}}' "$container" | cut -c1-19)
    echo "$container: ${revision:-unrecorded}, started ${started}Z"
done
