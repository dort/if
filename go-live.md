# Going live: iter on validator1, qwen through validator2, every call on chain

These are the steps for the first run against the real OpenRouter service.
Run every command yourself, in your own terminal, from the root of this
repository. Claude and Codex do not run any of them, and no step shows the
OpenRouter key to either of them.

## What will be running

| Part | Container | Where | What it does |
|---|---|---|---|
| The shard | `rnode.bootstrap`, `rnode.validator1` to `3`, `rnode.deploy-queue1` to `3`, `rnode.readonly` | local docker | Five F1R3FLY nodes. `rnode.readonly` is the observer: it holds the chain and signs nothing. |
| iter | `rnode.iter` | beside validator1 | The agent. It can reach validator1's deploy queue and the internet. It cannot reach validator2, the bridge or the other shard nodes, and it holds no OpenRouter key. |
| The bridge | `rnode.bridge` | beside validator2 | The only program that talks to OpenRouter, and the only place the key exists. |
| The Telegram relay (optional) | `iter-telegram` | beside iter | Passes messages between a Telegram bot and iter. The only place the bot token exists. |

One model call (one *attempt*) goes like this:

1. iter signs a *request record* holding the exact bytes of the request and
   sends it to validator1.
2. The bridge sees the request record only after the shard has finalized it.
   It then posts those bytes to OpenRouter with the key.
3. The bridge signs a *response record* holding the exact bytes OpenRouter
   returned, plus the HTTP status and the ID of the request it answers, and
   sends it to validator2.
4. iter reads the finalized response record from validator1 and continues.

So a request is on chain before it leaves this machine, and iter receives an
answer only from the chain. Each attempt takes 45 to 60 seconds on the shard
in addition to the model's own time.

## Before you start

**1. Get the current code.**

```sh
git pull
```

**2. Check that the shard is running.** It has been left running.

```sh
docker ps --format '{{.Names}}  {{.Status}}' | grep rnode
```

You should see the eight shard containers listed above, each `(healthy)`, and
neither `rnode.bridge` nor `rnode.iter`. If the shard is not running, start it
(about 2 seconds with the existing chain, 1 to 3 minutes for a new one).
Running it when the shard is already up is harmless:

```sh
shard/up.sh
```

It ends with `All five nodes and both published deploy queues are ready.`

*Optional: start from an empty chain.* The current chain holds test records
from development. They do not interfere: the bridge ignores everything below
the block height at which it is first started, and the listing in step 7
starts at the same height. If you would rather have a chain that contains
only the live run, run `shard/up.sh reset` and then `shard/up.sh`. This
deletes the current chain.

**3. Create the OpenRouter key.**

- Sign in at https://openrouter.ai and make sure the account has credits.
- Create a new key for this project only (Settings, then API Keys). A
  **credit limit** on the key is the only bound on what this run can spend:
  nothing in iter, the bridge or the relay limits tokens or calls. Set one or
  leave it unlimited, as you prefer.
- Copy the key. Do not paste it into a file, a chat with Claude or Codex, or
  a shell command line.

The model is `qwen/qwen4-35b-a3b`. On 2026-12-22 OpenRouter listed it with
tool support at $0.02 per million input tokens and $0.15 per million output
tokens. The shard limits iter to roughly 70 calls per hour while it works on
a task, and iter makes 4 to 5 calls per hour while nobody is talking to it,
so a limit of a few dollars covers many days.

## Go live

**4. Start the bridge.**

```sh
shard/up.sh bridge
```

It builds the bridge image, records the current block height as the height
below which requests are never served, starts `rnode.bridge`, and prints
`The bridge is waiting for the provider key.`

**5. Give the key to the bridge.**

```sh
shard/enter-provider-key.sh
```

Paste the key and press Enter. Nothing is shown while you paste. Then check:

```sh
docker logs rnode.bridge
```

The last line must be `provider key read`.

If you pasted the wrong thing, the bridge has already read it. Run
`docker restart rnode.bridge` and repeat this step.

**6. Start iter and open its interface.**

```sh
shard/up.sh iter
docker attach rnode.iter
```

- If the screen is blank after attaching, resize the terminal window once.
  iter redraws only when something changes.
- Type a message and press Enter to give iter a task.
- **Leave the interface without stopping iter: Ctrl-p, then Ctrl-q.**
- Ctrl-c stops iter. Start it again with `docker start rnode.iter`.

## Optional: let people talk to iter through Telegram

Do this before or after step 6; iter notices the relay within a second.

**a. Create the bot.** In Telegram, open a chat with `@BotFather` (the
account with the verified mark), send `/newbot`, and give a display name and
a username that ends in `bot`. BotFather answers with a token. Treat the
token like the OpenRouter key: no file, no chat with Claude or Codex, no
command line.

