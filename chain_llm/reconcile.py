"""Compare a raw archive of records with the bridge's saved calls, attempt by attempt.

The records on the chain cannot show how many calls reached the provider: two
response records for one attempt can be one call published twice, and a call
whose reply was lost leaves no amount. The bridge's state holds the independent
evidence: one file in `calls/` for each (session, attempt) it ever claimed,
created before the provider is called and never created twice. It is evidence
of claims. A claim that was not finished does not show whether the call reached
the provider, and a copy of the state shows nothing about calls made after the
copy was taken: an attempt without a file is absent from this copy. This tool reads
a whole archive (chain_llm.export_records) and a copy of the bridge's state
folder and says, for each attempt, whether they tell one story.

Usage:
    python -m chain_llm.reconcile ARCHIVE BRIDGE_STATE_FOLDER

It prints deploy IDs, sessions, attempt numbers and counts. It prints nothing
of what a request or an answer says.

Exit status 0: no difference. 1: differences, one line each. 2: no comparison
was made, because the archive is not whole, the state folder has no `calls`
folder, a file there is not a saved call, there is neither a request record
nor a saved call to compare, or the archive holds request records
that belong to no attempt (ambiguous, or without a well-formed session and
attempt). Those have to be settled by a person first.

What a saved call means here:
    answered   the provider answered; the file holds the status and the bytes
    unknown    no HTTP response arrived; the provider may have served the call
    sent       the claim was made and the bridge stopped before saving how the
               call ended; the provider may have served the call
For each request record of the attempt the bridge publishes one response:
"rejected" if the request's bytes are not the call's, else "answered" with the
saved status and bytes, else "unknown".

A saved call without a response record is reported and is not a difference:
the bridge may have stopped before publishing, or the owner closed the request.
"""
import base64
import binascii
import hashlib
import json
import re
import sys
from pathlib import Path

from chain_llm import export_records
from chain_llm.identity import attempt_identity, well_formed_request

