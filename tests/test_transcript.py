"""Offline test of the transcript tool with an export file of made-up records."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from chain_llm import records, transcript

SYSTEM = {"role": "system", "content": "the system prompt"}
TASK = {"role": "user", "content": "[terminal] what is in the directory?"}
CALL = {"role": "assistant", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "shell", "arguments": '{"cmd": "ls"}'}}]}
RESULT = {"role": "tool", "tool_call_id": "1", "content": "SUCCESS, RETURN: notes.txt"}
NOTE = {"role": "user", "content": "[NO ADDITIONAL USER INPUT. CONTINUE THE CURRENT USER TASK.]"}


def completion(message, cost):
    return json.dumps({"model": "qwen/test", "provider": "TestProvider", "choices": [{"message": message}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": cost}}).encode()


class TranscriptTests(unittest.TestCase):
    def run_tool(self, rows, *options):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        export = Path(work.name) / "export.jsonl"
        export.write_text("".join(json.dumps(row) + "\n" for row in rows))
        out = io.StringIO()
        with patch.object(sys, "argv", ["transcript", "--export-file", str(export), *options]), redirect_stdout(out):
            transcript.main()
        return out.getvalue()

    def rows(self):
        def request(deploy_id, attempt, messages):
            body = json.dumps({"model": "qwen/test", "messages": messages}).encode()
            return {"deploy_id": deploy_id, "signer": "iter", "record": records.request_record("s1", attempt, body)}

        def response(deploy_id, request_id, attempt, body, outcome="answered", status=200):
            return {"deploy_id": deploy_id, "signer": "bridge",
                    "record": records.response_record(request_id, "s1", attempt, outcome, status, body)}

        say = {"role": "assistant", "content": None, "reasoning": "the file is notes.txt", "tool_calls": [
            {"id": "2", "type": "function", "function": {"name": "send", "arguments": '{"channel": "terminal", "content": "It holds notes.txt"}'}}]}
        return [request("a1", 1, [SYSTEM, TASK]), response("b1", "a1", 1, completion(CALL, 0.001)),
                request("a2", 2, [SYSTEM, TASK, CALL, RESULT, NOTE]), response("b2", "a2", 2, completion(say, 0.002)),
                request("a3", 3, [SYSTEM, TASK, CALL, RESULT, say]), response("b3", "a3", 3, b"rate limited", "answered", 429),
                request("a4", 4, [SYSTEM, TASK, CALL, RESULT, say])]

    def test_each_attempt_shows_only_what_is_new(self):
        text = self.run_tool(self.rows())
        self.assertEqual(text.count("[terminal] what is in the directory?"), 1)   # the task, once
        self.assertEqual(text.count("SUCCESS, RETURN: notes.txt"), 1)             # the tool result, once
        self.assertIn('model calls shell: {"cmd": "ls"}', text)
        self.assertIn("iter says on terminal: It holds notes.txt", text)
        self.assertIn("to the model: [NO ADDITIONAL USER INPUT", text)
        self.assertIn("qwen/test via TestProvider · 10 tokens in, 2 out", text)
        self.assertIn("outcome answered, HTTP 429] rate limited", text)
        self.assertIn("[no response record]", text)
        self.assertIn("4 attempts in this session; cost reported by the provider: $0.003000", text)
        self.assertNotIn("the system prompt", text)
        self.assertNotIn("the file is notes.txt", text)

    def test_options(self):
        text = self.run_tool(self.rows(), "--system", "--reasoning")
        self.assertEqual(text.count("system prompt: the system prompt"), 1)
        self.assertIn("model's reasoning: the file is notes.txt", text)
        self.assertIn("no request records found", self.run_tool(self.rows(), "--session", "other"))

    def test_long_text_is_shortened_unless_full(self):
        rows = self.rows()
        long_task = dict(TASK, content="x" * 5000)
        body = json.dumps({"messages": [SYSTEM, long_task]}).encode()
        rows[0]["record"] = records.request_record("s1", 1, body)
        self.assertIn("3500 more characters; use --full", self.run_tool(rows))
        self.assertIn("x" * 5000, self.run_tool(rows, "--full"))


def user(text):
    return {"role": "user", "content": text}


class ChangedWindowTests(TranscriptTests):
    """Iter trims and rewrites its history, so a request is not always the previous one plus a tail."""
    def session(self, *windows, answers=()):
        rows = []
        for attempt, window in enumerate(windows, 1):
            body = json.dumps({"messages": [SYSTEM, *window]}).encode()
            rows.append({"deploy_id": f"a{attempt}", "signer": "iter",
                         "record": records.request_record("s1", attempt, body)})
        for attempt, message in answers:
            rows.append({"deploy_id": f"b{attempt}", "signer": "bridge",
                         "record": records.response_record(f"a{attempt}", "s1", attempt, "answered", 200,
                                                           completion(message, 0))})
        return self.run_tool(rows, "--full")

    def test_an_input_kept_across_a_trim_is_printed_once(self):
        text = self.session([user("first"), user("retained")], [user("retained"), user("last")])
        self.assertEqual(text.count("to the model: retained"), 1)
        self.assertEqual(text.count("to the model: first"), 1)
        self.assertEqual(text.count("to the model: last"), 1)
        self.assertIn("1 earlier message is no longer in this request", text)

    def test_a_long_history_trimmed_at_the_front_prints_only_the_tail(self):
        old = [user(f"m{n}") for n in range(10)]
        text = self.session(old, old[6:] + [user("new")])
        for n in range(10):
            self.assertEqual(text.count(f"to the model: m{n}\n"), 1)
        self.assertIn("6 earlier messages are no longer in this request", text)

    def test_the_same_text_sent_twice_is_printed_twice_and_said_to_be_equal(self):
        text = self.session([user("again")], [user("again"), user("again")])
        self.assertEqual(text.count("to the model: again"), 2)
        self.assertEqual(text.count("equal to another message in view"), 1)

    def test_an_unchanged_window_prints_nothing_new(self):
        text = self.session([user("one")], [user("one")])
        self.assertEqual(text.count("to the model: one"), 1)
        self.assertNotIn("no longer in this request", text)

    def test_a_message_rewritten_in_place_is_printed_as_new(self):
        text = self.session([user("draft"), user("kept")], [user("final"), user("kept")])
        self.assertEqual(text.count("to the model: final"), 1)
        self.assertEqual(text.count("to the model: kept"), 1)
        self.assertIn("1 earlier message is no longer in this request", text)

    def test_an_answer_echoed_in_the_next_request_is_not_printed_again(self):
        text = self.session([TASK], [TASK, CALL, RESULT], answers=[(1, CALL)])
        self.assertEqual(text.count("model calls shell"), 1)
        self.assertNotIn("not seen in any response", text)

    def test_an_answer_that_exists_only_in_a_later_request_is_printed(self):
        text = self.session([TASK], [TASK, CALL, RESULT])
        self.assertIn("[no response record]", text)
        self.assertEqual(text.count("model calls shell"), 1)
        self.assertIn("not seen in any response", text)

    def test_a_trim_with_a_rewrite_between_equal_messages_carries_the_most(self):
        """Codex's case: drop A from A B C A, rewrite C to D, append E. B and the last A are carried."""
        text = self.session([user(x) for x in "ABCA"], [user(x) for x in "BDAE"])
        for letter, copies in (("A", 2), ("B", 1), ("C", 1), ("D", 1), ("E", 1)):
            self.assertEqual(text.count(f"to the model: {letter}\n"), copies, letter)
        self.assertIn("2 earlier messages are no longer in this request", text)

    def test_the_alignment_carries_as_many_messages_as_any_alignment_can(self):
        import itertools
        import random
        random.seed(7)
        for _ in range(300):
            before = [user(random.choice("AB")) for _ in range(random.randint(0, 6))]
            now = [user(random.choice("AB")) for _ in range(random.randint(0, 6))]
            new, gone = transcript.what_is_new(before, now)
            carried = len(now) - len(new)
            self.assertEqual(gone, len(before) - carried)
            best = max(size for size in range(min(len(before), len(now)) + 1)
                       if any([before[i] for i in picked] == [now[j] for j in chosen]
                              for picked in itertools.combinations(range(len(before)), size)
                              for chosen in itertools.combinations(range(len(now)), size)))
            self.assertEqual(carried, best, (before, now))

    def test_an_answer_saved_with_iter_s_note_is_the_same_answer(self):
        """Iter appends its nondelivery note to the model's text before saving the answer."""
        answer = dict(CALL, content="reading")
        saved = dict(answer, content="reading" + transcript.NOT_DELIVERED_NOTE)
        text = self.session([TASK], [TASK, saved, RESULT], answers=[(1, answer)])
        self.assertEqual(text.count("model calls shell"), 1)
        self.assertNotIn("not seen in any response", text)

    def test_the_note_is_the_one_in_iter_s_source(self):
        source = (Path(__file__).resolve().parents[1] / "iter" / "iter.py").read_text()
        self.assertIn(json.dumps(transcript.NOT_DELIVERED_NOTE)[1:-1], source)

    def test_an_answer_saved_with_fewer_tool_calls_is_the_same_answer(self):
        """Iter keeps only the first tool calls of an answer."""
        second = {"id": "9", "type": "function", "function": {"name": "other", "arguments": "{}"}}
        answer = dict(CALL, tool_calls=CALL["tool_calls"] + [second])
        text = self.session([TASK], [TASK, CALL, RESULT], answers=[(1, answer)])
        self.assertEqual(text.count("model calls shell"), 1)
        self.assertNotIn("not seen in any response", text)

    def test_an_answer_saved_with_other_text_is_not_taken_for_the_response(self):
        answer = dict(CALL, content="reading")
        saved = dict(answer, content="reading, and something the response did not say")
        text = self.session([TASK], [TASK, saved, RESULT], answers=[(1, answer)])
        self.assertEqual(text.count("model calls shell"), 2)
        self.assertIn("not seen in any response", text)

    def test_one_response_accounts_for_one_of_two_equal_answers_in_the_history(self):
        text = self.session([TASK], [TASK, CALL, RESULT], [TASK, CALL, RESULT, CALL], answers=[(1, CALL)])
        self.assertEqual(text.count("model calls shell"), 2)
        self.assertEqual(text.count("not seen in any response"), 1)

    def test_two_responses_account_for_two_equal_answers(self):
        text = self.session([TASK], [TASK, CALL, RESULT], [TASK, CALL, RESULT, CALL], answers=[(1, CALL), (2, CALL)])
        self.assertEqual(text.count("model calls shell"), 2)
        self.assertNotIn("not seen in any response", text)

    def test_the_line_about_equal_messages_is_printed_only_before_a_printed_message(self):
        text = self.session([TASK], [TASK, CALL, RESULT], [TASK, CALL, RESULT, CALL, RESULT],
                            answers=[(1, CALL), (2, CALL)])
        lines = text.splitlines()
        for number, line in enumerate(lines):
            if "equal to another message in view" in line:
                self.assertRegex(lines[number + 1], r"^  (to the model|tool result|\[an answer)", line)

    def test_the_first_request_prints_its_whole_window(self):
        text = self.session([user("a"), user("b")])
        self.assertIn("to the model: a", text)
        self.assertIn("to the model: b", text)


if __name__ == "__main__":
    unittest.main()
