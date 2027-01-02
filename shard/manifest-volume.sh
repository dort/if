#!/bin/sh
# Takes the manifest of a Docker volume, or checks a volume against a saved
# manifest: every file with its kind, permission bits, size and SHA-256. See
# chain_llm/manifest.py for what equality covers and what it does not.
#
# The volume is mounted read-only in a container without network, whose root
# user may read every file and change none. Stop whatever writes to the
# volume first: a manifest of files that are changing describes no one state.
#
# Usage:
#   shard/manifest-volume.sh take VOLUME > MANIFEST
#   shard/manifest-volume.sh check VOLUME MANIFEST
#
# Exit status: 0 done (check: equal), 1 check found differences and printed
# them, 2 or more nothing was compared or taken. A volume that does not exist
# is refused: Docker would otherwise create an empty one under that name and
# its manifest would be that of an empty folder.
set -e
case "$1:$#" in
    take:2|check:3) ;;
    *) sed -n '2,17p' "$0" >&2; exit 2 ;;
esac
operation=$1 volume=$2 saved=$3
# A volume name, not a path or an option: Docker would mount a path as a folder of the host.
case "$volume" in
    ""|[!A-Za-z0-9]*|*[!A-Za-z0-9_.-]*) echo "not a volume name: $volume" >&2; exit 2 ;;
esac
docker volume inspect "$volume" >/dev/null 2>&1 || { echo "there is no volume named $volume" >&2; exit 2; }
docker image inspect if-iter >/dev/null 2>&1 || { echo "the image if-iter is missing; shard/up.sh builds it" >&2; exit 2; }
repository=$(cd "$(dirname "$0")/.." && pwd)
set -- docker run --rm --network none --read-only --user 0 --cap-drop ALL --cap-add DAC_READ_SEARCH \
    -v "$volume:/volume:ro" -v "$repository/chain_llm:/code/chain_llm:ro" -w /code
if [ "$operation" = take ]; then
    exec "$@" --entrypoint python if-iter -B -m chain_llm.manifest take /volume
fi
[ -f "$saved" ] || { echo "there is no file $saved" >&2; exit 2; }
saved=$(cd "$(dirname "$saved")" && pwd)/$(basename "$saved")
exec "$@" -v "$saved:/manifest:ro" --entrypoint python if-iter -B -m chain_llm.manifest check /volume /manifest
