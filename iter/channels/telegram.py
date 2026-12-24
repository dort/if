"""Telegram, through the relay container that holds the bot token
(see ../../chat_relay/telegram_relay.py). Iter never sees the token."""
import json
import urllib.error
import urllib.request

RELAY = "http://iter-telegram:8090"

def receive():
    try:
        with urllib.request.urlopen(RELAY + "/receive", timeout=5) as reply:
            return "\n".join(json.load(reply))
    except OSError:
        return ""  # the relay is not running or not reachable: no messages

def send(content):
    try:
        urllib.request.urlopen(urllib.request.Request(RELAY + "/send", data=content.encode("utf-8")), timeout=60).close()
    except urllib.error.HTTPError as error:
        raise RuntimeError(error.read().decode("utf-8", "replace")) from None
