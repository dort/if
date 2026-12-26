#!/bin/sh
# Shows what the owner has to do to end iter's present hold, if there is one.
#
# When iter holds (a model request with an unknown outcome that its own rule
# may not repeat, or a tool call that was running when iter was stopped), it
# tells its chats only that it is held. The command that ends the hold, with
# the request's ID and for a tool call its arguments, is written to a file in
# iter's work directory and shown here.
set -e
if docker exec rnode.iter test -e /work/hold.txt; then
    docker exec rnode.iter cat /work/hold.txt
else
    echo "iter is not held."
fi
