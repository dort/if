"""The rehearsal chain's genesis files and the reading of the bootstrap node's identity.

shard/rehearsal/genesis_files.py is loaded by path. No node and no Docker is used."""
import hashlib
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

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


def address(key):
    return "addr-" + key[2:4]


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.module = load()
        self.write = self.module.write_genesis_files

    def test_three_validators_are_bonded_and_four_vaults_funded(self):
        root = keys_dir()
        self.write(root, address)
        bonds = (root / "genesis" / "bonds.txt").read_text().splitlines()
        self.assertEqual([line[2:4] for line in bonds], ["01", "02", "03"])
        wallets = (root / "genesis" / "wallets.txt").read_text().splitlines()
        self.assertEqual([line.split(",")[0] for line in wallets],
                         ["addr-01", "addr-02", "addr-03", "addr-04"])
        self.assertTrue(all(line.split(",")[1].isdigit() for line in wallets))

    def test_the_bootstrap_key_is_neither_bonded_nor_funded(self):
        root = keys_dir()
        self.write(root, address)
        self.assertNotIn("0400", (root / "genesis" / "bonds.txt").read_text())
        self.assertNotIn("addr-00", (root / "genesis" / "wallets.txt").read_text())

    def test_a_missing_key_is_refused_and_nothing_is_written(self):
        root = keys_dir(("boot", "validator1", "validator2", "wallet"))
        with self.assertRaises(FileNotFoundError):
            self.write(root, address)
        self.assertFalse((root / "genesis").exists())

    def test_existing_files_are_not_replaced(self):
        root = keys_dir()
        self.write(root, address)
        before = (root / "genesis" / "bonds.txt").read_text()
        with self.assertRaises(FileExistsError):
            self.write(root, lambda key: "other")
        self.assertEqual((root / "genesis" / "bonds.txt").read_text(), before)

    def test_an_interruption_between_the_two_files_leaves_no_genesis(self):
        root = keys_dir()
        calls = []

        def failing(key):
            calls.append(key)
            if len(calls) == 4:
                raise OSError("interrupted")
            return address(key)
        with self.assertRaises(OSError):
            self.write(root, failing)
        self.assertFalse((root / "genesis").exists())
        self.write(root, address)
        self.assertIsNone(self.module.genesis_problem(root, address))

    def test_an_interrupted_write_of_the_second_file_leaves_no_genesis(self):
        root = keys_dir()
        real = Path.write_text
        written = []

        def write_text(path, text, *args, **kwargs):
            written.append(path.name)
            if len(written) == 2:
                raise OSError("disk full")
            return real(path, text, *args, **kwargs)
        with patch.object(Path, "write_text", write_text):
            with self.assertRaises(OSError):
                self.write(root, address)
        self.assertFalse((root / "genesis").exists())
        self.write(root, address)
        self.assertIsNone(self.module.genesis_problem(root, address))


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.module = load()
        self.root = keys_dir()
        self.module.write_genesis_files(self.root, address)
        self.problem = lambda: self.module.genesis_problem(self.root, address)

    def test_files_that_match_the_keys_are_accepted(self):
        self.assertIsNone(self.problem())

    def test_a_missing_wallets_file_is_refused(self):
        (self.root / "genesis" / "wallets.txt").unlink()
        self.assertIn("wallets.txt", self.problem())

    def test_an_empty_bonds_file_is_refused(self):
        (self.root / "genesis" / "bonds.txt").write_text("")
        self.assertIn("bonds.txt", self.problem())

    def test_a_changed_validator_key_is_refused(self):
        (self.root / "validator2" / "f1r3fly.pub.hex").write_text("04" + "EE" * 64)
        self.assertIn("bonds.txt", self.problem())

    def test_a_changed_wallet_key_is_refused(self):
        (self.root / "wallet" / "f1r3fly.pub.hex").write_text("04" + "EE" * 64)
        self.assertIn("wallets.txt", self.problem())

    def test_no_genesis_folder_is_refused(self):
        self.assertIn("genesis", self.module.genesis_problem(keys_dir(), address))


DEFAULT_CONF = """casper {
  fault-tolerance-threshold = 0.1

  heartbeat {
    enabled = true
  }

  genesis-block-data {
    epoch-length = 10
    quarantine-length = 10
  }
}
"""


