"""The raw archive compared with the bridge's saved calls, attempt by attempt."""
import base64
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from chain_llm import reconcile, records
from tests.test_transcript import archive

BODY = b'{"messages": []}'
REPLY = json.dumps({"choices": [{"message": {"content": "hi"}}], "usage": {"cost": 0.003}}).encode()


def request(deploy_id, attempt, body=BODY, session="s1"):
    return {"deploy_id": deploy_id, "signer": "iter", "record": records.request_record(session, attempt, body)}


def response(deploy_id, request_id, attempt, outcome="answered", status=200, body=REPLY, session="s1"):
    return {"deploy_id": deploy_id, "signer": "bridge",
            "record": records.response_record(request_id, session, attempt, outcome, status, body)}


def call(state="answered", body=BODY, request_id="aa", sequence=1, status=200, reply=REPLY):
    saved = {"request_sha256": hashlib.sha256(body).hexdigest(), "request_deploy_id": request_id,
             "sequence": sequence, "state": state}
    if state == "answered":
        saved.update(status=status, response=base64.b64encode(reply).decode())
    return saved


class Tool(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        (self.work / "state" / "calls").mkdir(parents=True)

    def save(self, name, saved):
        (self.work / "state" / "calls" / name).write_text(saved if isinstance(saved, str) else json.dumps(saved))

    def run_tool(self, rows, text=None):
        (self.work / "archive").write_text(archive(rows) if text is None else text)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = reconcile.main([str(self.work / "archive"), str(self.work / "state")])
        return status, out.getvalue(), err.getvalue()


class ReconcileTests(Tool):
    def test_one_answered_call_with_its_request_and_response_agrees(self):
        self.save("s1.1.json", call())
        status, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1)])
        self.assertEqual(status, 0)
        self.assertIn("1 saved call: 1 answered, 0 with an unknown outcome, 0 claimed and not finished", out)
        self.assertIn("1 attempt in the archive, 1 with a saved call", out)
        self.assertIn("no difference", out)

    def test_nothing_of_a_record_s_content_is_printed(self):
        self.save("s1.1.json", call())
        _, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1)])
        self.assertNotIn("messages", out)
        self.assertNotIn("hi", out.replace("archive", ""))

    def test_a_response_whose_bytes_differ_from_the_saved_answer_is_a_difference(self):
        self.save("s1.1.json", call())
        status, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1, body=REPLY + b" ")])
        self.assertEqual(status, 1)
        self.assertIn("s1 attempt 1", out)
        self.assertIn("response bb", out)

    def test_a_response_with_another_status_or_outcome_is_a_difference(self):
        self.save("s1.1.json", call())
        for changed in (response("bb", "aa", 1, status=500), response("bb", "aa", 1, outcome="unknown", status=0, body=b"")):
            self.assertEqual(self.run_tool([request("aa", 1), changed])[0], 1)

    def test_a_response_with_no_saved_call_is_a_difference(self):
        status, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1)])
        self.assertEqual(status, 1)
        self.assertIn("no saved call", out)

    def test_a_request_with_no_saved_call_and_no_response_was_never_claimed(self):
        status, out, _ = self.run_tool([request("aa", 1)])
        self.assertEqual(status, 0)
        self.assertIn("1 attempt in the archive, 0 with a saved call", out)
        self.assertIn("1 attempt has no saved call in this copy of the bridge's state", out)

    def test_a_saved_call_without_a_request_record_is_a_difference(self):
        self.save("s1.1.json", call())
        self.save("s1.2.json", call(request_id="zz", sequence=2))
        status, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1)])
        self.assertEqual(status, 1)
        self.assertIn("s1 attempt 2", out)
        self.assertIn("no request record", out)

    def test_an_unknown_outcome_expects_an_unknown_response(self):
        self.save("s1.1.json", call(state="unknown"))
        self.assertEqual(self.run_tool([request("aa", 1), response("bb", "aa", 1, "unknown", 0, b"")])[0], 0)
        self.assertEqual(self.run_tool([request("aa", 1), response("bb", "aa", 1)])[0], 1)

    def test_a_claim_that_was_never_finished_is_counted_and_expects_an_unknown_response(self):
        self.save("s1.1.json", call(state="sent"))
        status, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1, "unknown", 0, b"")])
        self.assertEqual(status, 0)
        self.assertIn("1 saved call: 0 answered, 0 with an unknown outcome, 1 claimed and not finished", out)

    def test_a_saved_call_with_no_response_record_is_reported_and_is_not_a_difference(self):
        self.save("s1.1.json", call())
        status, out, _ = self.run_tool([request("aa", 1)])
        self.assertEqual(status, 0)
        self.assertIn("1 saved call has no response record in the archive", out)

    def test_a_second_request_with_the_same_bytes_shares_the_call_and_its_answer(self):
        """Two request records, one provider call: the count of calls is 1."""
        self.save("s1.1.json", call())
        rows = [request("aa", 1), request("bb", 1), response("cc", "aa", 1), response("dd", "bb", 1)]
        status, out, _ = self.run_tool(rows)
        self.assertEqual(status, 0)
        self.assertIn("1 saved call:", out)
        self.assertIn("1 attempt in the archive, 1 with a saved call", out)
        self.assertIn("2 request records", out)

    def test_a_second_request_with_other_bytes_expects_a_rejected_response(self):
        self.save("s1.1.json", call())
        other = request("bb", 1, body=b"{ }")
        good = [request("aa", 1), other, response("cc", "aa", 1), response("dd", "bb", 1, "rejected", 0, b"")]
        self.assertEqual(self.run_tool(good)[0], 0)
        bad = [request("aa", 1), other, response("cc", "aa", 1), response("dd", "bb", 1)]
        status, out, _ = self.run_tool(bad)
        self.assertEqual(status, 1)
        self.assertIn("response dd", out)

    def test_the_request_a_call_names_must_be_among_the_attempt_s_requests(self):
        self.save("s1.1.json", call(request_id="zz"))
        status, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1)])
        self.assertEqual(status, 1)
        self.assertIn("names request zz", out)

    def test_the_request_that_made_the_claim_must_have_the_claim_s_bytes(self):
        """Codex's three archives: aa's archived bytes changed, the saved call kept."""
        other = b"{ }"
        self.save("s1.1.json", call())
        for rows in ([request("aa", 1, other)],
                     [request("aa", 1, other), request("bb", 1), response("dd", "bb", 1)],
                     [request("aa", 1, other), response("cc", "aa", 1, "rejected", 0, b"")]):
            status, out, _ = self.run_tool(rows)
            self.assertEqual(status, 1)
            self.assertIn("request aa", out)
            self.assertIn("not the bytes the call was made with", out)

    def test_another_request_of_the_attempt_may_have_other_bytes_and_be_rejected(self):
        self.save("s1.1.json", call())
        rows = [request("aa", 1), request("cc", 1, b"{ }"), response("bb", "aa", 1),
                response("dd", "cc", 1, "rejected", 0, b"")]
        self.assertEqual(self.run_tool(rows)[0], 0)

    def test_a_response_not_in_the_form_the_bridge_writes_is_a_difference(self):
        self.save("s1.1.json", call())
        whole = response("dd", "cc", 1, "rejected", 0, b"")["record"]
        changes = ({"status": False}, {"status": None}, {"body": None}, {"body": 7}, {"outcome": None},
                   {"outcome": "refused"}, {"status": 0.0})
        records_to_try = [dict(whole, **change) for change in changes]
        records_to_try += [{key: value for key, value in whole.items() if key not in ("status", "body")},
                           {key: value for key, value in whole.items() if key != "status"}]
        for record in records_to_try:
            rows = [request("aa", 1), request("cc", 1, b"{ }"), response("bb", "aa", 1),
                    {"deploy_id": "dd", "signer": "bridge", "record": record}]
            status, out, _ = self.run_tool(rows)
            self.assertEqual(status, 1, record)
            self.assertIn("response dd is not in the form the bridge writes", out, record)

    def test_a_response_whose_request_field_is_not_text_is_a_difference_not_an_error(self):
        self.save("s1.1.json", call())
        for named in (["aa"], 7, None, {}):
            bad = response("bb", "aa", 1)
            bad["record"]["request"] = named
            status, out, _ = self.run_tool([request("aa", 1), bad])
            self.assertEqual(status, 1, named)
            self.assertIn("response bb is not in the form the bridge writes", out, named)

    def test_an_attempt_without_a_saved_call_is_said_to_be_absent_from_this_copy_only(self):
        _, out, _ = self.run_tool([request("aa", 1)])
        self.assertIn("1 attempt has no saved call in this copy of the bridge's state", out)
        self.assertIn("An older copy would show the same", out)
        self.assertNotIn("reached the provider", out)
        self.assertNotIn("never claimed", out)

    def test_an_unfinished_claim_is_said_to_show_nothing_about_arrival(self):
        self.save("s1.1.json", call(state="sent"))
        _, out, _ = self.run_tool([request("aa", 1)])
        self.assertIn("does not show whether the call reached the provider", out)

    def test_two_calls_with_one_sequence_number_are_a_difference(self):
        self.save("s1.1.json", call())
        self.save("s1.2.json", call(request_id="cc", sequence=1))
        rows = [request("aa", 1), response("bb", "aa", 1), request("cc", 2), response("dd", "cc", 2)]
        status, out, _ = self.run_tool(rows)
        self.assertEqual(status, 1)
        self.assertIn("sequence", out)

    def test_the_cost_is_summed_once_for_each_saved_call(self):
        self.save("s1.1.json", call())
        rows = [request("aa", 1), request("bb", 1), response("cc", "aa", 1), response("dd", "bb", 1)]
        _, out, _ = self.run_tool(rows)
        self.assertIn("cost in the 1 answered call that reports one: $0.003000", out)

    def test_calls_with_an_unknown_outcome_may_have_been_charged(self):
        self.save("s1.1.json", call(state="unknown"))
        _, out, _ = self.run_tool([request("aa", 1), response("bb", "aa", 1, "unknown", 0, b"")])
        self.assertIn("1 saved call has no saved answer", out)
        self.assertIn("may have been charged", out)


