"""Relay between a Telegram bot and iter.

The relay is the only program that holds the bot token. It fetches the
messages people write to the bot from Telegram and keeps them in memory until
iter asks for them, and it posts iter's replies to Telegram. iter talks to the
relay over plain HTTP on the network the two containers share
(see iter/channels/telegram.py):

    GET  /receive   JSON array of the messages received since the last call,
                    each a line of text "<sender>[ in <group title>]: <text>"
    POST /send      the body is the text to post; it goes to the chat of the
                    newest message that iter has fetched with /receive. iter
                    fetches at the start of a step and while it waits, not
                    while it works, so a message that arrives from another
                    chat during a step does not take that step's reply.

Anyone who writes to the bot is passed on to iter: private chats, groups the
bot is a member of, and channels in which the bot is an administrator. Only
text messages are passed on. Nothing is stored on disk: messages that iter has not fetched are
lost when the relay stops.

Usage:
    python telegram_relay.py --token-file FILE [--port 8090] [--api-url https://api.telegram.org]
"""
import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LONG_POLL_SECONDS = 25      # how long Telegram holds a getUpdates request open when nothing has arrived
MESSAGE_CHARACTERS = 4096   # Telegram's limit for one message
UNFETCHED_MESSAGES = 200    # older messages are dropped if iter does not fetch for a long time


class Relay:
    def __init__(self, api_url, token):
        self.methods_url = f"{api_url}/bot{token}/"
        self.lock = threading.Lock()
        self.inbox = deque(maxlen=UNFETCHED_MESSAGES)
        self.reply_chat = None      # ID of the chat of the newest message passed on to iter
        self.next_update = 0        # lowest Telegram update ID not yet received

    def call(self, method, wait_seconds, **fields):
        """Calls a Telegram Bot API method and returns its result. Error messages
        never include the URL, because the URL holds the token."""
        request = urllib.request.Request(self.methods_url + method, data=json.dumps(fields).encode(),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=wait_seconds) as reply:
                return json.load(reply)["result"]
        except urllib.error.HTTPError as error:
            try:
                description = json.load(error).get("description", "")
            except ValueError:
                description = ""
            raise RuntimeError(f"Telegram {method} failed: HTTP {error.code} {description}") from None
        except OSError as error:
            raise RuntimeError(f"Telegram {method} failed: {type(error).__name__}") from None

    def fetch(self):
        """Asks Telegram once for new messages and adds the text messages to the inbox."""
        updates = self.call("getUpdates", LONG_POLL_SECONDS + 10, offset=self.next_update,
                            timeout=LONG_POLL_SECONDS, allowed_updates=["message", "channel_post"])
        for update in updates:
            self.next_update = update["update_id"] + 1
            # Telegram reports a post in a channel as "channel_post", everything else as "message".
            message = update.get("message") or update.get("channel_post") or {}
            if not message.get("text"):
                continue
            # A channel post has no sender; it carries the author's signature if the channel shows signatures.
            sender = message.get("from") or {}
            name = sender.get("username") or sender.get("first_name") or message.get("author_signature") or "unknown"
            title = message["chat"].get("title")  # groups and channels have a title; a private chat has none
            with self.lock:
                self.inbox.append((message["chat"]["id"], f"{name}{' in ' + title if title else ''}: {message['text']}"))

    def take(self):
        with self.lock:
            messages = list(self.inbox)
            self.inbox.clear()
            if messages:
                self.reply_chat = messages[-1][0]
        return [text for _, text in messages]

    def send(self, text):
        with self.lock:
            chat = self.reply_chat
        if chat is None:
            raise RuntimeError("no message has been passed on to iter since the relay started, so there is no chat to answer")
        for start in range(0, len(text), MESSAGE_CHARACTERS):
            self.call("sendMessage", 30, chat_id=chat, text=text[start:start + MESSAGE_CHARACTERS])


def handler_for(relay):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/receive":
                return self.reply(404, b"")
            self.reply(200, json.dumps(relay.take()).encode())

        def do_POST(self):
            if self.path != "/send":
                return self.reply(404, b"")
            text = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace")
            try:
                relay.send(text)
            except RuntimeError as error:
                return self.reply(502, str(error).encode())
            self.reply(200, b"")

        def log_message(self, *arguments):
            pass  # iter asks every second; one log line per request would hide everything else

    return Handler


def wait_for_token(path):
    """Returns the bot token once the file holds one. The token is entered by
    hand after the relay has started, so the file is absent or empty at first."""
    announced = False
    while not (path.exists() and path.read_text().strip()):
        if not announced:
            print(f"waiting for the bot token to be written to {path}", flush=True)
            announced = True
        time.sleep(1)
    print("bot token read", flush=True)
    return path.read_text().strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--api-url", default="https://api.telegram.org")
    arguments = parser.parse_args()
    relay = Relay(arguments.api_url, wait_for_token(arguments.token_file))
    bot = relay.call("getMe", 30)  # fails here, with Telegram's reason, if the token is wrong
    print(f"connected to Telegram as @{bot.get('username')}", flush=True)
    server = ThreadingHTTPServer(("0.0.0.0", arguments.port), handler_for(relay))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while True:
        try:
            relay.fetch()
        except RuntimeError as error:
            print(error, file=sys.stderr, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