class NodeConfTests(unittest.TestCase):
    def setUp(self):
        self.conf = load().node_conf

    def test_the_epoch_length_is_replaced_and_nothing_else_changes(self):
        text = self.conf(DEFAULT_CONF, 50, None)
        self.assertEqual(text, DEFAULT_CONF.replace("epoch-length = 10", "epoch-length = 50"))
        self.assertIn("quarantine-length = 10", text)

    def test_an_idle_interval_is_added_inside_the_heartbeat_block(self):
        text = self.conf(DEFAULT_CONF, 50, 300)
        self.assertIn("  heartbeat {\n    enabled = true\n    stale-recovery-min-interval = 300 seconds\n  }", text)

    def test_no_interval_leaves_the_node_s_own_default(self):
        self.assertNotIn("stale-recovery-min-interval", self.conf(DEFAULT_CONF, 50, None))

    def test_a_file_without_the_epoch_line_or_with_two_is_refused(self):
        for text in (DEFAULT_CONF.replace("epoch-length = 10", "epoch-length = 11"),
                     DEFAULT_CONF + "    epoch-length = 10\n", ""):
            with self.assertRaises(ValueError):
                self.conf(text, 50, None)

    def test_a_file_without_an_enabled_heartbeat_or_with_an_interval_already_is_refused(self):
        for text in (DEFAULT_CONF.replace("enabled = true", "enabled = false"),
                     DEFAULT_CONF.replace("    enabled = true", "    enabled = true\n    stale-recovery-min-interval = 9 seconds"),
                     DEFAULT_CONF.replace("  heartbeat {\n    enabled = true\n  }\n", "")):
            with self.assertRaises(ValueError):
                self.conf(text, 50, 30)

    def test_values_that_are_not_whole_positive_numbers_are_refused(self):
        for epoch, interval in ((0, None), (-1, None), (True, None), (50.0, None), (50, 0), (50, -3), (50, 2.5), (50, True)):
            with self.assertRaises(ValueError):
                self.conf(DEFAULT_CONF, epoch, interval)

    def folder_with(self, text):
        folder = Path(tempfile.mkdtemp())
        (folder / "default.conf").write_text(text)
        return folder

    def test_a_default_file_that_is_not_the_one_this_was_written_for_is_refused_and_nothing_is_written(self):
        """Codex's cases: the substitution matched inside a comment, and beside a second heartbeat setting."""
        module = load()
        known = hashlib.sha256(DEFAULT_CONF.encode()).hexdigest()
        altered = (DEFAULT_CONF.replace("    epoch-length = 10", "#    epoch-length = 10"),
                   DEFAULT_CONF + "casper.heartbeat.enabled = false\n",
                   DEFAULT_CONF.replace("  genesis-block-data {", "  heartbeat {\n    enabled = false\n  }\n\n  genesis-block-data {"),
                   DEFAULT_CONF.replace("casper {", "/* casper {").replace("\n}\n", "\n} */\n"),
                   DEFAULT_CONF + "\n", "")
        for text in altered:
            folder = self.folder_with(text)
            with self.assertRaises(ValueError):
                module.write_node_confs(folder, known)
            self.assertEqual([path.name for path in folder.iterdir()], ["default.conf"], text[-60:])

    def test_the_epoch_line_inside_a_comment_is_not_the_epoch_line(self):
        with self.assertRaises(ValueError):
            self.conf(DEFAULT_CONF.replace("    epoch-length = 10", "#    epoch-length = 10"), 50, None)

    def test_the_pinned_digest_is_that_of_upstream_s_file_when_it_is_here(self):
        module = load()
        upstream = PATH.parent / "upstream" / "docker" / "conf" / "default.conf"
        if not upstream.exists():
            self.skipTest("upstream's files are fetched by up.sh and are not in this checkout")
        self.assertEqual(hashlib.sha256(upstream.read_bytes()).hexdigest(), module.DEFAULT_CONF_SHA256)
        for interval in (None, 30):
            self.assertIn("epoch-length = 50", module.node_conf(upstream.read_text(), 50, interval))

    def test_the_files_written_give_each_node_its_interval(self):
        module = load()
        folder = self.folder_with(DEFAULT_CONF)
        module.write_node_confs(folder, hashlib.sha256(DEFAULT_CONF.encode()).hexdigest())
        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["default.conf", "rehearsal-validator2.conf", "rehearsal-validator3.conf", "rehearsal.conf"])
        self.assertNotIn("stale-recovery", (folder / "rehearsal.conf").read_text())
        self.assertIn("= 30 seconds", (folder / "rehearsal-validator2.conf").read_text())
        self.assertIn("= 300 seconds", (folder / "rehearsal-validator3.conf").read_text())
        for name in ("rehearsal.conf", "rehearsal-validator2.conf", "rehearsal-validator3.conf"):
            self.assertIn("epoch-length = 50", (folder / name).read_text())


