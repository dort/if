"""Offline tests of the chain reader and the record listing, with the in-memory observer."""
import io
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from chain_llm import records, show_records
from tests.test_audit import Observer, pb

REQUEST = records.request_record("test-session", 1, b"{}")


class IncompleteReadTests(unittest.TestCase):
    def test_height_missing_from_a_read_is_read_again(self):
        """Reproduced by Codex: the node returned heights 1 and 3, the reader moved
        past height 2, and a request that became visible there was never delivered."""
        observer = Observer()
        observer.add(1, "00", "nobody", {"kind": "other"})
        observer.add(3, "03", "nobody", {"kind": "other"})
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 2)
        observer.add(2, "02", "iter", REQUEST)
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["02"])
        self.assertEqual(reader.next_height, 4)


class UnreadyDeployTests(unittest.TestCase):
    """Seen on the live shard on 2026-12-24: a finalized request record in block
    27288 was never delivered to the bridge. The reader had marked the block as
    read at a moment when the node did not yet give the record."""

    def test_deploy_without_a_final_state_is_read_again(self):
        observer = Observer()
        observer.add(1, "01", "iter", REQUEST, state=pb.DEPLOY_STATE_UNSPECIFIED)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 1)
        observer.states["01"].state = pb.DEPLOY_STATE_FINALIZED
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["01"])
        self.assertEqual(reader.next_height, 2)

    def test_finalized_deploy_whose_record_is_not_readable_yet_is_read_again(self):
        observer = Observer()
        block = observer.add(1, "01", "iter", REQUEST)
        key = ("01", block.blockInfo.blockHash)
        payload, observer.data[key] = observer.data[key], type(observer.data[key])()
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 1)
        observer.data[key] = payload
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["01"])

    def test_failed_deploy_does_not_hold_the_reader(self):
        observer = Observer()
        observer.add(1, "01", "iter", REQUEST, state=pb.DEPLOY_STATE_FAILED)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 2)


class ListingTests(unittest.TestCase):
    def setUp(self):
        self.observer = Observer()
        self.observer.add(1, "01", "iter", REQUEST)
        self.observer.add(2, "02", "bridge", records.response_record("01", "test-session", 1, "answered", 200, b"{}"))

    def listing(self, *options):
        arguments = ["show_records", "--iter-public-key", "iter", "--bridge-public-key", "bridge",
                     "--owner-public-key", "owner", *options]
        out = io.StringIO()
        with patch.object(records, "connect", return_value=self.observer), patch.object(sys, "argv", arguments), \
                redirect_stdout(out):
            status = show_records.main()
        return status, out.getvalue()

    def test_one_request_one_response(self):
        status, text = self.listing()
        self.assertEqual(status, 0)
        self.assertIn("1 request records, 0 without a response record, read from block 1 through block 2", text)
        self.assertNotIn("INCONSISTENT", text)

    def test_supersede_records_name_who_signed_them(self):
        self.observer.add(3, "03", "iter", records.supersede_record("01", "blocked-user-task"))
        self.observer.add(4, "04", "owner", records.supersede_record("01", "owner"))
        self.observer.add(5, "05", "someone else", records.supersede_record("01", "owner"))
        self.observer.add(6, "06", "bridge", records.release_record("01", "03", "refused", "one-per-step"))
        status, text = self.listing()
        self.assertEqual(status, 0)
        self.assertIn("superseded by iter (reason blocked-user-task); iter's supersede refused by the bridge "
                      "(one-per-step); the owner (reason owner), response", text)

    def test_two_responses_to_one_request_are_both_shown_and_flagged(self):
        """Reproduced by Codex: the listing kept one response per request and showed a clean result."""
        self.observer.add(3, "03", "bridge", records.response_record("01", "test-session", 1, "unknown"))
        status, text = self.listing()
        self.assertEqual(status, 1)
        self.assertIn("outcome answered", text)
        self.assertIn("outcome unknown", text)
        self.assertIn("INCONSISTENT: request 01 has 2 response records", text)

    def test_response_without_request_and_repeated_attempt_are_flagged(self):
        self.observer.add(3, "03", "bridge", records.response_record("ff", "test-session", 2, "answered", 200, b"{}"))
        self.observer.add(4, "04", "iter", REQUEST)
        status, text = self.listing()
        self.assertEqual(status, 1)
        self.assertIn("INCONSISTENT: response 03 answers request ff", text)
        self.assertRegex(text, "INCONSISTENT: requests 0[14] and 0[14] carry the same session and attempt")


if __name__ == "__main__":
    unittest.main()
