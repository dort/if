"""Write every finalized record of given signers, with the block each was finalized in.

This is the raw archive from which the readable transcript is made. One JSON
object per line, lowest block first: height, block hash and block time (in
milliseconds, as the node gives it), deploy ID, the signer's name, and the
record. The last line counts the records and says what was read: the lowest
height asked for, the height and hash of the node's last finalized block at
that moment, and the signers' public keys. A text without that line, or whose
count is wrong, is not an export, so a file that is empty or cut short is
refused by `read`.

An export is written only from one read, by a new reader, that was complete:
every block from the lowest height to the last finalized block was served,
every deploy of the signers had a final status, and every record was there. A
reader that is polled again returns only what is new since its last poll, so
a second try with the same reader would leave out what the first returned.

A deploy that stored more than one request record is kept with all of them,
each marked "ambiguous": nothing can refer to one of them, the bridge is
given none of them, and an archive must still hold them. Within one block
the ordinary records come first, in the block's order of deploys, and the
ambiguous ones after them: the order of lines within a block is therefore
not the order of deploys.

`read` also refuses rows that contradict each other: two heights or times
for one block, two signers or blocks for one deploy, a record at the last
finalized block's height in another block, and marks of ambiguity that do
not agree with how many request records a deploy has.

Usage:
    python -m chain_llm.export_records --iter-public-key HEX --bridge-public-key HEX --owner-public-key HEX \\
        [--observer-grpc-address 127.0.0.1:40451] [--start-height N] [--tries N] > FILE

Exit status 2 means that no export was written; what the read waits for is
printed to standard error.
"""
import argparse
import json
import sys
import time

VERSION = 1
ROW_FIELDS = {"height", "block", "time", "deploy_id", "signer", "record"}
CLOSING_FIELDS = {"export", "records", "from_height", "tip_height", "tip_block", "signers"}


class Incomplete(Exception):
    """The read was not complete; the message says what it waits for."""


def export(client, signers, from_height):
    """The export as text. `signers` maps a public key in hex to the name written for it."""
    from chain_llm import records  # needs the node client; reading an export does not
    if not is_count(from_height):
        raise ValueError(f"the lowest height to read must be a whole number from 0 up, not {from_height!r}")
    rows = []

    def keep(block, deploy_id, signer, record, left_out):
        row = {"height": block.blockInfo.blockNumber, "block": block.blockInfo.blockHash,
               "time": block.blockInfo.timestamp, "deploy_id": deploy_id, "signer": signers[signer], "record": record}
        rows.append(dict(row, ambiguous=True) if left_out else row)

    reader = records.FinalizedRecords(client, list(signers), from_height, on_record=keep)
    reader.poll()
    if not reader.complete:
        waits = "; ".join(f"{reason} ({'height ' + str(height) + ', ' if height is not None else ''}{name})"
                          for height, name, reason in reader.incomplete) or "the node gave no complete read"
        raise Incomplete(waits)
    rows.sort(key=lambda row: (row["height"], row["block"]))  # stable: the order within a block is kept
    closing = {"export": VERSION, "records": len(rows), "from_height": from_height,
               "tip_height": reader.newest_height, "tip_block": reader.newest_block, "signers": dict(signers)}
    text = "".join(json.dumps(line, sort_keys=True) + "\n" for line in rows + [closing])
    read(text)  # nothing is returned that this module would itself refuse
    return text


def no_repeated_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("a field is given twice")
    return fields


def is_count(value):
    return type(value) is int and value >= 0