STAND_IN_KEYGEN = """#!/bin/sh
# Stands in for `docker run ... node keygen /k`: asks twice on the terminal, as the node does.
for argument in "$@"; do case "$argument" in *:/k) folder=${argument%:/k} ;; esac; done
[ -t 0 ] || { echo "no terminal" >&2; exit 6; }
printf 'Password: '; read -r first
printf 'Repeat password: '; read -r second
printf '%s\n%s\n' "$first" "$second" > "$folder/answers"
[ "$first" = "$second" ] || { echo "the passwords differ"; exit 1; }
[ -n "$KEYGEN_FAILS" ] && exit 3
[ -n "$KEYGEN_WRITES_NOTHING" ] && exit 0
printf 'encrypted' > "$folder/f1r3fly.key"
[ -n "$KEYGEN_EMPTY_PUBLIC" ] && : > "$folder/f1r3fly.pub.hex" || printf '04ab' > "$folder/f1r3fly.pub.hex"
echo 'Success!'
"""


class KeygenTests(unittest.TestCase):
    """The node's keygen reads its password from a terminal; keygen() answers through a pseudo-terminal."""
    def setUp(self):
        self.module = load()
        self.top = Path(tempfile.mkdtemp())
        (self.top / "bin").mkdir()
        (self.top / "bin" / "docker").write_text(STAND_IN_KEYGEN)
        (self.top / "bin" / "docker").chmod(0o755)
        self.folder = self.top / "key"
        self.folder.mkdir()
        self.old = dict(os.environ)
        os.environ["PATH"] = f"{self.top / 'bin'}:{os.environ['PATH']}"
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.old)))

    def test_both_prompts_are_answered_with_the_password_and_the_files_are_made(self):
        self.module.keygen(self.folder, "image", "the pass word")
        self.assertEqual((self.folder / "answers").read_text(), "the pass word\nthe pass word\n")
        self.assertTrue((self.folder / "f1r3fly.key").stat().st_size)

    def test_a_password_that_holds_the_word_password_is_not_taken_for_a_prompt(self):
        """Found by the test below: the terminal echoed the answer and the echo counted as a third prompt."""
        self.module.keygen(self.folder, "image", "my password is Password")
        self.assertEqual((self.folder / "answers").read_text(), "my password is Password\n" * 2)

    def test_a_keygen_that_fails_is_an_error(self):
        os.environ["KEYGEN_FAILS"] = "1"
        with self.assertRaises(RuntimeError):
            self.module.keygen(self.folder, "image", "p")

    def test_a_keygen_that_succeeds_and_writes_no_key_is_an_error(self):
        os.environ["KEYGEN_WRITES_NOTHING"] = "1"
        with self.assertRaises(RuntimeError):
            self.module.keygen(self.folder, "image", "p")

    def test_an_empty_public_key_file_is_an_error(self):
        os.environ["KEYGEN_EMPTY_PUBLIC"] = "1"
        with self.assertRaises(RuntimeError):
            self.module.keygen(self.folder, "image", "p")

    def test_a_keygen_that_waits_for_something_else_is_stopped_and_is_an_error(self):
        """Found by breaking the code on purpose: with one prompt unanswered the call never returned."""
        (self.top / "bin" / "docker").write_text("#!/bin/sh\nprintf 'Continue? '\nread -r answer\n")
        started = time.monotonic()
        with self.assertRaises(RuntimeError) as caught:
            self.module.keygen(self.folder, "image", "p", timeout=2)
        self.assertIn("did not finish", str(caught.exception))
        self.assertLess(time.monotonic() - started, 10)

    def test_a_keygen_that_keeps_asking_for_the_password_is_stopped(self):
        (self.top / "bin" / "docker").write_text(
            "#!/bin/sh\nwhile :; do printf 'Password: '; read -r answer; done\n")
        with self.assertRaises(RuntimeError):
            self.module.keygen(self.folder, "image", "p", timeout=2)

    def test_the_password_is_not_put_on_the_command_line(self):
        (self.top / "bin" / "docker").write_text(
            '#!/bin/sh\nprintf "%s\\n" "$@" > "$(dirname "$0")/arguments"\n' + STAND_IN_KEYGEN.split("\n", 1)[1])
        self.module.keygen(self.folder, "image", "secret-password")
        self.assertNotIn("secret-password", (self.top / "bin" / "arguments").read_text())

    def test_make_keys_makes_the_five_keys_once_and_a_password_file_only_its_owner_reads(self):
        keys = self.top / "keys"
        self.module.make_keys(keys, "image")
        self.assertEqual(sorted(path.name for path in keys.iterdir()),
                         ["boot", "password.env", "validator1", "validator2", "validator3", "wallet"])
        self.assertEqual((keys / "password.env").stat().st_mode & 0o777, 0o600)
        password = (keys / "password.env").read_text().strip().split("=", 1)[1]
        self.assertGreaterEqual(len(password), 32)
        self.assertEqual((keys / "boot" / "answers").read_text(), password + "\n" + password + "\n")
        (keys / "boot" / "answers").write_text("kept")
        self.module.make_keys(keys, "image")
        self.assertEqual((keys / "boot" / "answers").read_text(), "kept")


