"""The bridge between the shard and the model provider.

It reads finalized request records signed by iter from its own node, sends each
request body to the provider once, and stores the provider's answer on chain as
a response record. A request is sent to the provider only after the deploy that
recorded it is finalized.

After a call whose outcome is unknown (the provider may have served it and its
answer cannot be read), no later request from iter is sent to the provider until
a supersede record names the request with the unknown outcome. The same holds
after the outcome "rejected". Iter's own loop keeps the same rule. The bridge
keeps it too, so that the rule does not depend on the files in iter's work
directory.

Who may end a hold (the owner's bounds of 2026-12-26):
  - The owner, with a supersede record signed by the owner's key, always.
  - Iter, with a supersede record signed by its own key, once per step and at most
    AUTOMATIC_RELEASES_PER_DAY times in any 24 hours. A step of iter's ends when
    an answer holds a tool call, which the bridge sees in the answers it stores:
    after one release of iter's is honoured, no other is until the provider has
    given such an answer in a call made after that release. An answer saved
    earlier and published again for a later request record does not count.
For each supersede record of iter's the bridge stores a release record on chain
that says "honoured" or "refused" and which rule decided. A refused one changes
nothing, and is not decided again later. If the request is not held (the owner
released it first, or it never had an unknown outcome), the record says
"honoured" with the rule "not-held", and nothing is counted.

Usage:
    python -m chain_llm.bridge --state-dir DIR --node-grpc-address 127.0.0.1:40421 \
        --signing-key-file FILE --iter-public-key HEX --owner-public-key HEX --provider-url URL \
        [--provider-key-file FILE] [--start-height N] [--send-attempt-headers]

State kept on disk under --state-dir, so that a restart never repeats a call:
    calls/<session>.<attempt>.json   one file per provider call, created before the call
    replies/<request deploy ID>      the signed response deploy, saved before it is sent
    unresolved.json                  request deploy IDs with outcome "unknown" or "rejected" that no honoured
                                     supersede record names yet
    allowance.json                   the decisions on iter's supersede records, and the order of provider calls
                                     and honoured releases (see Bridge.__init__)
    releases/<supersede deploy ID>   the signed release deploy, saved before it is sent
    next_height                      where reading the chain resumes; it never passes a request that is not yet answered
    lock                             held by the running bridge; a second bridge on the same directory exits
"""
import argparse
import base64
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import grpc
from f1r3fly.client import DeployAdmissionRefused, F1r3flyClientException
from f1r3fly.crypto import PrivateKey

from chain_llm import records

PROVIDER_TIMEOUT_SECONDS = 600
FINALIZATION_TIMEOUT_SECONDS = 300
POLL_SECONDS = 2
# After a restart the chain is read again from this many blocks before the saved
# height. Records already answered are recognised by their deploy ID.
RESCAN_OVERLAP_BLOCKS = 20
# The owner's bound on supersede records signed by iter that the bridge honours in any 24 hours.
AUTOMATIC_RELEASES_PER_DAY = 5
# The session ID becomes part of a file name under calls/.
_SESSION = re.compile(r"[A-Za-z0-9-]{1,64}\Z")


def write_durably(path, data):
    """Replaces the file's content so that a crash leaves either the old or the new content."""
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def wait_for_provider_key(path):
    """Returns the provider API key once the file holds one. The key is entered by
    hand after the bridge has started, so the file is absent or empty at first."""
    announced = False
    while not (path.exists() and path.read_text().strip()):
        if not announced:
            print(f"waiting for the provider key to be written to {path}", flush=True)
            announced = True
        time.sleep(1)
    print("provider key read", flush=True)
    return path.read_text().strip()


def well_formed(request):
    """True if a request record has the fields and value shapes the bridge relies on."""
    session, attempt, body = request.get("session"), request.get("attempt"), request.get("body")
    if not (isinstance(session, str) and _SESSION.match(session)):
        return False
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 0:
        return False
    try:
        base64.b64decode(body, validate=True)
    except (TypeError, ValueError):
        return False
    return True


def holds_tool_call(response):
    """True if the response record is a provider answer with HTTP status 200 whose first choice holds a tool
    call. Iter's loop ends a step on such an answer and on no other (iter/iter.py)."""
    if response["status"] != 200:
        return False
    try:
        return bool(json.loads(base64.b64decode(response["body"]))["choices"][0]["message"].get("tool_calls"))
    except (ValueError, LookupError, AttributeError, TypeError):
        return False