def read(text):
    """(rows, closing line) of an export. Raises ValueError unless the text is a whole export exactly
    as `export` writes one."""
    lines = text.splitlines()
    try:
        parsed = [json.loads(line, object_pairs_hook=no_repeated_fields) for line in lines]
    except ValueError as problem:
        raise ValueError(f"not an export: a line is not JSON or {problem}") from None
    if not parsed or not all(isinstance(item, dict) for item in parsed):
        raise ValueError("not an export: it is empty or a line is not an object")
    closing = parsed.pop()
    if set(closing) != CLOSING_FIELDS or type(closing["export"]) is not int or closing["export"] != VERSION \
            or not all(is_count(closing[name]) for name in ("records", "from_height", "tip_height")) \
            or not isinstance(closing["tip_block"], str) or not isinstance(closing["signers"], dict) \
            or not all(isinstance(name, str) for name in closing["signers"].values()):
        raise ValueError("not a whole export: the last line does not say what was read")
    if closing["records"] != len(parsed):
        raise ValueError(f"not a whole export: it counts {closing['records']} records and lists {len(parsed)}")
    names = set(closing["signers"].values())
    previous = None
    for row in parsed:
        if set(row) - {"ambiguous"} != ROW_FIELDS or row.get("ambiguous", True) is not True:
            raise ValueError("not an export: a record does not have exactly its fields")
        if not (is_count(row["height"]) and is_count(row["time"]) and isinstance(row["block"], str)
                and isinstance(row["deploy_id"], str) and row["deploy_id"] and isinstance(row["record"], dict)
                and isinstance(row["signer"], str) and row["signer"] in names):
            raise ValueError("not an export: a field of a record is not well formed")
        if not closing["from_height"] <= row["height"] <= closing["tip_height"]:
            raise ValueError("not an export: a record lies outside the heights the last line names")
        place = (row["height"], row["block"])
        if previous is not None and place < previous:
            raise ValueError("not an export: records are out of order")
        previous = place
    if any(json.dumps(item, sort_keys=True) != line for item, line in zip(parsed + [closing], lines)):
        raise ValueError("not an export: a line is not in the form it was written in")
    found = contradiction(parsed, closing)
    if found:
        raise ValueError("not an export: " + found)
    return parsed, closing


def contradiction(rows, closing):
    """What rows that are each well formed say against each other, or None.

    A block has one height and one time. Only the node's last finalized block lies at its height.
    A deploy has one signer and lies in one block. A deploy's request records are marked ambiguous
    exactly when it stored more than one, and nothing but a request is marked."""
    blocks, deploys, requests = {}, {}, {}
    for row in rows:
        if blocks.setdefault(row["block"], (row["height"], row["time"])) != (row["height"], row["time"]):
            return f"block {row['block'][:16]} is given two heights or two times"
        if (row["height"] == closing["tip_height"]) != (row["block"] == closing["tip_block"]):
            return "a record at the last finalized block's height is in another block, or the reverse"
        if deploys.setdefault(row["deploy_id"], (row["signer"], row["block"])) != (row["signer"], row["block"]):
            return f"deploy {row['deploy_id'][:16]} is given two signers or two blocks"
        is_request = row["record"].get("kind") == "request"
        if "ambiguous" in row and not is_request:
            return f"a record of deploy {row['deploy_id'][:16]} that is not a request is marked ambiguous"
        if is_request:
            requests.setdefault(row["deploy_id"], []).append("ambiguous" in row)
    for deploy_id, marks in requests.items():
        if any(mark != (len(marks) > 1) for mark in marks):
            return f"the request records of deploy {deploy_id[:16]} are not marked as their number requires"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--iter-public-key", required=True)
    parser.add_argument("--bridge-public-key", required=True)
    parser.add_argument("--owner-public-key", required=True)
    parser.add_argument("--observer-grpc-address", default="127.0.0.1:40451")
    parser.add_argument("--start-height", type=int, default=1, help="lowest block height to read")
    parser.add_argument("--tries", type=int, default=10, help="how many complete reads to attempt, 6 seconds apart")
    arguments = parser.parse_args()
    from chain_llm import records
    signers = {arguments.iter_public_key: "iter", arguments.bridge_public_key: "bridge",
               arguments.owner_public_key: "owner"}
    if len(signers) != 3:
        parser.error("the three public keys must differ")
    if arguments.start_height < 0:
        parser.error("--start-height must be 0 or more")
    if arguments.tries < 1:
        parser.error("--tries must be at least 1")
    observer = records.connect(arguments.observer_grpc_address)
    for attempt in range(arguments.tries):
        try:
            text = export(observer, signers, arguments.start_height)
        except Incomplete as problem:
            waits = str(problem)
            time.sleep(6 if attempt + 1 < arguments.tries else 0)
            continue
        sys.stdout.write(text)
        return 0
    print(f"no export was written: after {arguments.tries} reads the last one still waited for: {waits}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
