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
    def test_block_the_node_does_not_serve_yet_is_read_again(self):
        """Reproduced by Codex with the reader that scanned by height: the node returned heights 1 and 3,
        the reader moved past height 2, and a request there was never delivered. The reader now follows
        parent links: a parent the node does not serve yet is asked for again, and the saved height stays
        at or below it."""
        observer = Observer()
        observer.add(1, "00", "nobody", {"kind": "other"})
        missing = observer.add(2, "02", "iter", REQUEST).blockInfo.blockHash
        observer.add(3, "03", "nobody", {"kind": "other"})
        observer.unserved.add(missing)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 1)
        observer.unserved.clear()
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["02"])
        self.assertEqual(reader.next_height, 5)
        self.assertEqual(reader.lowest_read, 1)

    def test_reader_says_whether_a_poll_read_everything_up_to_the_newest_block(self):
        """A caller that must see every record before it acts (the bridge: a supersede closes a request)
        needs to know that a poll left a block, a deploy status or a record unread."""
        observer = Observer()
        observer.add(1, "01", "iter", REQUEST)
        sibling = observer.add(2, "02", "iter", REQUEST).blockInfo.blockHash
        observer.add(2, "03", "nobody", {"kind": "other"})
        observer.add(3, "04", "iter", REQUEST)
        observer.unserved.add(sibling)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["01", "04"])
        self.assertFalse(reader.complete)
        observer.unserved.clear()
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["02"])
        self.assertTrue(reader.complete)

    def test_saved_height_does_not_pass_blocks_below_one_the_node_does_not_serve(self):
        """Found by Codex in review. A block the node does not serve hides its ancestors: how far down unread
        blocks reach is not known. The reader set next_height just below the unserved block's child, and a
        caller that restarted from there never read a request further down."""
        observer = Observer()
        observer.add(5, "05", "nobody", {"kind": "other"})
        reader = records.FinalizedRecords(observer, ["iter"], 5)
        reader.poll()
        self.assertEqual(reader.next_height, 7)
        observer.add(7, "07", "iter", REQUEST)                       # a request, far below what comes next
        for height in range(8, 40):
            block = observer.add(height, f"{height:02x}ff", "nobody", {"kind": "other"})
            if height == 30:
                observer.unserved.add(block.blockInfo.blockHash)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 7)                      # everything from 7 up may still be unread
        restarted = records.FinalizedRecords(observer, ["iter"], reader.next_height)
        observer.unserved.clear()
        self.assertEqual([deploy_id for deploy_id, _, _ in restarted.poll()], ["07"])


class LaggingNodeTests(unittest.TestCase):
    """Found by Codex in review. A node that is restarting can report a last finalized block far below the
    height the reader was told to start from. The reader took that block in without looking at its height
    and set next_height just above it, so a caller read old records again and saved a lower height."""

    def test_last_finalized_block_below_the_starting_height_is_not_read(self):
        observer = Observer()
        observer.add(10, "0a", "iter", REQUEST)
        reader = records.FinalizedRecords(observer, ["iter"], 71)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 71)

    def test_node_that_falls_behind_what_was_read_changes_nothing(self):
        observer = Observer()
        for height in range(1, 6):
            observer.add(height, f"{height:02x}", "nobody", {"kind": "other"})
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        reader.poll()
        self.assertEqual(reader.next_height, 7)
        behind = Observer()                                   # the same node after a restart, not caught up yet
        behind.add(1, "01", "nobody", {"kind": "other"})
        behind.add(2, "02", "nobody", {"kind": "other"})
        reader.client = behind
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 7)


