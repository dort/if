#!/bin/sh
# The owner's command to settle a tool call that was running when iter stopped.
#
# iter marks each tool call as started before it runs it and as finished after.
# If it stops in between, it cannot know whether the call took effect: a
# message may have been sent, a command may have run. It does not run such a
# call a second time by itself (except the tools nop and tui_panel, unchanged
# from the shipped files, which are harmless to repeat). It waits, answers
# every message with a notice, and shard/show-hold.sh prints this command.
#
# Look at what the call was (the notice names the tool; iter's terminal shows
# its arguments) and at whether its effect is there, then say which it is:
#   ran           iter records the call as done, with no result, and goes on
#   did-not-run   iter runs the call
#
# Usage:
#   shard/resolve-tool-call.sh REQUEST CALL START ran|did-not-run
# REQUEST, CALL and START are printed by shard/show-hold.sh. START identifies that
# one start of the call, so a statement cannot be applied to a later start.
set -e
[ "$#" = 4 ] || { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 1; }
exec "$(dirname "$0")/owner-record.sh" tool-call "$@"
