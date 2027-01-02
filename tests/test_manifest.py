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
    root.chmod(0o755)
    (root / "memory").mkdir()
    (root / "memory" / "ledger.txt").write_text("entry 1\nentry 2\n")
    (root / "notes.md").write_bytes(b"\x00\xffbinary")
    (root / "empty").mkdir()
    (root / "empty.txt").write_text("")
    os.symlink("notes.md", root / "link")
    for path in (root / "memory", root / "empty"):
        path.chmod(0o755)
    for path in (root / "memory" / "ledger.txt", root / "notes.md", root / "empty.txt"):
        path.chmod(0o644)
    return root


def copy_of(root):
    target = Path(tempfile.mkdtemp()) / "copy"
    shutil.copytree(root, target, symlinks=True)
    return target


class TakeTests(unittest.TestCase):
    def test_every_entry_is_listed_with_its_kind(self):
        entries = manifest.entries(manifest.take(folder()))
        self.assertEqual({path: entry["type"] for path, entry in entries.items()},
                         {".": "directory", "empty": "directory", "empty.txt": "file", "link": "symlink", "memory": "directory",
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
        self.assertIn('"entries": 7', text.splitlines()[-1])

    def test_a_name_with_a_newline_or_bytes_that_are_not_text_survives(self):
        root = folder()
        odd = os.fsencode(root) + b"/odd\n\xff name"
        with open(odd, "wb") as handle:
            handle.write(b"x")
        self.assertIsNone(manifest.difference(manifest.take(root), manifest.take(copy_of(root))))
        self.assertEqual(len(manifest.take(root).splitlines()), 9)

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
        self.assertEqual(list(manifest.entries(text)), ["."])
        self.assertIsNone(manifest.difference(text, text))


def one_file():
    """Permission bits are set here, so no test depends on the umask of whoever runs it."""
    root = Path(tempfile.mkdtemp())
    root.chmod(0o755)
    (root / "ledger").write_text("x")
    (root / "ledger").chmod(0o644)
    return root


class AlteredEntryTests(unittest.TestCase):
    """Codex's table: an altered description must be refused in all three comparisons."""
    def setUp(self):
        self.root = one_file()
        self.text = manifest.take(self.root)
        self.line = next(line for line in self.text.splitlines() if '"ledger"' in line)

    def refused_everywhere(self, altered):
        self.assertNotEqual(altered, self.text)
        for first, second in ((self.text, altered), (altered, self.text), (altered, altered)):
            with self.assertRaises(ValueError):
                manifest.difference(first, second)

    def with_line(self, new):
        return self.text.replace(self.line, new)

    def test_a_size_of_true_is_refused(self):
        self.refused_everywhere(self.with_line(self.line.replace('"size": 1', '"size": true')))

    def test_a_size_written_as_a_fraction_is_refused(self):
        self.refused_everywhere(self.with_line(self.line.replace('"size": 1', '"size": 1.0')))

    def test_a_second_size_before_the_first_is_refused(self):
        self.refused_everywhere(self.with_line(self.line.replace('"size": 1', '"size": 0, "size": 1')))

    def test_a_trailer_of_true_values_is_refused(self):
        last = self.text.splitlines()[-1]
        self.refused_everywhere(self.text.replace(last, '{"entries": true, "manifest": true}'))

    def test_a_file_without_a_digest_is_refused(self):
        import json
        entry = json.loads(self.line)
        del entry["sha256"]
        self.refused_everywhere(self.with_line(json.dumps(entry, sort_keys=True)))

    def test_an_unknown_kind_is_refused(self):
        self.refused_everywhere(self.with_line(self.line.replace('"type": "file"', '"type": "mystery"')))

    def test_a_digest_that_is_not_64_hex_digits_is_refused(self):
        import json
        entry = json.loads(self.line)
        for bad in (entry["sha256"][:-1], entry["sha256"].upper(), "g" + entry["sha256"][1:]):
            self.refused_everywhere(self.with_line(json.dumps(dict(entry, sha256=bad), sort_keys=True)))

    def test_an_extra_field_is_refused(self):
        self.refused_everywhere(self.with_line(self.line.replace('"size": 1', '"size": 1, "note": "x"')))

    def test_a_negative_size_and_a_bad_mode_are_refused(self):
        self.refused_everywhere(self.with_line(self.line.replace('"size": 1', '"size": -1')))
        import json
        entry = json.loads(self.line)
        self.refused_everywhere(self.with_line(json.dumps(dict(entry, mode="rw-r--r--"), sort_keys=True)))

    def test_lines_out_of_order_and_respaced_lines_are_refused(self):
        lines = self.text.splitlines()
        self.refused_everywhere("".join(line + "\n" for line in [lines[1], lines[0], lines[2]]))
        self.refused_everywhere(self.with_line(self.line.replace('": ', '":')))

    def test_a_manifest_without_the_folder_s_own_row_is_refused(self):
        lines = [line for line in self.text.splitlines() if '"path": "."' not in line]
        lines[-1] = '{"entries": 1, "manifest": 2}'
        self.refused_everywhere("".join(line + "\n" for line in lines))

    def test_a_well_formed_different_digest_is_a_difference_and_equal_to_itself(self):
        import json
        entry = json.loads(self.line)
        flipped = ("1" if entry["sha256"][0] == "0" else "0") + entry["sha256"][1:]
        altered = self.with_line(json.dumps(dict(entry, sha256=flipped), sort_keys=True))
        self.assertIn("ledger", manifest.difference(self.text, altered))
        self.assertIsNone(manifest.difference(altered, altered))


class AlteredGroupTests(unittest.TestCase):
    """Codex's second table: impossible groups of linked names, wrong types, the trailer's form."""
    def setUp(self):
        import json
        self.json = json
        self.root = one_file()
        os.link(self.root / "ledger", self.root / "other")
        self.text = manifest.take(self.root)
        self.lines = self.text.splitlines()

    def refused_everywhere(self, altered):
        self.assertNotEqual(altered, self.text)
        for first, second in ((self.text, altered), (altered, self.text), (altered, altered)):
            with self.assertRaises(ValueError):
                manifest.difference(first, second)

    def with_entry(self, path, change):
        lines = []
        for line in self.lines:
            item = self.json.loads(line)
            if item.get("path") == path:
                change(item)
                line = self.json.dumps(item, sort_keys=True)
            lines.append(line)
        return "".join(line + "\n" for line in lines)

    def test_a_linked_field_of_null_is_refused(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(linked=None)))

    def test_a_group_naming_an_absent_path_is_refused(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(linked=["absent", "ledger"])))

    def test_a_group_known_to_one_member_only_is_refused(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.pop("linked")))

    def test_members_of_a_group_with_different_bytes_are_refused(self):
        self.refused_everywhere(self.with_entry("other", lambda item: item.update(sha256="0" * 64)))

    def test_members_of_a_group_with_different_modes_or_sizes_are_refused(self):
        self.refused_everywhere(self.with_entry("other", lambda item: item.update(mode="0o600")))
        self.refused_everywhere(self.with_entry("other", lambda item: item.update(size=7)))

    def test_a_group_naming_a_folder_is_refused(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(linked=[".", "ledger"])))

    def test_a_type_that_is_a_list_is_refused_not_an_error(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(type=[])))

    def test_an_object_in_the_linked_list_is_refused_not_an_error(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(linked=[{}, "ledger"])))

    def test_a_kind_or_mode_or_path_of_another_type_is_refused_not_an_error(self):
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(mode=[])))
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(path=[])))
        self.refused_everywhere(self.with_entry("ledger", lambda item: item.update(sha256={})))

    def test_a_respaced_trailer_is_refused(self):
        self.refused_everywhere(self.text.replace(self.lines[-1], self.lines[-1].replace(": ", ":")))

    def test_a_line_that_is_a_number_or_null_is_refused_not_an_error(self):
        for line in ("1", "null", '"text"'):
            self.refused_everywhere(self.text.replace(self.lines[1], line))


