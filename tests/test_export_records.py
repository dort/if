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


if __name__ == "__main__":
    unittest.main()