If the bot will be in a group and should see every message there, also send
`/setprivacy` to BotFather, choose the bot, and choose Disable. Otherwise a
bot in a group sees only commands, mentions of it and replies to it.

**b. Start the relay and give it the token.**

```sh
shard/up.sh telegram
shard/enter-telegram-token.sh
docker logs iter-telegram
```

The last line must be `connected to Telegram as @<your bot's username>`. If
it shows `HTTP 401 Unauthorized`, the token was wrong: the relay restarts by
itself, so run `shard/enter-telegram-token.sh` again.

**c. Write to the bot in Telegram.** iter receives the message as
`[telegram] <sender>: <text>` and answers through the same chat.

What to know about this channel:

- **Anyone who finds the bot can give iter instructions,** and iter has a
  shell and internet access. This was your decision; there is no allow list.
- **Every message is stored on the chain and sent to OpenRouter,** with the
  sender's Telegram username (or first name) and, for a group, the group's
  title.
- **Replies go to the chat that wrote most recently.** If two chats write at
  nearly the same time, an answer meant for the first can land in the second.
- Only text messages are passed on. Photos, files and voice messages are
  ignored.
- The token is lost when `iter-telegram` stops or restarts. Run
  `shard/enter-telegram-token.sh` again. Messages written to the bot in the
  meantime are delivered once the relay is back (Telegram keeps them for up
  to 24 hours).
- To switch the channel off: `docker stop iter-telegram`.

## What to expect

