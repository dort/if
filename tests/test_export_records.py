"""The raw export of every record of given signers, with the in-memory observer."""
import json
import unittest

from f1r3fly.client import RhoDataPayload
from f1r3fly.pb import DeployServiceCommon_pb2 as pb

from chain_llm import export_records, records
from tests.test_audit import Observer, as_par

SIGNERS = {"iter": "iter", "bridge": "bridge", "owner": "owner"}  # public key -> name; the double uses names as keys
REQUEST = records.request_record("s1", 1, b"{}")
RESPONSE = records.response_record("aa", "s1", 1, "unknown")
SUPERSEDE = records.supersede_record("aa", "owner")


def chain():
    observer = Observer()
    observer.add(1, "aa", "iter", REQUEST)
    observer.add(2, "bb", "bridge", RESPONSE)
    observer.add(3, "cc", "owner", SUPERSEDE)
    for number, block in enumerate(observer.blocks.values(), 1):
        block.blockInfo.timestamp = 1_000_000 * number
    return observer


def ids(text):
    return [row["deploy_id"] for row in export_records.read(text)[0]]


class ExportTests(unittest.TestCase):
    def test_every_record_is_written_with_its_block(self):
        observer = chain()
        rows, closing = export_records.read(export_records.export(observer, SIGNERS, 1))
        self.assertEqual([(row["deploy_id"], row["signer"], row["height"]) for row in rows],
                         [("aa", "iter", 1), ("bb", "bridge", 2), ("cc", "owner", 3)])
        self.assertEqual(rows[0]["record"], REQUEST)
        self.assertEqual(rows[1]["time"], 2_000_000)
        self.assertEqual(rows[2]["block"], list(observer.blocks)[2])
        self.assertEqual((closing["records"], closing["from_height"], closing["tip_height"], closing["tip_block"]),
                         (3, 1, 4, Observer.LAST_FINALIZED))

    def test_an_incomplete_read_writes_nothing_and_says_what_it_waits_for(self):
        observer = chain()
        observer.data["aa", list(observer.blocks)[0]] = RhoDataPayload(par=[])
        with self.assertRaises(export_records.Incomplete) as caught:
            export_records.export(observer, SIGNERS, 1)
        self.assertIn("aa", str(caught.exception))

    def test_a_second_try_reads_everything_again_and_omits_nothing(self):
        """Codex's case: one reader polled twice would return bb and cc, then only aa."""
        observer = chain()
        first = list(observer.blocks)[0]
        kept = observer.data["aa", first]
        observer.data["aa", first] = RhoDataPayload(par=[])
        with self.assertRaises(export_records.Incomplete):
            export_records.export(observer, SIGNERS, 1)
        observer.data["aa", first] = kept
        self.assertEqual(ids(export_records.export(observer, SIGNERS, 1)), ["aa", "bb", "cc"])

    def test_a_block_the_node_does_not_serve_makes_the_read_incomplete(self):
        observer = chain()
        observer.unserved.add(list(observer.blocks)[1])
        with self.assertRaises(export_records.Incomplete):
            export_records.export(observer, SIGNERS, 1)

    def test_a_deploy_without_a_final_status_makes_the_read_incomplete(self):
        observer = chain()
        observer.states["bb"] = pb.DeployFinalizationStatusInfo(state=pb.DEPLOY_STATE_PENDING)
        with self.assertRaises(export_records.Incomplete):
            export_records.export(observer, SIGNERS, 1)

    def test_two_request_records_in_one_deploy_are_both_kept_and_marked(self):
        """The bridge is given neither; an archive keeps both and says they cannot be referred to."""
        observer = chain()
        first = list(observer.blocks)[0]
        other = records.request_record("s1", 1, b"{ }")
        for pair in ((REQUEST, other), (other, REQUEST)):
            observer.data["aa", first] = RhoDataPayload(par=[as_par(pair[0]), as_par(pair[1])])
            rows, closing = export_records.read(export_records.export(observer, SIGNERS, 1))
            marked = [row for row in rows if row.get("ambiguous")]
            self.assertEqual([row["deploy_id"] for row in marked], ["aa", "aa"])
            self.assertEqual([row["record"] for row in marked], list(pair))
            self.assertEqual([row["deploy_id"] for row in rows if not row.get("ambiguous")], ["bb", "cc"])
            self.assertEqual(closing["records"], 4)
        self.assertEqual([deploy_id for deploy_id, _, _ in records.FinalizedRecords(observer, list(SIGNERS), 1).poll()],
                         ["bb", "cc"])

    def test_two_responses_in_one_deploy_are_both_kept(self):
        observer = chain()
        second = list(observer.blocks)[1]
        again = records.response_record("aa", "s1", 1, "answered", 200, b"x")
        observer.data["bb", second] = RhoDataPayload(par=[as_par(RESPONSE), as_par(again)])
        rows, _ = export_records.read(export_records.export(observer, SIGNERS, 1))
        self.assertEqual([row["record"] for row in rows if row["deploy_id"] == "bb"], [RESPONSE, again])

    def test_a_deploy_in_two_blocks_of_one_height_is_written_once_from_the_block_its_status_names(self):
        observer = chain()
        copy = observer.add(2, "bb", "bridge", RESPONSE)
        named = copy.blockInfo.blockHash
        rows, _ = export_records.read(export_records.export(observer, SIGNERS, 1))
        self.assertEqual([(row["deploy_id"], row["block"]) for row in rows if row["deploy_id"] == "bb"], [("bb", named)])

    def test_records_below_the_floor_are_left_out_and_the_floor_is_recorded(self):
        rows, closing = export_records.read(export_records.export(chain(), SIGNERS, 2))
        self.assertEqual([row["deploy_id"] for row in rows], ["bb", "cc"])
        self.assertEqual(closing["from_height"], 2)

    def test_a_chain_without_records_gives_an_export_that_says_what_it_covered(self):
        rows, closing = export_records.read(export_records.export(chain(), {"nobody": "iter"}, 1))
        self.assertEqual(rows, [])
        self.assertEqual((closing["records"], closing["from_height"], closing["tip_height"]), (0, 1, 4))

    def test_records_of_other_signers_are_left_out_and_the_signers_are_recorded(self):
        rows, closing = export_records.read(export_records.export(chain(), {"iter": "iter"}, 1))
        self.assertEqual([row["deploy_id"] for row in rows], ["aa"])
        self.assertEqual(closing["signers"], {"iter": "iter"})

    def test_the_same_chain_gives_the_same_text(self):
        self.assertEqual(export_records.export(chain(), SIGNERS, 1), export_records.export(chain(), SIGNERS, 1))