class EveryFieldEveryValueTests(unittest.TestCase):
    def test_no_replacement_of_one_field_raises_anything_but_a_refusal_or_compares_equal(self):
        import json
        root = folder()
        os.link(root / "notes.md", root / "notes.again")
        os.mkfifo(root / "pipe")
        text = manifest.take(root)
        lines = text.splitlines()
        values = (None, True, False, 0, 1, 1.0, -1, "", "x", ".", [], ["x"], [{}], {}, {"a": 1}, "0o644", "0" * 64)
        tried = 0
        for number, line in enumerate(lines):
            item = json.loads(line)
            for field in list(item) + ["linked", "extra"]:
                for value in values:
                    if field in item and item[field] == value and type(item[field]) is type(value):
                        continue
                    changed = dict(item, **{field: value})
                    altered = "".join(l + "\n" for l in lines[:number] + [json.dumps(changed, sort_keys=True)]
                                      + lines[number + 1:])
                    tried += 1
                    try:
                        found = manifest.difference(text, altered)
                    except ValueError:
                        continue
                    self.assertIsNotNone(found, (line, field, value))
        self.assertGreater(tried, 500)


class RootTests(unittest.TestCase):
    def test_a_symbolic_link_to_a_folder_gives_the_folder_s_manifest(self):
        root = one_file()
        link = Path(tempfile.mkdtemp()) / "link"
        os.symlink(root, link)
        text = manifest.take(link)
        self.assertEqual(text, manifest.take(root))
        self.assertIsNone(manifest.difference(text, text))
        self.assertEqual(text, manifest.take(str(link) + "/"))

    def test_every_manifest_that_take_returns_can_be_read_back(self):
        for root in (folder(), one_file(), Path(tempfile.mkdtemp())):
            self.assertIn(".", manifest.entries(manifest.take(root)))


class WhatEqualityCoversTests(unittest.TestCase):
    def test_the_folder_s_own_permission_is_compared(self):
        first, second = one_file(), one_file()
        first.chmod(0o700)
        second.chmod(0o755)
        self.assertIn('"."', manifest.difference(manifest.take(first), manifest.take(second)))

    def test_two_names_of_one_file_differ_from_two_equal_files(self):
        first, second = one_file(), one_file()
        os.link(first / "ledger", first / "other")
        (second / "other").write_text("x")
        found = manifest.difference(manifest.take(first), manifest.take(second))
        self.assertIn("ledger", found)
        self.assertIn("other", found)

    def test_two_names_of_one_file_equal_the_same_in_a_copy(self):
        first, second = one_file(), one_file()
        os.link(first / "ledger", first / "other")
        os.link(second / "ledger", second / "other")
        self.assertIsNone(manifest.difference(manifest.take(first), manifest.take(second)))

    def test_a_pipe_s_permission_and_kind_are_compared(self):
        first, second = one_file(), one_file()
        os.mkfifo(first / "pipe", 0o600)
        os.mkfifo(second / "pipe", 0o644)
        (second / "pipe").chmod(0o644)
        self.assertIn("pipe", manifest.difference(manifest.take(first), manifest.take(second)))
        self.assertEqual(manifest.entries(manifest.take(first))["pipe"]["kind"], "fifo")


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
