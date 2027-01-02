"""Offline test of the transcript tool with an export file of made-up records."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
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


def archive(rows):
    """The rows as a raw export: one block for each row, one second apart from 2027-01-01 00:00:00 UTC."""
    lines = [dict(row, height=number, block=f"{number:064x}", time=1798761600000 + 1000 * number)
             for number, row in enumerate(rows, 1)]
    closing = {"export": 1, "records": len(lines), "from_height": 1, "tip_height": len(lines) + 1,
               "tip_block": "ff" * 32, "signers": {"iter-key": "iter", "bridge-key": "bridge"}}
    return "".join(json.dumps(line, sort_keys=True) + "\n" for line in lines + [closing])


class Tool(unittest.TestCase):
    def run_text(self, text, *options):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        export = Path(work.name) / "export.jsonl"
        export.write_text(text)
        out = io.StringIO()
        with patch.object(sys, "argv", ["transcript", "--export-file", str(export), *options]), redirect_stdout(out):
            transcript.main()
        return out.getvalue()

    def run_tool(self, rows, *options):
        return self.run_text(archive(rows), *options)


class TranscriptTests(Tool):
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
        self.assertIn("4 attempts in this session, 4 request records; cost reported in its 3 response records: $0.003000", text)
        self.assertNotIn("more than one response record", text)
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


class ArchiveTests(Tool):
    """The transcript is made from a raw export and from nothing less."""
    def rows(self):
        body = json.dumps({"messages": [SYSTEM, TASK]}).encode()
        return [{"deploy_id": "aa", "signer": "iter", "record": records.request_record("s1", 1, body)},
                {"deploy_id": "cc", "signer": "bridge",
                 "record": records.response_record("aa", "s1", 1, "answered", 200, completion(CALL, 0))}]

    def refused(self, text):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            self.run_text(text)
        self.assertEqual(stop.exception.code, 2)
        return err.getvalue()

    def test_each_attempt_and_response_is_printed_with_its_block_and_time(self):
        text = self.run_tool(self.rows())
        self.assertIn("--- attempt 1 · request aa · block 1 · 2027-01-01 00:00:01 UTC", text)
        self.assertIn("(response cc · block 2 · 2027-01-01 00:00:02 UTC · qwen/test via TestProvider", text)

    def test_the_transcript_begins_with_what_the_export_covers(self):
        text = self.run_tool(self.rows())
        self.assertIn("2 records from block 1 to the last finalized block 3", text.splitlines()[0])

    def test_a_file_in_the_old_form_without_a_closing_line_is_refused(self):
        old = "".join(json.dumps(row) + "\n" for row in self.rows())
        self.assertIn("not", self.refused(old))

    def test_a_cut_file_and_an_empty_file_are_refused(self):
        whole = archive(self.rows())
        for text in ("", whole[:len(whole) // 2], "".join(line + "\n" for line in whole.splitlines()[:-1])):
            self.refused(text)

    def test_ambiguous_requests_are_reported_and_not_shown_as_an_attempt(self):
        rows = self.rows()
        other = {"deploy_id": "aa", "signer": "iter", "record": records.request_record("s1", 1, b"{ }")}
        lines = [json.loads(line) for line in archive(rows).splitlines()]
        second = dict(lines[0], record=other["record"], ambiguous=True)
        lines[0]["ambiguous"] = True
        lines[-1]["records"] = 3
        text = self.run_text("".join(json.dumps(line, sort_keys=True) + "\n" for line in [lines[0], second] + lines[1:]))
        self.assertNotIn("--- attempt 1", text)
        self.assertIn("1 deploy stored more than one request record", text)
        self.assertIn("aa", text)
        self.assertIn("1 response record names a request that is not among these records", text)

    def test_a_response_that_disagrees_with_its_request_about_session_or_attempt_is_not_its_answer(self):
        """Codex's case: the join by deploy ID alone attributed such a response to the request."""
        for session, attempt in (("elsewhere", 1), ("s1", 2)):
            rows = self.rows()
            rows[1]["record"] = records.response_record("aa", session, attempt, "answered", 200, completion(CALL, 0.004))
            text = self.run_tool(rows)
            self.assertNotIn("model calls shell", text)
            self.assertIn("[no response record]", text)
            self.assertIn(f"response cc · block 2 · 2027-01-01 00:00:02 UTC names this request but says session "
                          f"{session}, attempt {attempt}", text)
            self.assertIn("cost reported in its 0 response records: $0.000000", text)
            self.assertIn("1 attempt has no completed response", text)
            self.assertIn("1 response record disagrees with the request it names about the session or the attempt",
                          text)

    def test_an_attempt_of_another_type_in_the_response_is_not_the_same_attempt(self):
        """Codex's case: true and 1.0 compare equal to 1."""
        for attempt in (True, 1.0, "1", None):
            rows = self.rows()
            rows[1]["record"] = dict(rows[1]["record"], attempt=attempt)
            text = self.run_tool(rows)
            self.assertNotIn("model calls shell", text, repr(attempt))
            self.assertIn("1 response record disagrees", text, repr(attempt))

    def test_a_field_absent_from_both_records_is_not_agreement(self):
        for field in ("session", "attempt"):
            rows = self.rows()
            for row in rows:
                row["record"] = {key: value for key, value in row["record"].items() if key != field}
            text = self.run_tool(rows)
            self.assertNotIn("model calls shell", text, field)
            self.assertNotIn("--- attempt", text, field)
            self.assertIn("1 request record has no well-formed session and attempt", text, field)
            self.assertIn("aa", text.split("no well-formed session and attempt")[1], field)

    def test_a_request_with_a_malformed_identity_is_not_grouped_with_a_well_formed_one(self):
        rows = self.rows()
        body = json.dumps({"messages": [SYSTEM, NOTE]}).encode()
        for attempt in (True, 1.0, "1", -1):
            bad = {"deploy_id": "zz", "signer": "iter", "record": dict(records.request_record("s1", 1, body), attempt=attempt)}
            text = self.run_tool(rows + [bad])
            self.assertIn("1 attempt in this session, 1 request record;", text, repr(attempt))
            self.assertNotIn("NO ADDITIONAL USER INPUT", text, repr(attempt))
            self.assertIn("1 request record has no well-formed session and attempt", text, repr(attempt))

    def test_a_session_that_is_not_text_or_is_empty_is_malformed(self):
        for session in ("", 7, None, ["s1"]):
            rows = self.rows()
            rows[0]["record"] = dict(rows[0]["record"], session=session)
            text = self.run_tool(rows)
            self.assertIn("1 request record has no well-formed session and attempt", text, repr(session))

    def test_a_disagreeing_response_does_not_explain_an_echoed_answer(self):
        body = json.dumps({"messages": [SYSTEM, TASK, CALL, RESULT]}).encode()
        rows = self.rows() + [{"deploy_id": "ee", "signer": "iter", "record": records.request_record("s1", 2, body)}]
        rows[1]["record"] = records.response_record("aa", "s1", 7, "answered", 200, completion(CALL, 0))
        text = self.run_tool(rows)
        self.assertEqual(text.count("model calls shell"), 1)
        self.assertIn("not seen in any response", text)

    def test_the_command_refuses_equal_keys_and_a_negative_height_before_connecting(self):
        def connect(address):
            self.fail("connected")
        for options in (["--iter-public-key", "iter", "--bridge-public-key", "iter"],
                        ["--iter-public-key", "iter", "--bridge-public-key", "bridge", "--start-height", "-1"]):
            out = io.StringIO()
            with patch.object(sys, "argv", ["transcript", *options]), patch.object(records, "connect", connect), \
                    redirect_stdout(out), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                transcript.main()
            self.assertEqual((stop.exception.code, out.getvalue()), (2, ""), options)

    def test_reading_from_a_node_uses_one_complete_read_or_prints_nothing(self):
        from tests.test_audit import Observer
        from f1r3fly.client import RhoDataPayload
        rows = self.rows()
        observer = Observer()
        observer.add(1, "aa", "iter-key", rows[0]["record"])
        observer.add(2, "cc", "bridge-key", rows[1]["record"])
        options = ["transcript", "--iter-public-key", "iter-key", "--bridge-public-key", "bridge-key"]

        def run():
            out = io.StringIO()
            with patch.object(sys, "argv", options), patch.object(records, "connect", lambda address: observer), \
                    patch.object(transcript.time, "sleep", lambda seconds: None), \
                    redirect_stdout(out), redirect_stderr(io.StringIO()):
                try:
                    status = transcript.main()
                except SystemExit as stop:
                    status = stop.code
            return status, out.getvalue()
        status, text = run()
        self.assertIn("--- attempt 1 · request aa · block 1", text)
        self.assertIn("model calls shell", text)
        observer.data["aa", list(observer.blocks)[0]] = RhoDataPayload(par=[])
        self.assertEqual(run(), (2, ""))


