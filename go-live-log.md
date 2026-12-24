# Go-live log

A record of the first live run, step by step, as the owner carries out
[go-live.md](go-live.md) with Claude. Each entry gives the step, the command
the owner ran, and what came back. Times are the owner's local time.
Secrets and full request bodies are never written here.

## 2026-12-24

| # | Step | Command | Result |
|---|---|---|---|
| 1 | Get the current code | `git pull` (in the `if` directory) | `Already up to date.` |
| 2 | Check containers | `docker ps -a --format '{{.Names}}  {{.Status}}' \| grep -E '^(rnode\.\|iter-telegram \|fake-provider )'` | Owner reports eight lines, all `rnode.`, all healthy |
| 3 | Check leftover volumes | `docker volume ls --format '{{.Name}}' \| grep -E '_(iter-work\|bridge-state)$'` | Printed nothing: no leftover volumes |
| 4 | Check the signing keys | `ls ../learning_mcp/iterfly-keys` | All four key files and the README are listed |
| 5 | OpenRouter key | none | Owner uses a key they already have; no new key created |
| 6 | Start the bridge | `shard/up.sh bridge` | Image built; both signing accounts already funded (balances of about 10^15); `rnode.bridge` started and waiting for the key. Took under a second. |
| 7 | Check that no request is waiting | `shard/show-records.sh` | `0 request records, 0 without a response record, read from block 21789 through block 21798` |
| 8 | Give the key to the bridge | `shard/enter-provider-key.sh` | Destination shown: `https://openrouter.ai/api/v1/chat/completions`. `Key written to the bridge container.` |
| 9 | Confirm the bridge read the key | `docker logs rnode.bridge` | `waiting for the provider key ...` then `provider key read` |
| 10 | Start iter | `shard/up.sh iter` | Image built; `rnode.iter` started; `iter is running.` |
| 11 | See the first call on chain | `shard/show-records.sh` (about two minutes after step 10) | First look, under a minute after iter started: session `f256bbc7-6bb9-45a2-b4f1-b9bf389ca84c`, attempt 1, request `3044022066dc2849` (3453 bytes) finalized, no response record yet |
| 12 | Look again for the answer | `shard/show-records.sh` | **First live answer.** Attempt 1: request `3044022066dc2849` (3453 bytes), response `30440220144aeb89`, outcome answered, HTTP 200 (1624 bytes). 1 request record, 0 without a response. |
| 13 | Open iter's interface and give the first task | `docker attach rnode.iter` | Attached. After its first call iter went to standby for up to 720 s. Task typed at 09:44:42 (interface time) and picked up at 09:44:43. First call took 52.3 s (1926 tokens in, 53 out) and asked for the shell tool; the tool returned `shard-check-47`. Second call started 09:45:37. |
| 14 | Wait for iter's reply and `nop` | watch the interface | **First task passed.** Call 2 (44.2 s, 2063 tokens in, 66 out): `send` with "The shell tool ran `printf 'shard-check-47\\n'` once, and it printed exactly: shard-check-47". Call 3 (48.3 s, 2217 in, 15 out): `nop`. Standby for up to 720 s from 09:47:10. The screen also showed iter's own first call at 09:41:43 (44.6 s, 941 in, 104 out): a shell command listing its work directory. |
| 15 | Confirm all four calls are on chain | `shard/show-records.sh` (in another terminal window) | **All four calls on chain.** Attempts 1 to 4 of session `f256bbc7-6bb9-45a2-b4f1-b9bf389ca84c`: requests `3044022066dc2849` (3453 bytes), `30440220167d1a24` (7109), `30440220566b8ecd` (7873), `3045022100d68123` (8442); responses `30440220144aeb89`, `3044022001f16807`, `3044022011bc978c`, `30440220489aa033`; each answered with HTTP 200. 4 request records, 0 without a response, no inconsistency, blocks 21789 to 21897. |
| 16 | Compare with OpenRouter's Activity page | none | **Skipped.** The key was issued to the owner by someone else; the owner has no access to that OpenRouter account. The on-chain records have therefore not been compared with an independent source, and cost and credit limit are not visible to the owner. |

### Telegram

| # | Step | Command | Result |
|---|---|---|---|
| 17 | Create the bot | in Telegram, with `@BotFather` | Bot created; username `@iterfly_bot` |
| 18 | Start the relay | `shard/up.sh telegram` | Image built; `iter-telegram` started and waiting for the token |
| 19 | Give the token to the relay | `shard/enter-telegram-token.sh` | Destination shown: `https://api.telegram.org`. `Token written to the relay container.` |
| 20 | Confirm the relay connected | `docker logs iter-telegram` | `connected to Telegram as @iterfly_bot` (first contact with the real Telegram service) |
| 21 | Write to the bot | in Telegram, a message to `@iterfly_bot` | **Working.** Owner reports that a message to `@iterfly_bot` reached iter and the reply arrived in Telegram (first exchange through the real Telegram service; no output pasted) |
| 22 | Add channel support to the relay | (Claude) change to `chat_relay/telegram_relay.py` | The relay now also asks Telegram for channel posts. Offline tests pass (28). Not yet running: the owner must restart the relay. |
| 23 | Restart the relay with the change | `shard/up.sh telegram` | Not done: the owner chose a group, which the running relay already supports |
| 24 | Add the bot to the group `Fun-with-gpus` | in Telegram: group name, Add Members, `@iterfly_bot` | **Working.** Owner reports the bot is alive in `Fun-with-gpus` |

### State at the end of the walk-through

Running: the shard (eight containers), `rnode.bridge` with the OpenRouter
key, `rnode.iter`, and `iter-telegram` with the bot token. iter answers in
its terminal interface, in private chats with `@iterfly_bot` and in the group
`Fun-with-gpus`, and idles at 4 to 5 model calls per hour.

Open points:

- The on-chain records were not compared with OpenRouter's Activity page
  (step 16).
- The channel-post change to the relay (step 22) is in the code but not in
  the running relay.
- Both secrets are lost when their containers restart, including after a
  reboot, and must be entered again.