class Result:
    def __init__(self, returncode, stdout=""):
        self.returncode, self.stdout = returncode, stdout


class ChainDataTests(unittest.TestCase):
    """Whether a chain's volumes exist decides between making a genesis and refusing."""
    def setUp(self):
        self.module = load()

    def decide(self, listing, genesis):
        root = keys_dir()
        if genesis:
            self.module.write_genesis_files(root, address)
        return self.module.genesis_step(root, lambda command: listing)

    def test_no_volumes_and_no_genesis_means_make(self):
        self.assertEqual(self.decide(Result(0, ""), False), "make")

    def test_no_volumes_and_a_genesis_means_reuse(self):
        self.assertEqual(self.decide(Result(0, ""), True), "reuse")

    def test_volumes_and_a_genesis_mean_reuse(self):
        self.assertEqual(self.decide(Result(0, "if-rehearsal_boot-data\n"), True), "reuse")

    def test_bootstrap_data_without_a_genesis_is_refused(self):
        with self.assertRaises(RuntimeError):
            self.decide(Result(0, "if-rehearsal_boot-data\n"), False)

    def test_one_surviving_validator_volume_without_a_genesis_is_refused(self):
        with self.assertRaises(RuntimeError):
            self.decide(Result(0, "if-rehearsal_validator2-data\n"), False)

    def test_a_surviving_queue_volume_without_a_genesis_is_refused(self):
        with self.assertRaises(RuntimeError):
            self.decide(Result(0, "if-rehearsal_deploy-queue1-data\n"), False)

    def test_a_failed_inventory_is_refused_whatever_it_printed(self):
        for listing in (Result(2, ""), Result(1, "if-rehearsal_boot-data\n")):
            with self.assertRaises(RuntimeError):
                self.decide(listing, False)
            with self.assertRaises(RuntimeError):
                self.decide(listing, True)

    def test_the_inventory_asks_for_the_project_s_volumes(self):
        asked = []
        self.module.genesis_step(keys_dir(), lambda command: asked.append(command) or Result(0, ""))
        self.assertIn("label=com.docker.compose.project=if-rehearsal", asked[0])


class WaitForNodeIdTests(unittest.TestCase):
    """The identity is accepted only from a log command that succeeded."""
    def setUp(self):
        self.wait = load().wait_for_node_id

    def run_with(self, results):
        results = list(results)
        slept = []
        found = self.wait(lambda command: results.pop(0) if len(results) > 1 else results[0],
                          ["logs"], deadline=9, pause=3, sleep=slept.append)
        return found, slept

    def test_the_identity_is_returned_once_printed(self):
        found, slept = self.run_with([Result(0, ""), Result(0, LINE % ID)])
        self.assertEqual((found, slept), (ID, [3]))

    def test_output_of_a_failed_log_command_is_not_used(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_with([Result(1, LINE % ID)])
        self.assertIn("failed", str(caught.exception))

    def test_an_identity_never_printed_is_refused_after_the_deadline(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_with([Result(0, "")])
        self.assertIn("did not print", str(caught.exception))

    def test_conflicting_identities_are_refused_at_once(self):
        with self.assertRaises(ValueError):
            self.run_with([Result(0, LINE % ID + LINE % ("a" * 40))])


if __name__ == "__main__":
    unittest.main()