def user(text):
    return {"role": "user", "content": text}


class ChangedWindowTests(Tool):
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

    def test_an_echoed_answer_that_later_loses_its_reasoning_is_the_same_occurrence(self):
        """Iter's cleanup removes the reasoning fields from older answers in its history."""
        for field in ("reasoning", "reasoning_content", "reasoning_details"):
            answer = dict(CALL, content="reading", **{field: "thinking"})
            echoed = dict(answer, content="reading" + transcript.NOT_DELIVERED_NOTE)
            cleaned = {key: value for key, value in echoed.items() if key != field}
            text = self.session([TASK], [TASK, echoed, RESULT], [TASK, cleaned, RESULT, NOTE], answers=[(1, answer)])
            self.assertEqual(text.count("model calls shell"), 1, field)
            self.assertNotIn("not seen in any response", text, field)
            self.assertNotIn("no longer in this request", text, field)

    def test_a_new_equal_answer_is_still_new_when_an_older_one_loses_its_reasoning(self):
        answer = dict(CALL, reasoning="thinking")
        cleaned = dict(CALL)
        text = self.session([TASK], [TASK, answer, RESULT], [TASK, cleaned, RESULT, answer],
                            answers=[(1, answer)])
        self.assertEqual(text.count("model calls shell"), 2)
        self.assertEqual(text.count("not seen in any response"), 1)

    def test_an_exact_answer_is_matched_before_a_shorter_saved_form(self):
        """Codex's case: responses [read, other] and [read], first seen in history in reverse order."""
        other = {"id": "9", "type": "function", "function": {"name": "other", "arguments": "{}"}}
        long = dict(CALL, tool_calls=CALL["tool_calls"] + [other])
        text = self.session([TASK], [TASK], [TASK, CALL, long], answers=[(1, long), (2, CALL)])
        self.assertEqual(text.count("model calls shell"), 2)
        self.assertNotIn("not seen in any response", text)

    def test_a_saved_form_that_fits_two_responses_says_so(self):
        other = {"id": "9", "type": "function", "function": {"name": "other", "arguments": "{}"}}
        third = {"id": "8", "type": "function", "function": {"name": "third", "arguments": "{}"}}
        first, second = dict(CALL, tool_calls=CALL["tool_calls"] + [other]), dict(CALL, tool_calls=CALL["tool_calls"] + [third])
        text = self.session([TASK], [TASK], [TASK, CALL], answers=[(1, first), (2, second)])
        self.assertEqual(text.count("model calls shell"), 2)
        self.assertIn("fits more than one response record", text)


    def test_the_first_request_prints_its_whole_window(self):
        text = self.session([user("a"), user("b")])
        self.assertIn("to the model: a", text)
        self.assertIn("to the model: b", text)


