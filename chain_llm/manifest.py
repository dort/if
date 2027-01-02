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
Symbolic links are listed with their target and not followed. Owner and times
are not recorded; a copy to another machine changes them.
"""
import hashlib
import json
import os
import stat
import sys

VERSION = 1


def digest(path):
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def entry_for(path, relative):
    status = os.lstat(path)
    entry = {"path": relative}
    if stat.S_ISLNK(status.st_mode):
        entry.update(type="symlink", target=os.readlink(path))
    elif stat.S_ISDIR(status.st_mode):
        entry.update(type="directory", mode=oct(stat.S_IMODE(status.st_mode)))
    elif stat.S_ISREG(status.st_mode):
        entry.update(type="file", mode=oct(stat.S_IMODE(status.st_mode)), size=status.st_size, sha256=digest(path))
    else:
        entry.update(type="other")
    return entry


def take(root):
    """The manifest of `root` as text. Anything that cannot be read raises; no partial manifest is returned."""
    root = os.fspath(root)
    if not os.path.isdir(root):
        raise NotADirectoryError(f"{root} is not a folder")
    found = []

    def walk(folder, prefix):
        with os.scandir(folder) as listing:
            names = sorted(item.name for item in listing)
        for name in names:
            path, relative = os.path.join(folder, name), prefix + name
            entry = entry_for(path, relative)
            found.append(entry)
            if entry["type"] == "directory":
                walk(path, relative + "/")
    walk(root, "")
    found.sort(key=lambda entry: entry["path"])
    lines = [json.dumps(entry, sort_keys=True) for entry in found]
    lines.append(json.dumps({"manifest": VERSION, "entries": len(found)}, sort_keys=True))
    return "".join(line + "\n" for line in lines)


def entries(text):
    """The entries of a manifest by path. Raises ValueError unless the text is a whole manifest."""
    lines = text.splitlines()
    try:
        parsed = [json.loads(line) for line in lines]
    except ValueError:
        raise ValueError("not a manifest: a line is not JSON") from None
    if not parsed or not all(isinstance(item, dict) for item in parsed):
        raise ValueError("not a manifest: it is empty or a line is not an object")
    last = parsed.pop()
    if last.get("manifest") != VERSION or "path" in last:
        raise ValueError("not a whole manifest: the last line does not count the entries")
    if last.get("entries") != len(parsed):
        raise ValueError(f"not a whole manifest: it counts {last.get('entries')} entries and lists {len(parsed)}")
    by_path = {}
    for item in parsed:
        if not isinstance(item.get("path"), str) or "type" not in item:
            raise ValueError("not a manifest: an entry has no path or no type")
        if item["path"] in by_path:
            raise ValueError("not a manifest: a path is listed twice: " + json.dumps(item["path"]))
        by_path[item["path"]] = item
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
