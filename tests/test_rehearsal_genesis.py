"""The rehearsal chain's genesis files and the reading of the bootstrap node's identity.

shard/rehearsal/genesis_files.py is loaded by path. No node and no Docker is used."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "shard" / "rehearsal" / "genesis_files.py"
KEY = "04" + "AB" * 64
LINE = 'x | {"message":"Local peer node: rnode://%s@rehearsal.bootstrap?protocol=40400&discovery=40404"}\n'
ID = "55fee2406b0b0c239ea0db09075b7099f8129086"


def load():
    spec = importlib.util.spec_from_file_location("genesis_files", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def keys_dir(names=("boot", "validator1", "validator2", "validator3", "wallet")):
    root = Path(tempfile.mkdtemp())
    for number, name in enumerate(names):
        (root / name).mkdir()
        (root / name / "f1r3fly.pub.hex").write_text("04" + ("%02X" % number) * 64 + "\n")
    return root


class BondsTests(unittest.TestCase):
    def setUp(self):
        self.bonds = load().bonds_text

    def test_keys_are_written_in_lower_case_one_per_line(self):
        other = "04" + "CD" * 64
        self.assertEqual(self.bonds([KEY, other]), f"{KEY.lower()} 1000\n{other.lower()} 1000\n")

    def test_a_key_of_the_wrong_length_is_refused(self):
        with self.assertRaises(ValueError):
            self.bonds([KEY[:-2]])

    def test_an_empty_key_is_refused(self):
        with self.assertRaises(ValueError):
            self.bonds([""])

    def test_text_that_is_not_hex_is_refused(self):
        with self.assertRaises(ValueError):
            self.bonds(["04" + "ZZ" * 64])

    def test_the_same_key_twice_is_refused(self):
        with self.assertRaises(ValueError):
            self.bonds([KEY, KEY.lower()])

    def test_no_keys_are_refused(self):
        with self.assertRaises(ValueError):
            self.bonds([])


class NodeIdTests(unittest.TestCase):
    def setUp(self):
        self.node_id = load().node_id_in

    def test_the_identity_is_read_from_the_log_line(self):
        self.assertEqual(self.node_id("noise\n" + LINE % ID), ID)

    def test_the_same_identity_printed_twice_is_one_identity(self):
        self.assertEqual(self.node_id(LINE % ID + LINE % ID), ID)

    def test_a_log_without_the_line_gives_none(self):
        self.assertIsNone(self.node_id(""))
        self.assertIsNone(self.node_id("Listening for traffic on rnode://%s@x\n" % ID))

    def test_an_identity_of_the_wrong_length_gives_none(self):
        self.assertIsNone(self.node_id(LINE % ID[:-1]))

    def test_two_different_identities_are_refused(self):
        with self.assertRaises(ValueError):
            self.node_id(LINE % ID + LINE % ("a" * 40))


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.write = load().write_genesis_files

    def test_three_validators_are_bonded_and_four_vaults_funded(self):
        root = keys_dir()
        self.write(root, lambda key: "addr-" + key[2:4])
        bonds = (root / "bonds.txt").read_text().splitlines()
        self.assertEqual([line[2:4] for line in bonds], ["01", "02", "03"])
        wallets = (root / "wallets.txt").read_text().splitlines()
        self.assertEqual([line.split(",")[0] for line in wallets],
                         ["addr-01", "addr-02", "addr-03", "addr-04"])
        self.assertTrue(all(line.split(",")[1].isdigit() for line in wallets))

    def test_the_bootstrap_key_is_neither_bonded_nor_funded(self):
        root = keys_dir()
        self.write(root, lambda key: "addr-" + key[2:4])
        self.assertNotIn("0400", (root / "bonds.txt").read_text())
        self.assertNotIn("addr-00", (root / "wallets.txt").read_text())

    def test_a_missing_key_is_refused_and_nothing_is_written(self):
        root = keys_dir(("boot", "validator1", "validator2", "wallet"))
        with self.assertRaises(FileNotFoundError):
            self.write(root, lambda key: "addr")
        self.assertFalse((root / "bonds.txt").exists())
        self.assertFalse((root / "wallets.txt").exists())

    def test_existing_files_are_not_replaced(self):
        root = keys_dir()
        (root / "bonds.txt").write_text("kept\n")
        with self.assertRaises(FileExistsError):
            self.write(root, lambda key: "addr")
        self.assertEqual((root / "bonds.txt").read_text(), "kept\n")


if __name__ == "__main__":
    unittest.main()
