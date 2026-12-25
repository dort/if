#!/bin/sh
# Tells the running iter to give up a model request whose outcome on chain is
# "unknown" or "rejected", and to ask again for the same step.
#
# iter never drops such a request by itself for self-chosen work: the provider
# may have been paid for it, and asking again may pay a second time. It waits,
# with its container still running, until this script is run. iter then stores
# a supersede record on chain that names the old request (reason
# "file-request"), and only after that record is finalized does it send a new
# request. The bridge never sends a superseded request to the provider.
#
# For work on a user's task iter supersedes once by itself (reason
# "blocked-user-task" or "new-user-input"); this script is needed there only
# if the repeated request ends the same way.
#
# The script only creates an empty file in iter's work directory. iter's own
# shell tool could create the same file, so the reason "file-request" in the
# record is not proof of who asked.
set -e
docker exec rnode.iter touch /work/supersede_attempt
echo "Requested. iter records the supersede on chain within a few seconds; see shard/show-records.sh."