class RequestRecordsTests(Tool):
    """Two request records for one attempt are both kept, whatever their order."""
    def rows_for(self, order):
        body = json.dumps({"messages": [SYSTEM, TASK]}).encode()
        requests = {name: {"deploy_id": name, "signer": "iter", "record": records.request_record("s1", 1, body)}
                    for name in ("aa", "bb")}
        response = {"deploy_id": "cc", "signer": "bridge",
                    "record": records.response_record("aa", "s1", 1, "answered", 200, completion(CALL, 0))}
        return [requests[name] for name in order] + [response]

    def test_both_request_ids_are_printed_in_either_order(self):
        for order in (("aa", "bb"), ("bb", "aa")):
            text = self.run_tool(self.rows_for(order))
            self.assertIn("request aa", text, order)
            self.assertIn("request bb", text, order)
            self.assertEqual(text.count("model calls shell"), 1, order)
            self.assertEqual(text.count("[no response record]"), 1, order)
            self.assertEqual(text.count("what is in the directory?"), 1, order)

    def test_the_shared_attempt_is_flagged_and_counted_once(self):
        text = self.run_tool(self.rows_for(("aa", "bb")))
        self.assertIn("2 request records for attempt 1", text)
        self.assertIn("the same bytes", text)
        self.assertIn("1 attempt in this session, 2 request records", text)

    def test_the_cost_of_one_response_for_each_attempt_is_labelled_as_a_sum_over_responses(self):
        text = self.run_tool(self.rows_for(("aa",)))
        self.assertIn("cost reported in its 1 response record: $0.000000", text)

    def test_two_responses_for_one_attempt_give_a_range_not_one_sum(self):
        """The records cannot show whether the provider charged once or twice (Codex's case)."""
        rows = self.rows_for(("aa", "bb"))
        rows[-1]["record"] = records.response_record("aa", "s1", 1, "answered", 200, completion(CALL, 0.003))
        rows.append({"deploy_id": "dd", "signer": "bridge",
                     "record": records.response_record("bb", "s1", 1, "answered", 200, completion(CALL, 0.003))})
        text = self.run_tool(rows)
        self.assertIn("cost reported in its 2 response records: $0.006000", text)
        self.assertIn("1 attempt has more than one response record", text)
        self.assertIn("between $0.003000 and $0.006000", text)
        self.assertNotIn("cost reported by the provider", text)

    def test_two_responses_to_one_request_also_give_a_range(self):
        rows = self.rows_for(("aa",))
        rows[-1]["record"] = records.response_record("aa", "s1", 1, "answered", 200, completion(CALL, 0.001))
        rows.append({"deploy_id": "dd", "signer": "bridge",
                     "record": records.response_record("aa", "s1", 1, "answered", 200, completion(CALL, 0.004))})
        text = self.run_tool(rows)
        self.assertIn("between $0.004000 and $0.005000", text)
        self.assertIn("only its costliest completed response", text)
        self.assertNotIn("Counting one completed response", text)

    def with_second_attempt(self, *responses):
        rows = self.rows_for(("aa",))
        rows[-1]["record"] = records.response_record("aa", "s1", 1, "answered", 200, completion(CALL, 0.003))
        rows.append({"deploy_id": "ee", "signer": "iter",
                     "record": records.request_record("s1", 2, json.dumps({"messages": [SYSTEM, TASK]}).encode())})
        for deploy_id, outcome, status, body in responses:
            rows.append({"deploy_id": deploy_id, "signer": "bridge",
                         "record": records.response_record("ee", "s1", 2, outcome, status, body)})
        return self.run_tool(rows)

    def test_an_attempt_with_an_unknown_outcome_may_have_cost_an_amount_not_in_the_records(self):
        """Codex's case: the reply was lost on either side of the provider's acceptance."""
        text = self.with_second_attempt(("ff", "unknown", 0, b""))
        self.assertIn("1 attempt has no completed response", text)
        self.assertIn("no amount for it is in these records", text)
        self.assertNotIn("what was charged is", text)

    def test_an_attempt_without_any_response_record_is_counted_the_same_way(self):
        text = self.with_second_attempt()
        self.assertIn("1 attempt has no completed response", text)

    def test_an_attempt_answered_with_an_error_status_is_counted_the_same_way(self):
        text = self.with_second_attempt(("ff", "answered", 429, b"rate limited"))
        self.assertIn("1 attempt has no completed response", text)

    def test_a_completion_and_an_unknown_outcome_for_one_attempt_are_two_responses(self):
        text = self.with_second_attempt(("ff", "unknown", 0, b""), ("gg", "answered", 200, completion(CALL, 0.005)))
        self.assertIn("1 attempt has more than one response record", text)
        self.assertNotIn("has no completed response", text)
        self.assertIn("between $0.008000 and $0.008000", text)

    def test_no_sentence_bounds_what_was_charged(self):
        rows = self.rows_for(("aa", "bb"))
        rows.append({"deploy_id": "dd", "signer": "bridge",
                     "record": records.response_record("bb", "s1", 1, "answered", 200, completion(CALL, 0.003))})
        for text in (self.run_tool(rows), self.with_second_attempt(("ff", "unknown", 0, b""))):
            self.assertNotIn("what was charged", text)
            self.assertNotIn("cost reported by the provider", text)

    def test_every_attempt_completed_once_prints_neither_note(self):
        text = self.with_second_attempt(("ff", "answered", 200, completion(CALL, 0.005)))
        self.assertNotIn("has no completed response", text)
        self.assertNotIn("more than one response record", text)
        self.assertIn("cost reported in its 2 response records: $0.008000", text)

    def test_a_second_request_with_other_bytes_is_flagged_as_different(self):
        rows = self.rows_for(("aa", "bb"))
        rows[1]["record"] = records.request_record("s1", 1, json.dumps({"messages": [SYSTEM, NOTE]}).encode())
        text = self.run_tool(rows)
        self.assertIn("different bytes", text)
        self.assertIn("to the model: [NO ADDITIONAL USER INPUT", text)

    def test_a_response_that_names_no_known_request_is_reported(self):
        rows = self.rows_for(("aa",))
        rows[-1]["record"] = records.response_record("zz", "s1", 1, "answered", 200, completion(CALL, 0))
        text = self.run_tool(rows)
        self.assertIn("1 response record names a request that is not among these records", text)


if __name__ == "__main__":
    unittest.main()
