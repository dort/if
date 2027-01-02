"""The manifest of a folder: every entry with its kind, permission bits, size and SHA-256.

A manifest is taken of an agent's files before they are copied, and the copy is
checked against it before anything is started from the copy.

Usage:
    python -m chain_llm.manifest take FOLDER > MANIFEST     list FOLDER
    python -m chain_llm.manifest check FOLDER MANIFEST      take FOLDER again and compare
    python -m chain_llm.manifest compare MANIFEST MANIFEST  compare two saved manifests

check and compare print one line for each difference and exit 1 if there is any.
Exit status 2 means that no comparison was made: a folder or file could not be
read, or a manifest is empty, cut short or altered.

A manifest is one JSON object per line, ordered by path, and a last line that
counts the entries. A text without that last line, or whose count is wrong, is
not a manifest: an empty or truncated file never compares as equal to anything.
A manifest whose lines are not exactly as `take` writes them is refused too:
a field twice, a number of another type, a missing or extra field, a digest
that is not 64 hexadecimal digits, lines out of order.

What equality covers: the folder's own permission bits (the entry "."), every
path, its kind, permission bits, a file's size and bytes, a symbolic link's
target (not followed), a special file's kind, and which names inside the
folder are one file. What it does not cover: owner, group, times, extended
attributes, and names outside the folder that share a file with one inside.
"""
import hashlib
import json
import os
import re
import stat
import sys

VERSION = 2
MODE = re.compile(r"0o[0-7]{1,4}")
SHA256 = re.compile(r"[0-9a-f]{64}")
KINDS = {stat.S_IFIFO: "fifo", stat.S_IFSOCK: "socket", stat.S_IFCHR: "character device",
         stat.S_IFBLK: "block device"}
FIELDS = {"file": {"path", "type", "mode", "size", "sha256"}, "directory": {"path", "type", "mode"},
          "symlink": {"path", "type", "target"}, "other": {"path", "type", "mode", "kind"}}


def digest(path):
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def entry_for(path, relative, status):
    mode = oct(stat.S_IMODE(status.st_mode))
    entry = {"path": relative}
    if stat.S_ISLNK(status.st_mode):
        entry.update(type="symlink", target=os.readlink(path))
    elif stat.S_ISDIR(status.st_mode):
        entry.update(type="directory", mode=mode)
    elif stat.S_ISREG(status.st_mode):
        entry.update(type="file", mode=mode, size=status.st_size, sha256=digest(path))
    else:
        entry.update(type="other", mode=mode, kind=KINDS.get(stat.S_IFMT(status.st_mode), "unknown"))
    return entry


def take(root):
    """The manifest of `root` as text. Anything that cannot be read raises; no partial manifest is returned.

    The folder itself is the entry ".". Regular files that are one file under several names
    within the folder each carry "linked", the list of those names: a copy that makes them
    separate files with equal bytes is a different folder, because a later write reaches one."""
    root = os.fspath(root)
    if not os.path.isdir(root):
        raise NotADirectoryError(f"{root} is not a folder")
    found = [entry_for(root, ".", os.stat(root))]  # a symbolic link given as the folder means the folder
    names_of = {}

    def walk(folder, prefix):
        with os.scandir(folder) as listing:
            names = sorted(item.name for item in listing)
        for name in names:
            path, relative = os.path.join(folder, name), prefix + name
            status = os.lstat(path)
            entry = entry_for(path, relative, status)
            found.append(entry)
            if entry["type"] == "file" and status.st_nlink > 1:
                names_of.setdefault((status.st_dev, status.st_ino), []).append(entry)
            if entry["type"] == "directory":
                walk(path, relative + "/")
    walk(root, "")
    for group in names_of.values():
        if len(group) > 1:
            for entry in group:
                entry["linked"] = sorted(member["path"] for member in group)
    found.sort(key=lambda entry: entry["path"])
    lines = [json.dumps(entry, sort_keys=True) for entry in found]
    lines.append(json.dumps({"manifest": VERSION, "entries": len(found)}, sort_keys=True))
    return "".join(line + "\n" for line in lines)


def no_repeated_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("a field is given twice")
    return fields


def is_count(value):
    return type(value) is int and value >= 0