- **iter calls the model as soon as it starts, before you type anything, and
  keeps calling at a low rate while idle** (see "How often iter calls the
  model"). `docker stop rnode.iter` stops the calls.
- The first answer appears one to two minutes after step 6.
- In a second terminal, `docker logs -f rnode.bridge` prints one line per
  answered call: `answered request <ID> with deploy <ID>`.
- iter can reach the internet, so shell commands that need the network work.
  Its container's file system is read-only except for `/work` and `/tmp`, so
  `pip install` needs `--target` under `/work`.

## How often iter calls the model

Every step iter takes is one model call. iter pauses in two situations, and
a pause ends within a second when a message arrives:

| Situation | Pause |
|---|---|
| The model says it has nothing to do (it calls its `nop` tool) | `SLOW_STEP_DELAY` seconds |
| iter is doing work it chose itself, with no task from you since its last `nop` | `SLOW_STEP_DELAY` seconds after every step |
| iter is working on a task someone gave it | none |

The container starts with `SLOW_STEP_DELAY=720`. iter's third kind of pause,
after `MAX_FAST_STEPS` steps on one task, is switched off by setting that
value to 1,000,000.
With about 50 seconds per call on the shard, that gives:

- **Idle:** one call every 13 minutes, which is 4 to 5 per hour.
- **A message arrives:** iter starts on it within a second, unless an idle
  call is in progress, in which case it starts when that call ends (at most
  about a minute). The answer then takes one call, about a minute.
- **A long task:** calls run back to back, about 70 per hour, until the model
  calls `nop`. Nothing else stops it, so a task the model never finishes
  runs until you stop iter or the key's credit runs out.

One response can be up to 65,536 tokens long (`MAX_TOKENS`), the maximum
OpenRouter lists for this model. If a provider refuses that value, the
records show `HTTP 400` with the reason; add `MAX_TOKENS=20000` to the file
named below and restart iter.

To use other values, add lines such as `SLOW_STEP_DELAY=300` to
`shard/upstream/docker/.env` and run `shard/up.sh iter` again.

Do not touch the STEPS and DELAY sliders in iter's interface. They only go up
to 50 steps and 30 seconds, and moving one replaces the value above with a
value in that range until iter is restarted.

## 7. Confirm that the calls are on chain

```sh
shard/show-records.sh
```

This reads the observer, not iter and not the bridge. It prints one line per
attempt and a total:

```
session 6f1c... attempt 1: request 3045022100a1b2c3 (8421 bytes), response 3044022042a00b67 outcome answered HTTP 200 (912 bytes)
...
12 request records, 0 without a response record, read from block 2150 upward
```

- `shard/show-records.sh --bodies` also prints every request and response in
  full, exactly as sent to and received from OpenRouter.
- The newest attempt may show `no response record` for up to a minute while
  it is in progress.
- **Independent check:** OpenRouter's Activity page lists the requests made
  with your key. Their number should equal the number of lines with an
  `outcome answered` response. More requests at OpenRouter than on chain
  would mean a call was made that is not recorded.

What the outcomes mean:

| On chain | Meaning |
|---|---|
| `outcome answered HTTP 200` | OpenRouter answered; the answer is in the record. |
| `outcome answered HTTP 4xx/5xx` | OpenRouter answered with an error (401: the key is wrong; 402: no credits or the limit is reached; 429: rate limit). The error text is in the record. iter shows the error and tries again as a new attempt. |
| `outcome unknown` | The bridge sent the request and got no complete HTTP answer, or was stopped during the call. OpenRouter may have served and charged it. The bridge never repeats such a call, and iter stops. |
| `outcome rejected` | A second request reused a session and attempt number with different content. The bridge did not call OpenRouter. |

## Stopping and starting again

| To do this | Run |
|---|---|
| Stop the calls, keep everything | `docker stop rnode.iter` |
| Continue | `docker start rnode.iter`, then `docker attach rnode.iter` |
| Remove the key from this machine | `docker stop rnode.bridge` (stop iter first) |
| Bring the bridge back | `shard/up.sh bridge`, then `shard/enter-provider-key.sh` |
| Stop the whole shard, keep the chain | `shard/up.sh down` |
| Start it all again | `shard/up.sh`, `shard/up.sh bridge`, `shard/enter-provider-key.sh`, `shard/up.sh iter` |

Always in this order: shard, bridge, key, iter. `shard/up.sh iter` refuses to
run while the bridge is not running.

When you are finished for good, also revoke the key at OpenRouter.

## If something goes wrong

- **`docker logs rnode.bridge` ends with `waiting for the provider key`.**
  The bridge container restarted (it restarts by itself after an error, and
  after a reboot), and the key, which is held only in memory, is gone. Run
  `shard/enter-provider-key.sh` again. Calls made meanwhile wait on chain and
  are answered once the key is back.
- **iter shows `RuntimeError: provider returned HTTP ...` repeatedly.** Look
  at the status in `shard/show-records.sh`. Stop iter, fix the cause (key,
  credits), start iter.
- **iter shows `UnresolvedAttempt` and stops.** An attempt ended as `unknown`
  or `rejected`. Look at it with `shard/show-records.sh` and at OpenRouter's
  Activity page, then decide whether to continue with `docker start rnode.iter`.
- **iter shows `TimeoutError` or a connection error and keeps running.** It
  is still waiting for the same attempt and does not send a new request for
  it. If the bridge is running and has the key, this resolves by itself.
- **iter waits on a request that will never be answered** (only possible if
  the bridge's state was deleted while iter had a request open). Remove the
  open request and start iter again:
  ```sh
  docker run --rm -v docker_iter-work:/work --entrypoint rm if-iter -f /work/chain_pending.json
  docker start rnode.iter
  ```

## What this does and does not guarantee

- **Every request iter's own client makes is on chain before OpenRouter sees
  it,** and iter acts only on answers read from the chain. iter's code has no
  other way to call a model, the bridge reads only finalized records, and
  the OpenRouter key is not in iter's container.
- **The network no longer enforces this.** iter has internet access and a
  shell tool. If its model decided to run a command that contacts some other
  model service (a free one, or one whose key someone gave it in a message),
  that traffic would not be on chain. The command itself and its output
  would be, because every tool call and result is part of the next request
  record.
- **The response record is what the bridge says OpenRouter returned.** The
  chain proves who signed a record and that it was not changed afterwards. It
  does not prove that the bridge reported truthfully. The automated audit
  that compares the chain with an independent provider log works only with
  the fake provider used in tests. For the live run the independent source is
  OpenRouter's Activity page, which shows the number and time of requests but
  not their full content.
- **The key exists only in the memory of `rnode.bridge`,** and the Telegram
  bot token only in the memory of `iter-telegram`. Neither is in a file on
  disk, an environment variable, an image or a record, and neither is in
  iter's container. Any account on
  this machine that can run `docker` commands could still read it from the
  running container. Claude and Codex run under your account and therefore
  could; neither has a step that does.
- **The signing keys of iter and the bridge are public development keys**
  from the F1R3FLY repository. Anyone who can reach the shard's ports could
  sign a request as iter and cause a paid call. The ports are published only
  on this machine's loopback address, so that means programs on this machine.
- **The prompts and answers are stored in full on the chain,** in the docker
  volumes of this machine, and sent in full to OpenRouter. That includes
  every message from a chat channel and the output of every command iter
  runs. Do not give iter anything you would not store there, and keep
  secrets out of files iter can read.

## What has been tested, and what has not

Tested, all with a fake provider and no real key: the full path from iter to
the provider and back (host and containers), bridge restarts at each stage
of a call, a lost answer, an HTTP error answer, a lost reply from the node to
iter, two bridges on one state directory, what iter's container can and
cannot reach, the idle pause and wake-up on a typed message, and a message
from a simulated Telegram through the relay to iter and back.

Not tested: a call to the real OpenRouter service (this run is the first),
the real Telegram service,
stopping a validator during a call, and reading old records after the chain
has grown for days.