class NoComparisonTests(Tool):
    """Exit status 2: nothing was compared."""
    def assert_none(self, rows=None, text=None):
        status, out, err = self.run_tool(rows or [request("aa", 1)], text)
        self.assertEqual((status, out), (2, ""))
        self.assertIn("no comparison", err)

    def test_an_archive_that_is_cut_or_empty(self):
        whole = archive([request("aa", 1)])
        for text in ("", whole[:40], "".join(line + "\n" for line in whole.splitlines()[:-1])):
            self.assert_none(text=text)

    def test_an_archive_without_requests_and_a_folder_without_calls(self):
        """Nothing on either side is nothing compared, not agreement."""
        (self.work / "archive").write_text(archive([]))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = reconcile.main([str(self.work / "archive"), str(self.work / "state")])
        self.assertEqual((status, out.getvalue()), (2, ""))
        self.assertIn("no request record and no saved call", err.getvalue())

    def test_a_state_folder_without_a_calls_folder(self):
        (self.work / "state" / "calls").rmdir()
        self.assert_none()

    def test_a_state_folder_that_does_not_exist(self):
        (self.work / "state" / "calls").rmdir()
        (self.work / "state").rmdir()
        self.assert_none()

    def test_a_call_file_that_is_not_a_call(self):
        for saved in ("", "not json", "[]", json.dumps({"state": "answered"}),
                      json.dumps(dict(call(), state="finished")), json.dumps(dict(call(), sequence=True)),
                      json.dumps(dict(call(), request_sha256="abc")), json.dumps(dict(call(), response="not base64!")),
                      json.dumps(dict(call(), status="200"))):
            self.save("s1.1.json", saved)
            self.assert_none()

    def test_a_saved_answer_in_an_encoding_the_bridge_does_not_write(self):
        """Codex's case: e30= and e31= both decode to {}; the bridge writes e30= and publishes e30=."""
        self.assertEqual(base64.b64decode("e31=", validate=True), base64.b64decode("e30=", validate=True))
        altered = dict(call(reply=b"{}"), response="e31=")
        self.save("s1.1.json", altered)
        self.assert_none()
        self.assert_none(rows=[request("aa", 1), response("bb", "aa", 1, body=b"{}")])
        copied = response("bb", "aa", 1, body=b"{}")
        copied["record"]["body"] = "e31="
        self.assert_none(rows=[request("aa", 1), copied])

    def test_a_file_in_the_calls_folder_whose_name_is_not_a_session_and_an_attempt(self):
        for name in ("s1.json", "s1.x.json", "s1.1.txt", "s1.-1.json", "s 1.1.json", "s1.01.json"):
            for path in (self.work / "state" / "calls").iterdir():
                path.unlink()
            self.save(name, call())
            self.assert_none()

    def test_a_request_whose_body_the_bridge_would_not_accept(self):
        """Codex's case: a dot after the base64 agreed with the saved answer; a number raised TypeError."""
        for body in (base64.b64encode(BODY).decode() + ".", 7, None, ["x"], base64.b64encode(BODY).decode()[:-1]):
            self.save("s1.1.json", call())
            bad = request("aa", 1)
            bad["record"]["body"] = body
            self.assert_none(rows=[bad, response("bb", "aa", 1)])

    def test_an_archive_with_ambiguous_or_malformed_requests(self):
        rows = [json.loads(line) for line in archive([request("aa", 1)]).splitlines()]
        second = dict(rows[0], ambiguous=True)
        rows[0]["ambiguous"] = True
        rows[-1]["records"] = 2
        self.assert_none(text="".join(json.dumps(row, sort_keys=True) + "\n" for row in [rows[0], second, rows[-1]]))
        bad = request("aa", 1)
        bad["record"]["attempt"] = True
        self.assert_none(rows=[bad])


if __name__ == "__main__":
    unittest.main()