def entry_problem(item):
    """What is wrong with one entry's fields and values, or None. Types are checked before use."""
    if not isinstance(item, dict) or not isinstance(item.get("type"), str) or item["type"] not in FIELDS:
        return "an entry has no known type"
    if set(item) - {"linked"} != FIELDS[item["type"]] or ("linked" in item and item["type"] != "file"):
        return "an entry does not have exactly the fields of its type"
    if not isinstance(item["path"], str) or not item["path"]:
        return "an entry has no path"
    if "mode" in item and not (isinstance(item["mode"], str) and MODE.fullmatch(item["mode"])):
        return "a mode is not permission bits in octal"
    if item["type"] == "file" and not (is_count(item["size"]) and isinstance(item["sha256"], str)
                                       and SHA256.fullmatch(item["sha256"])):
        return "a file's size or digest is not well formed"
    if item["type"] == "symlink" and not isinstance(item["target"], str):
        return "a symbolic link's target is not text"
    if item["type"] == "other" and not (isinstance(item["kind"], str)
                                        and item["kind"] in set(KINDS.values()) | {"unknown"}):
        return "a special file's kind is not known"
    if "linked" in item:
        linked = item["linked"]
        if not (isinstance(linked, list) and all(isinstance(name, str) for name in linked)
                and len(linked) > 1 and linked == sorted(set(linked)) and item["path"] in linked):
            return "a list of linked names is not well formed"
    return None


def group_problem(by_path):
    """Names that are one file must all be listed, all say so, and agree in mode, size and bytes."""
    for item in by_path.values():
        for name in item.get("linked", ()):
            other = by_path.get(name)
            if other is None or any(other.get(key) != item[key] for key in ("type", "linked", "mode", "size", "sha256")):
                return "names said to be one file do not agree: " + json.dumps([item["path"], name])
    return None


def entries(text):
    """The entries of a manifest by path. Raises ValueError unless the text is a whole manifest
    exactly as `take` writes one: every line in its written form, every field of the right type,
    no field twice, paths in order, the folder's own entry present and the closing count right."""
    lines = text.splitlines()
    try:
        parsed = [json.loads(line, object_pairs_hook=no_repeated_fields) for line in lines]
    except ValueError as problem:
        raise ValueError(f"not a manifest: a line is not JSON or {problem}") from None
    if not parsed or not all(isinstance(item, dict) for item in parsed):
        raise ValueError("not a manifest: it is empty or a line is not an object")
    last = parsed.pop()
    if set(last) != {"manifest", "entries"} or not is_count(last["entries"]) or type(last["manifest"]) is not int \
            or last["manifest"] != VERSION:
        raise ValueError("not a whole manifest: the last line does not count the entries")
    if last["entries"] != len(parsed):
        raise ValueError(f"not a whole manifest: it counts {last['entries']} entries and lists {len(parsed)}")
    by_path = {}
    previous = None
    for item in parsed:
        found = entry_problem(item)
        if found:
            raise ValueError("not a manifest: " + found)
        if previous is not None and item["path"] <= previous:
            raise ValueError("not a manifest: paths are repeated or out of order at " + json.dumps(item["path"]))
        previous = item["path"]
        by_path[item["path"]] = item
    if any(json.dumps(item, sort_keys=True) != line for item, line in zip(parsed + [last], lines)):
        raise ValueError("not a manifest: a line is not in the form it was written in")
    if by_path.get(".", {}).get("type") != "directory":
        raise ValueError("not a manifest: the folder's own entry is missing")
    found = group_problem(by_path)
    if found:
        raise ValueError("not a manifest: " + found)
    return by_path


def difference(first, second):
    """None if the two manifests list the same entries; otherwise one line for each difference."""
    before, after = entries(first), entries(second)
    lines = []
    for path in sorted(set(before) | set(after)):
        shown = json.dumps(path)
        if path not in after:
            lines.append(f"missing: {shown}")
        elif path not in before:
            lines.append(f"added: {shown}")
        elif before[path] != after[path]:
            changed = sorted(key for key in set(before[path]) | set(after[path])
                             if before[path].get(key) != after[path].get(key))
            lines.append(f"changed ({', '.join(changed)}): {shown}")
    return "\n".join(lines) if lines else None


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def main(arguments=None):
    arguments = sys.argv[1:] if arguments is None else arguments
    try:
        if len(arguments) == 2 and arguments[0] == "take":
            sys.stdout.write(take(arguments[1]))
            return 0
        if len(arguments) == 3 and arguments[0] == "check":
            found = difference(read(arguments[2]), take(arguments[1]))
        elif len(arguments) == 3 and arguments[0] == "compare":
            found = difference(read(arguments[1]), read(arguments[2]))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (OSError, ValueError) as problem:
        made = "manifest" if arguments[0] == "take" else "comparison"
        print(f"no {made} was made: {problem}", file=sys.stderr)
        return 2
    if found:
        print(found)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