class SiblingBlockTests(unittest.TestCase):
    """Seen on the live shard on 2026-12-26: a finalized request record in block 51339 was never delivered to
    the bridge, and iter waited for hours. Every validator proposes a block at each height. The block with
    the request was 334 KB, its two siblings 15 KB. The reader counted a height as read once the node
    returned any block for it, so a sibling that reached the node a moment later was never read."""

    def test_block_that_arrives_after_its_sibling_at_the_same_height_is_read(self):
        observer = Observer()
        observer.add(1, "00", "nobody", {"kind": "other"})
        observer.add(2, "aa", "nobody", {"kind": "other"})      # a small block at height 2 is there first
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        observer.add(2, "02", "iter", REQUEST)                  # the large sibling at height 2 arrives
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["02"])
        self.assertEqual(reader.poll(), [])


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
        self.assertEqual(reader.next_height, 3)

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

    def test_deploy_of_a_signer_that_is_not_a_record_does_not_hold_the_reader(self):
        """Found in a regression on the test shard, 2026-12-29: a probe of mine sent a contract installation
        signed with the key the test uses for iter. It was finalized and stored nothing at its deploy ID.
        The reader waited for its record at every poll, its poll was never complete, and the bridge, which
        acts only on complete polls, answered nothing from then on."""
        observer = Observer()
        block = observer.add(1, "01", "iter", {"kind": "other"})
        block.deploys[0].term = "new cell in { cell!(0) }"
        key = ("01", block.blockInfo.blockHash)
        observer.data[key] = type(observer.data[key])()
        observer.add(2, "02", "iter", REQUEST)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["02"])
        self.assertTrue(reader.complete)
        self.assertEqual(reader.next_height, 4)

    def non_record_deploy(self, term, data):
        observer = Observer()
        block = observer.add(1, "01", "iter", {"kind": "other"})
        block.deploys[0].term = term
        observer.data["01", block.blockInfo.blockHash] = data
        observer.add(2, "02", "iter", REQUEST)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        return observer, block, reader

    def test_deploy_that_stored_something_other_than_a_record_does_not_hold_the_reader(self):
        """The same regression: the probe's calls, signed with the test's iter key, stored a list at their
        deploy ID. A value that is there and is not a record will never become one."""
        from tests.test_audit import Par, RhoDataPayload
        value = Par()
        value.exprs.add().g_string = "not a record"
        _, _, reader = self.non_record_deploy('new reply(`rho:system:deployId`) in { reply!("not a record") }',
                                              RhoDataPayload(par=[value]))
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["02"])
        self.assertTrue(reader.complete)

    def test_record_whose_source_is_written_differently_is_still_read(self):
        """Found by Codex against 1068c97 (f1t3r failure_tests/probe_incomplete_history.py at 2279b3c): the
        reader took a deploy for a record only if its source began exactly as record_term writes it. An
        owner's supersede with a leading space was passed over, the poll was complete without it, and the
        bridge sent the superseded request."""
        observer = Observer()
        block = observer.add(1, "01", "owner", records.supersede_record("00", "owner-release"))
        block.deploys[0].term = " " + block.deploys[0].term
        reader = records.FinalizedRecords(observer, ["owner"], 1)
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["01"])

    def test_record_whose_source_the_node_does_not_give_is_waited_for(self):
        """Also Codex's: with the source left out of the block's deploy entry the record was passed over.
        Without the source the reader cannot rule a record out, so it reads the data, and waits while there
        is none."""
        observer = Observer()
        block = observer.add(1, "01", "owner", records.supersede_record("00", "owner-release"))
        block.deploys[0].term = ""
        key = ("01", block.blockInfo.blockHash)
        payload, observer.data[key] = observer.data[key], type(observer.data[key])()
        reader = records.FinalizedRecords(observer, ["owner"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertFalse(reader.complete)
        self.assertEqual(reader.incomplete, [(1, "01", "no data at the deploy ID yet")])
        observer.data[key] = payload
        self.assertEqual([deploy_id for deploy_id, _, _ in reader.poll()], ["01"])
        self.assertTrue(reader.complete)

    def test_record_stored_after_another_value_at_the_same_deploy_id_is_read(self):
        """Found by Codex against a2eab42 (f1t3r failure_tests/probe_incomplete_history.py at b460158): with a
        list stored before the owner's supersede at one deploy ID, the reader looked at the first value only,
        took the deploy for one that holds no record, and the bridge sent the superseded request."""
        from tests.test_audit import Par
        observer = Observer()
        block = observer.add(1, "01", "owner", records.supersede_record("00", "owner-release"))
        other = Par()
        other.exprs.add().g_string = "not a record"
        payload = observer.data["01", block.blockInfo.blockHash]
        record = Par()
        record.CopyFrom(payload.par[0])
        del payload.par[:]
        payload.par.extend([other, record])
        reader = records.FinalizedRecords(observer, ["owner"], 1)
        self.assertEqual([(deploy_id, found["kind"]) for deploy_id, _, found in reader.poll()], [("01", "supersede")])

    def test_two_requests_stored_at_one_deploy_id_are_not_delivered(self):
        """Found by Codex against 60264a0 (f1t3r failure_tests/probe_incomplete_history.py --request-pair).
        A request is known by its deploy ID. With two different request records at one ID the bridge kept
        whichever the node listed last and the lookup of a single record returned the first, so which
        request was sent to the provider depended on the node's order. Neither is delivered. A supersede
        stored beside them is, because it names the request it closes."""
        from tests.test_audit import as_par
        observer = Observer()
        block = observer.add(1, "01", "iter", records.request_record("left", 1, b"{}"))
        payload = observer.data["01", block.blockInfo.blockHash]
        payload.par.extend([as_par(records.request_record("right", 1, b"{}")),
                            as_par(records.supersede_record("00", "blocked-user-task"))])
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual([(deploy_id, found["kind"]) for deploy_id, _, found in reader.poll()], [("01", "supersede")])
        self.assertTrue(reader.complete)
        self.assertEqual(reader.ambiguous, [(1, "01")])
        self.assertEqual(records.read_record(observer, "01", block.blockInfo.blockHash)["kind"], "supersede")

    def test_failed_deploy_does_not_hold_the_reader(self):
        observer = Observer()
        observer.add(1, "01", "iter", REQUEST, state=pb.DEPLOY_STATE_FAILED)
        reader = records.FinalizedRecords(observer, ["iter"], 1)
        self.assertEqual(reader.poll(), [])
        self.assertEqual(reader.next_height, 3)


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
        self.assertIn("1 request records, 0 without a response record, read from block 1 through block 3", text)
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

    def test_blocks_the_node_does_not_serve_are_counted(self):
        """Seen on the live shard on 2026-12-26: the node had deleted some old blocks before block deletion
        was switched off. The listing said it had read "through block 21788", one below its start, though it
        had read 695 requests up to the newest block."""
        deleted = [block_hash for block_hash, block in self.observer.blocks.items() if block.blockInfo.blockNumber == 1]
        self.observer.unserved.update(deleted)                 # everything below the start height is deleted
        self.observer.add(3, "03", "iter", records.request_record("test-session", 2, b"{}"))
        _, text = self.listing("--start-height", "2")
        self.assertIn("1 request records, 1 without a response record, read from block 2 through block 4", text)
        self.assertNotIn("INCOMPLETE", text)
        in_range = self.observer.add(4, "04", "nobody", {"kind": "other"}).blockInfo.blockHash
        self.observer.add(5, "05", "nobody", {"kind": "other"})
        self.observer.unserved.add(in_range)                   # a block inside the range is not served
        _, text = self.listing("--start-height", "2")
        self.assertIn("INCOMPLETE: the node does not serve 1 block(s) between block 2 and block 6", text)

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
