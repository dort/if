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


if __name__ == "__main__":
    unittest.main()
