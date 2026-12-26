"""Offline tests of the Telegram relay with Telegram's replies simulated."""
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "chat_relay"))
import telegram_relay  # noqa: E402

TOKEN = "123456:secret-token"


def update(update_id, chat, text=None, title=None, username="alice"):
    message = {"chat": {"id": chat}, "from": {"username": username}}
    if title:
        message["chat"]["title"] = title
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.relay = telegram_relay.Relay("https://api.telegram.org", TOKEN)
        self.requests = []
        self.results = []
        self.enterContext(patch("urllib.request.urlopen", side_effect=self.telegram))

    def telegram(self, request, timeout):
        self.requests.append((request.full_url.rsplit("/", 1)[1], json.loads(request.data)))
        result = self.results.pop(0) if self.results else True
        if isinstance(result, Exception):
            raise result
        return io.BytesIO(json.dumps({"ok": True, "result": result}).encode())

    def test_text_messages_are_passed_on_and_confirmed(self):
        self.results = [[update(7, 11, "hello"), update(8, 22, title="Team", username="bob"),
                         update(9, 22, "status?", title="Team", username="bob")], []]
        self.relay.fetch()
        self.assertEqual(self.relay.take(), ["alice: hello", "bob in Team: status?"])
        self.assertEqual(self.relay.take(), [])
        self.relay.fetch()
        self.assertEqual(self.requests[1][1]["offset"], 10)  # tells Telegram that updates up to 9 arrived

    def test_channel_posts_are_passed_on(self):
        signed = {"update_id": 3, "channel_post": {"chat": {"id": -100, "title": "News"}, "author_signature": "Carol", "text": "hello"}}
        unsigned = {"update_id": 4, "channel_post": {"chat": {"id": -100, "title": "News"}, "text": "again"}}
        self.results = [[signed, unsigned]]
        self.relay.fetch()
        self.assertEqual(self.requests[0][1]["allowed_updates"], ["message", "channel_post"])
        self.assertEqual(self.relay.take(), ["Carol in News: hello", "unknown in News: again"])
        self.relay.send("answer")
        self.assertEqual(self.requests[-1], ("sendMessage", {"chat_id": -100, "text": "answer"}))

    def test_reply_goes_to_the_chat_iter_is_answering(self):
        """A reply went to the chat the most recent message came from. A message that arrived from another
        chat while iter was still working on the first one took the reply away from the chat that asked."""
        self.results = [[update(1, 11, "a question")], [update(2, 22, "something else")]]
        self.relay.fetch()
        self.assertEqual(self.relay.take(), ["alice: a question"])     # iter starts to work on it
        self.relay.fetch()                                             # another chat writes meanwhile
        self.relay.send("the answer")
        self.assertEqual(self.requests[-1], ("sendMessage", {"chat_id": 11, "text": "the answer"}))
        self.assertEqual(self.relay.take(), ["alice: something else"])  # iter fetches it: now that chat is answered
        self.relay.send("another answer")
        self.assertEqual(self.requests[-1], ("sendMessage", {"chat_id": 22, "text": "another answer"}))

    def test_reply_goes_to_the_latest_chat_in_pieces_of_4096_characters(self):
        self.results = [[update(1, 11, "first"), update(2, 22, "second")]]
        self.relay.fetch()
        self.relay.take()
        self.relay.send("a" * 5000)
        sent = [fields for method, fields in self.requests if method == "sendMessage"]
        self.assertEqual([(fields["chat_id"], len(fields["text"])) for fields in sent], [(22, 4096), (22, 904)])

    def test_reply_without_any_chat_fails(self):
        with self.assertRaisesRegex(RuntimeError, "no message has been passed on"):
            self.relay.send("hello")
        self.assertEqual(self.requests, [])

    def test_errors_do_not_reveal_the_token(self):
        url = f"https://api.telegram.org/bot{TOKEN}/getUpdates"
        refused = urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b'{"ok":false,"description":"Unauthorized"}'))
        self.addCleanup(refused.close)
        messages = []
        for failure in (refused, urllib.error.URLError(f"cannot reach {url}")):
            self.results = [failure]
            with self.assertRaises(RuntimeError) as caught:
                self.relay.fetch()
            self.assertTrue(caught.exception.__suppress_context__)  # the original error, which names the URL, is not printed
            messages.append(str(caught.exception))
        self.assertEqual(messages, ["Telegram getUpdates failed: HTTP 401 Unauthorized",
                                    "Telegram getUpdates failed: URLError"])

if __name__ == "__main__":
    unittest.main()
