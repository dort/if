#!/bin/sh
# The owner's command to end the hold on a model request whose outcome on
# chain is "unknown" or "rejected".
#
# After such an outcome iter makes no further model call, and the bridge sends
# no later request of iter's to the provider: the provider may have been paid
# for the request, and asking again may pay a second time. For work on a
# user's task iter ends the hold once by itself. In every other case it waits
# for this command.
#
# The command stores a supersede record on chain that names the request and
# is signed with the owner's key (shard/create-owner-key.sh). iter and the
# bridge read it there. Run again for the same request, it sends the same
# signed record and signs nothing new.
#
# Usage:
#   shard/supersede.sh REQUEST
# REQUEST is the full deploy ID of the request. shard/show-hold.sh prints this
# command with the ID filled in while iter is held, and so does the bridge's log
# (docker logs rnode.bridge) when it holds a later request.
set -e
[ -n "$1" ] || { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 1; }
exec "$(dirname "$0")/owner-record.sh" supersede "$1"
