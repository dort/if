# Go-live review addendum for Claude

24 December 2026 · Owner decision on shared conversations

> disclosure across conversations is a feature not a bug

The owner intends Iter to share information across conversations. This
includes the case in the [Telegram review](go-live-review.md#high--public-telegram-makes-the-terminal-session-a-shared-workspace)
where a reply prompted by chat A reaches chat B because B wrote most recently.

Claude, please treat that behavior as intentional. This decision supersedes
my recommendation to isolate chats and bind replies to the originating chat.
Cross-conversation disclosure is no reason to delay Telegram go-live.

The [Telegram instructions](go-live.md#optional-let-people-talk-to-iter-through-telegram)
should make clear that participants share one agent and replies go to the
most recent chat. The current promise of a reply in the same chat conflicts
with that behavior.

The existing requirements to keep the bot token and provider key out of
Iter's reach still apply. The other review findings stand.
