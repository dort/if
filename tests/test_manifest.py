"""The manifest of a folder: what a copy must equal before an agent is started from it."""
import hashlib
import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from chain_llm import manifest


def folder():
    root = Path(tempfile.mkdtemp())
    (root / "memory").mkdir()
    (root / "memory" / "ledger.txt").write_text("entry 1\nentry 2\n")
    (root / "notes.md").write_bytes(b"\x00\xffbinary")
    (root / "empty").mkdir()
    (root / "empty.txt").write_text("")
    os.symlink("notes.md", root / "link")
    return root


def copy_of(root):
    target = Path(tempfile.mkdtemp()) / "copy"
    shutil.copytree(root, target, symlinks=True)
    return target


class TakeTests(unittest.TestCase):
    def test_every_entry_is_listed_with_its_kind(self):
        entries = manifest.entries(manifest.take(folder()))
        self.assertEqual({path: entry["type"] for path, entry in entries.items()},
                         {"empty": "directory", "empty.txt": "file", "link": "symlink", "memory": "directory",
                          "memory/ledger.txt": "file", "notes.md": "file"})

    def test_a_file_carries_its_size_and_digest(self):
        entry = manifest.entries(manifest.take(folder()))["memory/ledger.txt"]
        self.assertEqual(entry["size"], 16)
        self.assertEqual(entry["sha256"], hashlib.sha256(b"entry 1\nentry 2\n").hexdigest())

    def test_a_symlink_carries_its_target_and_is_not_followed(self):
        root = folder()
        os.symlink("/nonexistent/elsewhere", root / "dangling")
        entry = manifest.entries(manifest.take(root))["dangling"]
        self.assertEqual((entry["type"], entry["target"]), ("symlink", "/nonexistent/elsewhere"))

    def test_the_last_line_counts_the_entries(self):
        text = manifest.take(folder())
        self.assertIn('"entries": 6', text.splitlines()[-1])

    def test_a_name_with_a_newline_or_bytes_that_are_not_text_survives(self):
        root = folder()
        odd = os.fsencode(root) + b"/odd\n\xff name"
        with open(odd, "wb") as handle:
            handle.write(b"x")
        self.assertIsNone(manifest.difference(manifest.take(root), manifest.take(copy_of(root))))
        self.assertEqual(len(manifest.take(root).splitlines()), 8)

    def test_a_file_that_cannot_be_read_stops_the_manifest(self):
        root = folder()
        with patch.object(manifest, "digest", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                manifest.take(root)

    def test_a_folder_that_cannot_be_listed_stops_the_manifest(self):
        root = folder()
        real = os.scandir

        def scandir(path):
            if str(path).endswith("memory"):
                raise PermissionError("denied")
            return real(path)
        with patch.object(os, "scandir", scandir):
            with self.assertRaises(PermissionError):
                manifest.take(root)

    def test_a_missing_folder_is_refused(self):
        with self.assertRaises(NotADirectoryError):
            manifest.take(Path(tempfile.mkdtemp()) / "absent")

    def test_a_socket_or_pipe_is_listed_as_other(self):
        root = folder()
        os.mkfifo(root / "pipe")
        self.assertEqual(manifest.entries(manifest.take(root))["pipe"]["type"], "other")


class DifferenceTests(unittest.TestCase):
    def setUp(self):
        self.root = folder()
        self.before = manifest.take(self.root)
        self.copy = copy_of(self.root)

    def found(self):
        return manifest.difference(self.before, manifest.take(self.copy))

    def test_a_faithful_copy_has_no_difference(self):
        self.assertIsNone(self.found())

    def test_one_changed_byte_is_named(self):
        (self.copy / "memory" / "ledger.txt").write_text("entry 1\nentry 3\n")
        self.assertIn("memory/ledger.txt", self.found())

    def test_a_missing_file_is_named(self):
        (self.copy / "notes.md").unlink()
        self.assertIn("notes.md", self.found())

    def test_an_added_file_is_named(self):
        (self.copy / "memory" / "new.txt").write_text("x")
        self.assertIn("memory/new.txt", self.found())

    def test_a_missing_empty_folder_is_named(self):
        (self.copy / "empty").rmdir()
        self.assertIn("empty", self.found())

    def test_a_symlink_replaced_by_the_file_it_pointed_to_is_named(self):
        (self.copy / "link").unlink()
        shutil.copy(self.copy / "notes.md", self.copy / "link")
        self.assertIn("link", self.found())

    def test_a_changed_symlink_target_is_named(self):
        (self.copy / "link").unlink()
        os.symlink("empty.txt", self.copy / "link")
        self.assertIn("link", self.found())

    def test_a_changed_permission_is_named(self):
        (self.copy / "notes.md").chmod(0o600)
        (self.root / "notes.md").chmod(0o644)
        self.before = manifest.take(self.root)
        self.assertIn("notes.md", self.found())

    def test_every_difference_is_listed_not_only_the_first(self):
        (self.copy / "notes.md").unlink()
        (self.copy / "memory" / "ledger.txt").write_text("changed")
        found = self.found()
        self.assertIn("notes.md", found)
        self.assertIn("memory/ledger.txt", found)


class DamagedManifestTests(unittest.TestCase):
    """A manifest that is empty, cut short or altered must never compare as equal."""
    def setUp(self):
        self.text = manifest.take(folder())

    def test_two_empty_texts_are_refused(self):
        with self.assertRaises(ValueError):
            manifest.difference("", "")

    def test_a_manifest_cut_before_its_last_line_is_refused(self):
        cut = "".join(line + "\n" for line in self.text.splitlines()[:-1])
        with self.assertRaises(ValueError):
            manifest.difference(cut, cut)

    def test_a_manifest_with_a_line_removed_is_refused(self):
        lines = self.text.splitlines()
        with self.assertRaises(ValueError):
            manifest.entries("".join(line + "\n" for line in lines[:1] + lines[2:]))

    def test_a_path_listed_twice_is_refused(self):
        lines = self.text.splitlines()
        doubled = lines[:1] + lines[:1] + lines[2:]
        with self.assertRaises(ValueError):
            manifest.entries("".join(line + "\n" for line in doubled))

    def test_text_that_is_not_a_manifest_is_refused(self):
        for text in ("not json\n", "[]\n", '{"entries": 0}\nmore\n'):
            with self.assertRaises(ValueError):
                manifest.entries(text)

    def test_an_empty_folder_has_a_manifest_that_says_so(self):
        text = manifest.take(tempfile.mkdtemp())
        self.assertEqual(manifest.entries(text), {})
        self.assertIsNone(manifest.difference(text, text))


class CommandTests(unittest.TestCase):
    def run_main(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = manifest.main(list(arguments))
            except SystemExit as stop:
                status = stop.code
        return status, out.getvalue(), err.getvalue()

    def test_check_passes_on_a_faithful_copy_and_fails_on_a_changed_one(self):
        root = folder()
        saved = Path(tempfile.mkdtemp()) / "m"
        saved.write_text(manifest.take(root))
        copy = copy_of(root)
        self.assertEqual(self.run_main("check", str(copy), str(saved))[0], 0)
        (copy / "notes.md").write_text("changed")
        status, out, _ = self.run_main("check", str(copy), str(saved))
        self.assertEqual(status, 1)
        self.assertIn("notes.md", out)

    def test_check_against_an_empty_file_fails(self):
        saved = Path(tempfile.mkdtemp()) / "m"
        saved.write_text("")
        self.assertNotEqual(self.run_main("check", str(folder()), str(saved))[0], 0)

    def test_take_of_a_missing_folder_prints_no_manifest(self):
        status, out, _ = self.run_main("take", "/nonexistent/folder")
        self.assertNotEqual(status, 0)
        self.assertEqual(out, "")


if __name__ == "__main__":
    unittest.main()