class ReadTests(unittest.TestCase):
    """An export that is empty, cut or altered is refused, as a manifest is."""
    def setUp(self):
        self.text = export_records.export(chain(), SIGNERS, 1)
        self.lines = self.text.splitlines()

    def refused(self, text):
        self.assertNotEqual(text, self.text)
        with self.assertRaises(ValueError):
            export_records.read(text)

    def joined(self, lines):
        return "".join(line + "\n" for line in lines)

    def test_an_empty_text_and_a_text_without_its_closing_line_are_refused(self):
        self.refused("")
        self.refused(self.joined(self.lines[:-1]))

    def test_a_removed_or_doubled_line_is_refused(self):
        self.refused(self.joined(self.lines[:1] + self.lines[2:]))
        self.refused(self.joined(self.lines[:1] + self.lines))

    def test_a_line_cut_short_is_refused(self):
        self.refused(self.text[:len(self.text) // 2])

    def test_a_respaced_line_or_a_field_given_twice_is_refused(self):
        self.refused(self.text.replace(self.lines[0], self.lines[0].replace(": ", ":")))
        self.refused(self.text.replace(self.lines[-1], self.lines[-1].replace(": ", ":")))
        self.refused(self.text.replace('"height": 1,', '"height": 0, "height": 1,'))

    def test_lines_out_of_order_are_refused(self):
        self.refused(self.joined([self.lines[1], self.lines[0]] + self.lines[2:]))

    def test_every_field_replaced_by_values_of_every_type_is_refused_or_read_as_different(self):
        values = (None, True, False, 0, 1, 1.0, -1, "", "x", [], ["x"], {}, {"a": 1})
        tried = 0
        for number, line in enumerate(self.lines):
            item = json.loads(line)
            for field in list(item) + ["extra"]:
                for value in values:
                    if field in item and item[field] == value and type(item[field]) is type(value):
                        continue
                    altered = self.joined(self.lines[:number] + [json.dumps(dict(item, **{field: value}), sort_keys=True)]
                                          + self.lines[number + 1:])
                    tried += 1
                    try:
                        found = export_records.read(altered)
                    except ValueError:
                        continue
                    self.assertNotEqual(found, export_records.read(self.text), (line, field, value))
        self.assertGreater(tried, 300)


def five_rows():
    """Two request records at aa (ambiguous), a fourth deploy dd in aa's block, then bb and cc."""
    observer = chain()
    first = list(observer.blocks)[0]
    other = records.request_record("s1", 1, b"{ }")
    observer.data["aa", first] = RhoDataPayload(par=[as_par(REQUEST), as_par(other)])
    note = records.supersede_record("zz", "owner")
    observer.blocks[first].deploys.add(sig="dd", deployer="owner", term=records.record_term(note))
    observer.states["dd"] = pb.DeployFinalizationStatusInfo(state=pb.DEPLOY_STATE_FINALIZED,
                                                            latestBlockHash=bytes.fromhex(first))
    observer.data["dd", first] = RhoDataPayload(par=[as_par(note)])
    return observer


class ConsistencyTests(unittest.TestCase):
    """Codex's six edited files: right count, right order, and rows that contradict each other."""
    def setUp(self):
        self.text = export_records.export(five_rows(), SIGNERS, 1)
        self.rows = [json.loads(line) for line in self.text.splitlines()]

    def refused(self, change):
        rows = json.loads(json.dumps(self.rows))
        change(rows)
        text = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
        self.assertNotEqual(text, self.text)
        with self.assertRaises(ValueError):
            export_records.read(text)

    def index(self, deploy_id, nth=0):
        return [n for n, row in enumerate(self.rows) if row.get("deploy_id") == deploy_id][nth]

    def test_the_example_has_five_rows_with_the_ordinary_record_of_a_block_before_the_ambiguous_ones(self):
        rows, _ = export_records.read(self.text)
        self.assertEqual([(row["deploy_id"], bool(row.get("ambiguous"))) for row in rows],
                         [("dd", False), ("aa", True), ("aa", True), ("bb", False), ("cc", False)])

    def test_one_of_two_requests_of_a_deploy_without_its_flag_is_refused(self):
        self.refused(lambda rows: rows[self.index("aa")].pop("ambiguous"))
        self.refused(lambda rows: rows[self.index("aa", 1)].pop("ambiguous"))

    def test_two_requests_of_a_deploy_without_flags_are_refused(self):
        def change(rows):
            rows[self.index("aa")].pop("ambiguous")
            rows[self.index("aa", 1)].pop("ambiguous")
        self.refused(change)

    def test_a_flag_on_a_response_is_refused(self):
        self.refused(lambda rows: rows[self.index("bb")].update(ambiguous=True))

    def test_a_flag_on_the_only_request_of_a_deploy_is_refused(self):
        text = export_records.export(chain(), SIGNERS, 1)
        rows = [json.loads(line) for line in text.splitlines()]
        rows[0]["ambiguous"] = True
        with self.assertRaises(ValueError):
            export_records.read("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))

    def test_two_times_for_one_block_are_refused(self):
        self.refused(lambda rows: rows[self.index("aa")].update(time=rows[self.index("aa")]["time"] + 1))

    def test_two_heights_for_one_block_are_refused(self):
        def change(rows):
            block = rows[self.index("bb")]["block"]
            rows[self.index("cc")].update(block=block)
        self.refused(change)

    def test_two_signers_for_one_deploy_are_refused(self):
        self.refused(lambda rows: rows[self.index("aa", 1)].update(signer="owner"))

    def test_two_blocks_for_one_deploy_are_refused(self):
        def change(rows):
            rows[self.index("aa", 1)].update(block=rows[self.index("aa")]["block"] + "0")
        self.refused(change)

    def test_a_row_at_the_tip_s_height_in_another_block_is_refused(self):
        def change(rows):
            rows[self.index("cc")].update(height=rows[-1]["tip_height"])
        self.refused(change)

    def test_a_row_in_the_tip_block_at_another_height_is_refused(self):
        self.refused(lambda rows: rows[self.index("cc")].update(block=rows[-1]["tip_block"]))


class FloorTests(unittest.TestCase):
    def test_a_floor_that_is_not_a_height_is_refused_before_anything_is_read(self):
        for floor in (-1, True, 1.0, "1", None):
            observer = chain()
            observer.last_finalized_block = lambda: self.fail("the node was asked")
            with self.assertRaises(ValueError):
                export_records.export(observer, SIGNERS, floor)

    def test_the_command_writes_nothing_for_a_negative_floor(self):
        import io
        import sys
        from contextlib import redirect_stderr, redirect_stdout
        from unittest.mock import patch
        out = io.StringIO()
        arguments = ["export", "--iter-public-key", "iter", "--bridge-public-key", "bridge", "--owner-public-key",
                     "owner", "--start-height", "-1"]
        with patch.object(sys, "argv", arguments), patch.object(records, "connect", lambda address: chain()), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            try:
                status = export_records.main()
            except SystemExit as stop:
                status = stop.code
        self.assertEqual((status, out.getvalue()), (2, ""))

    def test_whatever_export_returns_can_be_read_back(self):
        for observer, floor in ((chain(), 0), (chain(), 3), (chain(), 4), (five_rows(), 1)):
            export_records.read(export_records.export(observer, SIGNERS, floor))

    def test_a_floor_above_the_node_s_last_finalized_block_is_an_incomplete_read(self):
        with self.assertRaises(export_records.Incomplete):
            export_records.export(chain(), SIGNERS, 99)


if __name__ == "__main__":
    unittest.main()