CALL_FILE = re.compile(r"([A-Za-z0-9-]{1,64})\.(0|[1-9][0-9]*)\.json\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
STATES = ("answered", "unknown", "sent")


class NoComparison(Exception):
    pass


def saved_calls(state):
    """{(session, attempt): call} from the `calls` folder of a copy of the bridge's state."""
    folder = Path(state) / "calls"
    if not folder.is_dir():
        raise NoComparison(f"{folder} is not a folder")
    calls = {}
    for path in sorted(folder.iterdir()):
        named = CALL_FILE.match(path.name)
        if not named:
            raise NoComparison(f"{path.name} in the calls folder is not named session.attempt.json")
        try:
            call = json.loads(path.read_text())
        except (OSError, ValueError):
            raise NoComparison(f"{path.name} cannot be read as JSON") from None
        if not well_formed_call(call):
            raise NoComparison(f"{path.name} is not a saved call")
        calls[named.group(1), int(named.group(2))] = call
    return calls


def well_formed_call(call):
    if not isinstance(call, dict) or call.get("state") not in STATES:
        return False
    if not (isinstance(call.get("request_sha256"), str) and SHA256.match(call["request_sha256"])
            and isinstance(call.get("request_deploy_id"), str) and call["request_deploy_id"]):
        return False
    if "sequence" in call and (type(call["sequence"]) is not int or call["sequence"] < 1):
        return False  # a call from before the bounds has no sequence number
    if call["state"] != "answered":
        return True
    if type(call.get("status")) is not int or not isinstance(call.get("response"), str):
        return False
    try:
        answer = base64.b64decode(call["response"], validate=True)
    except (binascii.Error, ValueError):
        return False
    # Several texts can decode to the same bytes. The bridge decodes the saved answer and encodes the
    # bytes again for the response record, so only the text it writes itself compares with a response.
    return base64.b64encode(answer).decode() == call["response"]


def digest_of(request):
    return hashlib.sha256(base64.b64decode(request["body"], validate=True)).hexdigest()


def well_formed_response(record):
    """True if a response record has the fields the bridge writes, each of the type it writes."""
    return (isinstance(record.get("request"), str) and record["request"] != ""
            and record.get("outcome") in ("answered", "unknown", "rejected")
            and type(record.get("status")) is int and isinstance(record.get("body"), str))


def expected_response(call, request):
    """(outcome, status, body in base64) of the response the bridge publishes for this request record."""
    if digest_of(request) != call["request_sha256"]:
        return "rejected", 0, ""
    if call["state"] == "answered":
        return "answered", call["status"], call["response"]
    return "unknown", 0, ""


def compare(rows, calls):
    """(differences, counts) for the rows of an archive and the saved calls."""
    attempts, by_id = {}, {}
    for row in rows:
        record = row["record"]
        if row["signer"] == "iter" and record.get("kind") == "request":
            identity = attempt_identity(record)
            if row.get("ambiguous") or not well_formed_request(record):
                raise NoComparison(f"request record {row['deploy_id'][:16]} belongs to no attempt the bridge answers "
                                   f"({'ambiguous' if row.get('ambiguous') else 'not a well-formed request'})")
            attempts.setdefault(identity, []).append(row)
            by_id[row["deploy_id"]] = (identity, record)
    responses = {}  # request deploy ID -> [response rows]
    differences = []
    for row in rows:
        record = row["record"]
        if row["signer"] == "bridge" and record.get("kind") == "response":
            if not well_formed_response(record):
                differences.append(f"response {row['deploy_id'][:16]} is not in the form the bridge writes")
                continue
            named = by_id.get(record["request"])
            if named is None:
                differences.append(f"response {row['deploy_id'][:16]} names a request that is not in the archive")
            elif attempt_identity(record) != named[0]:
                differences.append(f"response {row['deploy_id'][:16]} names request {record.get('request')[:16]} "
                                   f"and another session or attempt")
            else:
                responses.setdefault(record["request"], []).append(row)
    unpublished = 0
    for identity in sorted(set(attempts) | set(calls)):
        where = f"{identity[0]} attempt {identity[1]}"
        requests, call = attempts.get(identity, []), calls.get(identity)
        if not requests:
            differences.append(f"{where}: a saved call and no request record in the archive")
            continue
        answers = [(request, row) for request in requests for row in responses.get(request["deploy_id"], [])]
        if call is None:
            differences += [f"{where}: response {row['deploy_id'][:16]} and no saved call" for _, row in answers]
            continue
        claimant = [request for request in requests if request["deploy_id"] == call["request_deploy_id"]]
        if not claimant:
            differences.append(f"{where}: the saved call names request {call['request_deploy_id'][:16]}, "
                               f"which is not a request record of this attempt")
        elif digest_of(claimant[0]["record"]) != call["request_sha256"]:
            # The bridge saves the digest of the request that made the claim before it calls the provider.
            differences.append(f"{where}: request {call['request_deploy_id'][:16]} made the saved call, and its "
                               f"bytes in the archive are not the bytes the call was made with")
        for request, row in answers:
            record = row["record"]
            published = (record["outcome"], record["status"], record["body"])
            if published != expected_response(call, request["record"]):
                differences.append(f"{where}: response {row['deploy_id'][:16]} is not what the saved call gives "
                                   f"for request {request['deploy_id'][:16]}")
        unpublished += not answers
    sequences = {}
    for identity, call in sorted(calls.items()):
        if "sequence" in call:
            sequences.setdefault(call["sequence"], []).append(f"{identity[0]} attempt {identity[1]}")
    differences += [f"sequence number {number} is held by more than one saved call: {', '.join(holders)}"
                    for number, holders in sorted(sequences.items()) if len(holders) > 1]
    counts = {"calls": len(calls), "attempts": len(attempts), "requests": sum(map(len, attempts.values())),
              "with_call": len(set(attempts) & set(calls)), "unclaimed": len(set(attempts) - set(calls)),
              "unpublished": unpublished}
    counts.update({state: sum(call["state"] == state for call in calls.values()) for state in STATES})
    return differences, counts


def reported_costs(calls):
    """The cost each answered call reports, for those that report one."""
    costs = []
    for call in calls.values():
        if call["state"] != "answered":
            continue
        try:
            cost = json.loads(base64.b64decode(call["response"])).get("usage", {}).get("cost")
        except (ValueError, AttributeError):
            continue
        if type(cost) in (int, float):
            costs.append(cost)
    return costs


def plural(number, one, many):
    return f"{number} {one if number == 1 else many}"


def main(arguments=None):
    arguments = sys.argv[1:] if arguments is None else arguments
    if len(arguments) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        with open(arguments[0], encoding="utf-8") as file:
            rows, closing = export_records.read(file.read())
        calls = saved_calls(arguments[1])
        differences, counts = compare(rows, calls)
        if not counts["attempts"] and not calls:
            raise NoComparison("the archive holds no request record and no saved call is in the folder")
    except (OSError, ValueError, NoComparison) as problem:
        print(f"no comparison was made: {problem}", file=sys.stderr)
        return 2
    print(f"archive: {plural(closing['records'], 'record', 'records')} from block {closing['from_height']} to the "
          f"last finalized block {closing['tip_height']}")
    print(f"{plural(counts['calls'], 'saved call', 'saved calls')}: {counts['answered']} answered, "
          f"{counts['unknown']} with an unknown outcome, {counts['sent']} claimed and not finished")
    print(f"{plural(counts['attempts'], 'attempt', 'attempts')} in the archive, {counts['with_call']} with a saved "
          f"call, in {plural(counts['requests'], 'request record', 'request records')}")
    if counts["unclaimed"]:
        print(f"{plural(counts['unclaimed'], 'attempt has', 'attempts have')} no saved call in this copy of the "
              f"bridge's state. An older copy would show the same for a call made after it was taken")
    if counts["sent"]:
        print(f"{plural(counts['sent'], 'saved call was', 'saved calls were')} claimed and not finished: the file "
              f"does not show whether the call reached the provider")
    if counts["unpublished"]:
        print(f"{plural(counts['unpublished'], 'saved call has', 'saved calls have')} no response record in the archive")
    costs = reported_costs(calls)
    print(f"cost in the {plural(len(costs), 'answered call that reports', 'answered calls that report')} one: "
          f"${sum(costs):.6f}")
    unsaved = counts["unknown"] + counts["sent"]
    if unsaved:
        print(f"{plural(unsaved, 'saved call has', 'saved calls have')} no saved answer: the provider may have served "
              f"{'it' if unsaved == 1 else 'them'}, and {'it' if unsaved == 1 else 'they'} may have been charged")
    for difference in differences:
        print("DIFFERENCE: " + difference)
    print("no difference between the archive and the saved calls" if not differences
          else plural(len(differences), "difference", "differences"))
    return 1 if differences else 0


if __name__ == "__main__":
    sys.exit(main())