class HighestBlockSeen:
    """The highest last finalized block any poll of the reader has seen, kept in a file across restarts.

    A node that is restarting can report an older last finalized block. A read up to an older block can be
    complete as far as it goes and still lack a supersede or response above it, so the bridge treats such a
    read like a partial one. The reader calls note() at the start of every poll, before it asks for any
    block: a poll that raises part-way, or a process that ends during the walk, has already recorded the
    height. It is an object of its own, and not a method of the bridge, so that the reader holds no
    reference to the bridge."""

    def __init__(self, path):
        self.path = path
        self.height = self.saved = int(path.read_text()) if path.exists() else 0

    def note(self, height):
        # The height is kept in memory first, so that a write that fails does not lose it for this process,
        # and whatever is not yet in the file is written at every call, so that a write that failed is
        # made again by the next poll even when the node's last finalized block has not moved.
        self.height = max(self.height, height)
        if self.saved < self.height:
            write_durably(self.path, str(self.height).encode())
            self.saved = self.height


class Bridge:
    def __init__(self, arguments):
        self.state = Path(arguments.state_dir)
        (self.state / "calls").mkdir(parents=True, exist_ok=True)
        (self.state / "replies").mkdir(exist_ok=True)
        (self.state / "releases").mkdir(exist_ok=True)
        # One bridge per state directory. A second one would mark the first one's
        # calls in progress as "unknown" and publish a conflicting response. The
        # lock is held until this process exits.
        self.lock = open(self.state / "lock", "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit(f"another bridge is already using the state directory {self.state}")
        self.key = PrivateKey.from_hex(Path(arguments.signing_key_file).read_text().strip())
        self.public_key = self.key.get_public_key().to_hex()
        self.iter_public_key = arguments.iter_public_key
        self.owner_public_key = arguments.owner_public_key
        self.provider_url = arguments.provider_url
        self.provider_key = wait_for_provider_key(Path(arguments.provider_key_file)) if arguments.provider_key_file else None
        self.send_attempt_headers = arguments.send_attempt_headers
        self.client = records.connect(arguments.node_grpc_address)
        self.requests = {}          # request deploy ID -> request record, finalized and not yet answered on chain
        self.answered = set()       # request deploy IDs that have a finalized response record or supersede record
        self.read_from = {}         # request deploy ID -> a height at or below the block that holds the request
        # Request deploy IDs answered with outcome "unknown" and not named by a supersede record. While there
        # is one, later requests are held. A state directory from before this rule has no such file, and
        # unknown outcomes older than the file are not held against iter.
        self.unresolved_file = self.state / "unresolved.json"
        self.unresolved = set(json.loads(self.unresolved_file.read_text())) if self.unresolved_file.exists() else set()
        self.held = set()           # held requests already reported in the log
        # decisions: supersede deploy ID (signed by iter) -> {"request", "decision", "rule", "time", and
        # "published" once the release record is finalized}. Kept for
        # good, so that reading a supersede record again never changes what was decided for it.
        self.allowance_file = self.state / "allowance.json"
        # sequence: a counter that grows by one with every provider call and every honoured release of
        # iter's, so that the two can be put in order without a clock. step_ended: the sequence number of
        # the newest provider call whose answer holds a tool call. released: the sequence number of the
        # newest honoured release of iter's. Iter's step has ended since that release if step_ended > released.
        self.allowance = (json.loads(self.allowance_file.read_text()) if self.allowance_file.exists()
                          else {"sequence": 1, "step_ended": 1, "released": 0, "decisions": {}})

        # A call file left in state "sent" means the previous process stopped
        # between sending a request and saving the answer. The provider may have
        # served it, so the outcome is unknown and the call is never repeated.
        for path in (self.state / "calls").glob("*.json"):
            call = json.loads(path.read_text())
            if call["state"] == "sent":
                call["state"] = "unknown"
                write_durably(path, json.dumps(call).encode())

        self.start_height = arguments.start_height
        self.highest_block = HighestBlockSeen(self.state / "highest_block_seen")
        self.chain = self.reader_from_saved_height()
        self.incomplete_read_reported = None  # what the last report of an incomplete read said it waited for
        self.ambiguous_reported = set()       # deploys already reported for holding more than one request

    def reader_from_saved_height(self):
        height_file = self.state / "next_height"
        if height_file.exists():
            saved_height = int(height_file.read_text())
            from_height = max(self.start_height, saved_height - RESCAN_OVERLAP_BLOCKS)
        else:
            saved_height = from_height = self.start_height
        # The reader starts RESCAN_OVERLAP_BLOCKS below the saved height. While the node's last finalized
        # block is still below the saved height (the node is restarting and has not caught up), a request
        # in that stretch can be visible before the response that answers it. The reader returns nothing
        # until the node is back at the height this bridge had read through.
        return records.FinalizedRecords(self.client, [self.iter_public_key, self.owner_public_key, self.public_key],
                                        from_height, read_through=saved_height,
                                        on_newest_height=self.highest_block.note)

    def run(self):
        while True:
            try:
                self.serve_new_records()
            except (grpc.RpcError, F1r3flyClientException, TimeoutError) as error:
                # The node did not answer or did not finalize in time, for example
                # while it restarts. Exiting would lose the provider key, which is
                # held only in memory. A read that failed part-way may have dropped
                # records, so reading starts again from the saved height; requests
                # and saved answers are recognised by their deploy ID.
                print(f"node request failed ({type(error).__name__}); reading again from the saved height",
                      file=sys.stderr, flush=True)
                self.chain = self.reader_from_saved_height()
            time.sleep(POLL_SECONDS)

    def serve_new_records(self):
        # Read every record up to the newest block before answering anything,
        # so that a request whose response is already on chain is not answered twice.
        found = self.chain.poll()
        if not self.chain.complete or self.chain.newest_height < self.highest_block.height:
            # The node did not serve a block, or has no final status or no record yet for a deploy, somewhere
            # between the saved height and its last finalized block. A record that is missing could be the
            # supersede or the response that closes a request this poll did return, so nothing is answered,
            # released or saved in this pass. The reader is made again from the saved height: the next poll
            # that is complete returns the records of that whole stretch together, and requests and saved
            # answers are recognised by their deploy ID. A node that never serves the block (one that joined
            # the shard late and does not hold it) keeps the bridge here; that is reported once.
            waiting = "; ".join(f"{reason}: {'' if height is None else f'height {height}, '}{(name or '')[:16]}"
                                for height, name, reason in self.chain.incomplete[:5]) or "an older block than seen before"
            if waiting != self.incomplete_read_reported:
                # Said once for each thing waited for, and again when what is waited for changes.
                self.incomplete_read_reported = waiting
                print(f"the node has not served every record up to finalized block {self.highest_block.height} "
                      f"(its last finalized block is {self.chain.newest_height}); nothing is answered until it "
                      f"has. Waiting for: {waiting}", file=sys.stderr, flush=True)
            self.chain = self.reader_from_saved_height()
            return
        self.incomplete_read_reported = None
        for height, deploy_id in self.chain.ambiguous:
            if deploy_id not in self.ambiguous_reported:
                self.ambiguous_reported.add(deploy_id)
                print(f"deploy {deploy_id} at height {height} stored more than one request record. A request is "
                      "known by its deploy ID, so none of them is answered.", file=sys.stderr, flush=True)
        read_from = self.chain.lowest_read  # every record in `found` lies at or above this height
        for deploy_id, signer, record in found:
            if signer == self.public_key and record.get("kind") == "response":
                self.answered.add(record.get("request"))
            elif signer in (self.iter_public_key, self.owner_public_key) and record.get("kind") == "supersede":
                request = record.get("request")
                if signer == self.iter_public_key and not self.automatic_release(deploy_id, request):
                    continue  # refused: the hold stays until the owner's supersede names the request
                # The wait for this request is given up and iter may ask again for the same step. Answering it now
                # would be a provider call whose answer nobody reads, so it is treated as closed.
                self.answered.add(request)
                if request in self.unresolved:
                    self.unresolved.discard(request)
                    write_durably(self.unresolved_file, json.dumps(sorted(self.unresolved)).encode())
            elif signer == self.iter_public_key and record.get("kind") == "request":
                if well_formed(record):
                    self.requests[deploy_id] = record
                    self.read_from.setdefault(deploy_id, read_from)
                else:
                    print(f"ignoring malformed request record in deploy {deploy_id[:16]}", file=sys.stderr)
        for deploy_id in [d for d in self.requests if d not in self.answered]:   # in the order they are on chain
            # A request whose answer is already saved is published in any case: no provider call is left to make.
            if self.unresolved - {deploy_id} and not (self.state / "replies" / deploy_id).exists():
                if deploy_id not in self.held:
                    self.held.add(deploy_id)
                    print(f"holding request {deploy_id[:16]}: an earlier request has an unknown outcome and no "
                          "supersede record. The owner ends the hold with:", flush=True)
                    for unresolved in sorted(self.unresolved):
                        print(f"  shard/supersede.sh {unresolved}", flush=True)
                continue
            self.answer(deploy_id, self.requests[deploy_id])
        for deploy_id in self.answered:
            self.requests.pop(deploy_id, None)
            self.read_from.pop(deploy_id, None)
        # A request that is held, or whose response deploy was not finalized, exists only in this process's
        # memory. The saved height stays where a restarted bridge, which reads from RESCAN_OVERLAP_BLOCKS
        # before it, reads every such request again.
        resume = min([self.chain.next_height] + [height + RESCAN_OVERLAP_BLOCKS for height in self.read_from.values()])
        write_durably(self.state / "next_height", str(resume).encode())

    def automatic_release(self, supersede_deploy_id, request_deploy_id):
        """Decides once whether a supersede record signed by iter ends the hold on the request, stores the
        decision on chain as a release record, and returns True if it was honoured. For a request that is
        not held there is nothing to end; iter still waits for a decision on its record, so one is stored,
        and it is not counted. The decision is saved
        before the release record is sent, and the hold is cleared by the caller only after that record is
        finalized. If the record is not finalized, the error makes run() read the supersede record again,
        and the saved decision is used."""
        decisions = self.allowance["decisions"]
        if supersede_deploy_id not in decisions:
            now = time.time()
            in_24_hours = [d for d in decisions.values() if d["rule"] == "within-bounds" and d["time"] > now - 24 * 3600]
            if request_deploy_id not in self.unresolved:
                decision, rule = "honoured", "not-held"
            elif self.allowance["step_ended"] <= self.allowance["released"]:
                decision, rule = "refused", "one-per-step"
            elif len(in_24_hours) >= AUTOMATIC_RELEASES_PER_DAY:
                decision, rule = "refused", "five-per-day"
            else:
                decision, rule = "honoured", "within-bounds"
                self.allowance["sequence"] += 1
                self.allowance["released"] = self.allowance["sequence"]
            decisions[supersede_deploy_id] = {"request": request_deploy_id, "decision": decision, "rule": rule, "time": now}
            write_durably(self.allowance_file, json.dumps(self.allowance).encode())
        decided = decisions[supersede_deploy_id]
        if decided["request"] != request_deploy_id:
            # The decision and its release record are kept by the supersede's deploy ID and belong to the
            # request named when it was made. A deploy that stored a second supersede record naming another
            # request gets no decision for it: the hold on that request, if there is one, stays.
            if (supersede_deploy_id, request_deploy_id) not in self.ambiguous_reported:
                self.ambiguous_reported.add((supersede_deploy_id, request_deploy_id))
                print(f"deploy {supersede_deploy_id} holds a second supersede record, naming request "
                      f"{request_deploy_id}. One decision is made for each supersede deploy; this record is "
                      "not honoured.", file=sys.stderr, flush=True)
            return False
        if decided.get("published"):  # the supersede record is being read again, for example after a restart
            return decided["decision"] == "honoured"
        saved = self.state / "releases" / supersede_deploy_id
        if saved.exists():
            deploy = records.deploy_from_bytes(saved.read_bytes())
        else:
            deploy = records.sign_record(self.client, self.key, records.release_record(
                decided["request"], supersede_deploy_id, decided["decision"], decided["rule"]))
            write_durably(saved, deploy.SerializeToString())
        try:
            self.client.send_deploy(deploy)
            records.wait_finalized(self.client, deploy.sig.hex(), FINALIZATION_TIMEOUT_SECONDS)
        except (DeployAdmissionRefused, RuntimeError) as error:
            saved.unlink()  # the next pass signs a new deploy carrying the same decision
            raise TimeoutError(f"release record for {decided['request'][:16]} was not finalized: {error}")
        decided["published"] = True
        write_durably(self.allowance_file, json.dumps(self.allowance).encode())
        print(f"iter's supersede of request {decided['request'][:16]}: {decided['decision']} ({decided['rule']})", flush=True)
        return decided["decision"] == "honoured"

    def answer(self, request_deploy_id, request):
        reply_file = self.state / "replies" / request_deploy_id
        if reply_file.exists():
            deploy = records.deploy_from_bytes(reply_file.read_bytes())
        else:
            response, call_sequence = self.response_for(request_deploy_id, request)
            if response["outcome"] != "answered":
                self.unresolved.add(request_deploy_id)
                write_durably(self.unresolved_file, json.dumps(sorted(self.unresolved)).encode())
            elif holds_tool_call(response) and call_sequence > self.allowance["step_ended"]:
                # Iter's step has ended. The number is that of the provider call, so the same answer
                # published again for a later request record changes nothing.
                self.allowance["step_ended"] = call_sequence
                write_durably(self.allowance_file, json.dumps(self.allowance).encode())
            deploy = records.sign_record(self.client, self.key, response)
            write_durably(reply_file, deploy.SerializeToString())
        # The node accepts a deploy it already holds, so sending the saved deploy
        # again after a restart does not create a second response record.
        try:
            self.client.send_deploy(deploy)
            records.wait_finalized(self.client, deploy.sig.hex(), FINALIZATION_TIMEOUT_SECONDS)
        except (DeployAdmissionRefused, RuntimeError) as error:
            # The node refused the deploy, or it failed or expired. Discard it so
            # that the next pass signs a new deploy carrying the same saved answer.
            print(f"response deploy for {request_deploy_id[:16]} was not finalized: {error}", file=sys.stderr)
            reply_file.unlink()
            return
        self.answered.add(request_deploy_id)
        print(f"answered request {request_deploy_id[:16]} with deploy {deploy.sig.hex()[:16]}", flush=True)

    def response_for(self, request_deploy_id, request):
        """Returns (the response record for a request, the sequence number of the provider call that
        answered it). The provider is called only if this (session, attempt) pair has never been sent
        before."""
        session, attempt = request["session"], request["attempt"]
        body = base64.b64decode(request["body"])
        digest = hashlib.sha256(body).hexdigest()
        call_file = self.state / "calls" / f"{session}.{attempt}.json"
        claim = {"state": "sent", "request_sha256": digest, "request_deploy_id": request_deploy_id,
                 "sequence": self.allowance["sequence"] + 1}
        try:
            # Exclusive creation is the claim: only one creator succeeds.
            with open(call_file, "x") as file:
                json.dump(claim, file)
                file.flush()
                os.fsync(file.fileno())
        except FileExistsError:
            call = json.loads(call_file.read_text())
        else:
            self.allowance["sequence"] = claim["sequence"]
            write_durably(self.allowance_file, json.dumps(self.allowance).encode())
            call = self.call_provider(call_file, digest, request_deploy_id, session, attempt, body)
            call["sequence"] = claim["sequence"]

        sequence = call.get("sequence", 0)  # a call file from before the bounds has none and ends no step
        if call["request_sha256"] != digest:
            return records.response_record(request_deploy_id, session, attempt, "rejected"), sequence
        if call["state"] == "answered":
            return records.response_record(request_deploy_id, session, attempt, "answered",
                                           call["status"], base64.b64decode(call["response"])), sequence
        return records.response_record(request_deploy_id, session, attempt, "unknown"), sequence

    def call_provider(self, call_file, digest, request_deploy_id, session, attempt, body):
        headers = {"Content-Type": "application/json"}
        if self.provider_key:
            headers["Authorization"] = "Bearer " + self.provider_key
        if self.send_attempt_headers:
            headers.update({"X-Session": session, "X-Attempt": str(attempt), "X-Request-Deploy-Id": request_deploy_id})
        call = json.loads(call_file.read_text())  # the claim, which holds the call's sequence number
        del call["state"]
        try:
            with urllib.request.urlopen(urllib.request.Request(self.provider_url, data=body, headers=headers),
                                        timeout=PROVIDER_TIMEOUT_SECONDS) as reply:
                call.update(state="answered", status=reply.status, response=base64.b64encode(reply.read()).decode())
        except urllib.error.HTTPError as error:
            # An HTTP error status is an answer from the provider and is recorded as one.
            call.update(state="answered", status=error.code, response=base64.b64encode(error.read()).decode())
        except OSError as error:
            # No HTTP response arrived (connection failure, timeout, connection
            # closed mid-response). The provider may still have served the request.
            print(f"provider call for attempt {session}.{attempt} had no response: {error}", file=sys.stderr)
            call.update(state="unknown")
        write_durably(call_file, json.dumps(call).encode())
        return call


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--node-grpc-address", required=True, help="host:port of the gRPC API of the bridge's own node")
    parser.add_argument("--signing-key-file", required=True, help="file holding the bridge's private key in hex")
    parser.add_argument("--iter-public-key", required=True, help="hex public key whose request records are served")
    parser.add_argument("--owner-public-key", required=True,
                        help="hex public key of the owner, whose supersede records are accepted beside iter's")
    parser.add_argument("--provider-url", required=True, help="full URL of the chat completions endpoint")
    parser.add_argument("--provider-key-file",
                        help="file holding the provider API key; the bridge waits until it exists. Omit for a provider that needs none")
    parser.add_argument("--start-height", type=int, default=0,
                        help="block height below which request records are never served (default 0: serve all)")
    parser.add_argument("--send-attempt-headers", action="store_true",
                        help="send X-Session, X-Attempt and X-Request-Deploy-Id to the provider (for the fake provider)")
    Bridge(parser.parse_args()).run()


if __name__ == "__main__":
    main()
