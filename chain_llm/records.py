"""On-chain records of the traffic between iter and its model provider.

A record is a Rholang map written by one deploy to that deploy's own
`rho:system:deployId` channel. Only the deploy itself can write to that
channel, so the deploy's signature identifies who wrote the record.

Request record, signed by iter:
    {"kind": "request", "session": <iter session ID>, "attempt": <integer>,
     "body": <base64 of the HTTP request body sent to the provider>}

Response record, signed by the bridge:
    {"kind": "response", "request": <deploy ID of the request record>,
     "session": ..., "attempt": ..., "outcome": <see OUTCOMES>,
     "status": <HTTP status, 0 if there was none>,
     "body": <base64 of the HTTP response body, "" if there was none>}

Supersede record, signed by iter or by the owner:
    {"kind": "supersede", "request": <deploy ID of the request record>, "reason": <word>}
It ends the wait for the answer to that request. Signed by iter, the reason names
the rule of iter's loop that decided. Signed by the owner (chain_llm/supersede.py),
the reason is "owner".

Tool-call record, signed by the owner (chain_llm/owner_record.py):
    {"kind": "tool-call", "request": <deploy ID of the request record>, "call": <integer>,
     "start": <word>, "statement": "ran" or "did-not-run"}
The owner's statement about a tool call that was running when iter stopped: the
call at position `call` in the answer to the request, in the start that iter
marked with `start`.

Release record, signed by the bridge, one for each supersede record of iter's that
names a held request:
    {"kind": "release", "request": <deploy ID of the request record>,
     "supersede": <deploy ID of iter's supersede record>,
     "decision": "honoured" or "refused", "rule": <the bound that decided>}
The bridge honours iter's own supersede only inside the owner's bounds (see
bridge.py). The owner's supersede needs no release record.

An attempt is one call to the provider. The pair (session, attempt) names it.
A deploy ID is the hex form of the deploy's signature.
"""
import base64
import re
import time

from f1r3fly.client import F1r3flyClient, F1r3flyClientException
from f1r3fly.par import par_value
from f1r3fly.pb.CasperMessage_pb2 import DeployDataProto
from f1r3fly.pb.DeployServiceCommon_pb2 import (
    DEPLOY_STATE_EXPIRED, DEPLOY_STATE_FAILED, DEPLOY_STATE_FINALIZED, DEPLOY_STATE_PENDING, DEPLOY_STATE_REJECTED)
from f1r3fly.util import create_deploy_data

SHARD_ID = "root"
# answered: the provider returned an HTTP response, stored in status and body.
# unknown:  the provider may have received the request, and no response was saved.
# rejected: the (session, attempt) pair was already used with a different body.
OUTCOMES = ("answered", "unknown", "rejected")

# Storing a string costs 3 phlo per character on node 0.4.46 (measured from
# 1,000 to 6,000,000 characters), plus under 1,000 phlo for the rest of the term.
PHLO_PER_TERM_CHARACTER = 4
PHLO_BASE = 100_000

# Field values are written into the Rholang source between double quotes with
# no escaping, so they are restricted to characters that need none.
_SAFE_VALUE = re.compile(r"[A-Za-z0-9+/=_.:-]*\Z")
_UNLIMITED_MESSAGE_SIZE = (("grpc.max_send_message_length", -1), ("grpc.max_receive_message_length", -1))
# States in which a deploy has ended without storing a record.
_NO_RECORD_STATES = (DEPLOY_STATE_FAILED, DEPLOY_STATE_EXPIRED, DEPLOY_STATE_REJECTED)


def connect(grpc_address):
    """Connects to the gRPC API of a node or deploy queue. `grpc_address` is "host:port"."""
    host, port = grpc_address.rsplit(":", 1)
    return F1r3flyClient(host, int(port), grpc_options=_UNLIMITED_MESSAGE_SIZE)


def request_record(session, attempt, body):
    return {"kind": "request", "session": session, "attempt": attempt,
            "body": base64.b64encode(body).decode()}


def response_record(request_deploy_id, session, attempt, outcome, status=0, body=b""):
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")
    return {"kind": "response", "request": request_deploy_id, "session": session, "attempt": attempt,
            "outcome": outcome, "status": status, "body": base64.b64encode(body).decode()}


def supersede_record(request_deploy_id, reason):
    """The statement, by iter or by the owner, that the wait for the answer to a request is given up and iter
    may ask again for the same step. The bridge does not send a superseded request to the provider."""
    return {"kind": "supersede", "request": request_deploy_id, "reason": reason}


TOOL_CALL_STATEMENTS = ("ran", "did-not-run")


def tool_call_record(request_deploy_id, call, start, statement):
    """The owner's statement about a tool call that was running when iter stopped."""
    if statement not in TOOL_CALL_STATEMENTS:
        raise ValueError(f"unknown statement {statement!r}")
    return {"kind": "tool-call", "request": request_deploy_id, "call": call, "start": start, "statement": statement}


def release_record(request_deploy_id, supersede_deploy_id, decision, rule):
    """The bridge's decision on a supersede record signed by iter."""
    return {"kind": "release", "request": request_deploy_id, "supersede": supersede_deploy_id,
            "decision": decision, "rule": rule}


def record_term(record):
    """Returns the Rholang source of a deploy that stores `record`."""
    fields = []
    for name, value in record.items():
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError(f"field {name!r} must be an integer or a string")
        if isinstance(value, str) and not _SAFE_VALUE.match(value):
            raise ValueError(f"field {name!r} holds a character that would need escaping in Rholang")
        fields.append('"%s": %s' % (name, value if isinstance(value, int) else '"%s"' % value))
    return "new deployId(`rho:system:deployId`) in { deployId!({%s}) }" % ", ".join(fields)


def signing_parameters(client, record):
    """Returns what a deploy that stores `record` needs from the node before it can be signed:
    (phlo price, phlo limit, newest block number)."""
    term = record_term(record)
    price, limit = client.resolve_deploy_phlo(None, PHLO_BASE + PHLO_PER_TERM_CHARACTER * len(term))
    return price, limit, client.show_blocks(1)[0].blockNumber


def sign_record_offline(key, record, price, limit, latest_block_number):
    """Returns a signed deploy that stores `record`, without contacting a node."""
    return create_deploy_data(key, record_term(record), price, limit, latest_block_number, shard_id=SHARD_ID)


def sign_record(client, key, record):
    """Returns a signed deploy that stores `record`. Sending it is a separate step
    so that the caller can save the signed deploy first and resend the same one."""
    return sign_record_offline(key, record, *signing_parameters(client, record))


def deploy_from_bytes(data):
    deploy = DeployDataProto()
    deploy.ParseFromString(data)
    return deploy


def wait_finalized(client, deploy_id, timeout_seconds):
    """Waits until the deploy is finalized and returns the hash of the block that
    holds it. Raises RuntimeError if the deploy failed, expired or was refused."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        status = client.deploy_finalization_status(deploy_id)
        if status.state == DEPLOY_STATE_FINALIZED:
            return status.latestBlockHash.hex()
        if status.state != DEPLOY_STATE_PENDING:
            raise RuntimeError(f"deploy {deploy_id[:16]} ended in state {status.state}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"deploy {deploy_id[:16]} not finalized after {timeout_seconds}s")
        time.sleep(2)


def read_record(client, deploy_id, block_hash):
    """Returns the record that the deploy stored, read at the given block, or None. Our writer stores one.
    If a deploy stored several, the one request among them is returned if there is exactly one, so that
    what this names as the deploy's request is what the bridge answers; otherwise the first record."""
    stored, _ = _stored_records(client, deploy_id, block_hash)
    requests = [record for record in stored or [] if record.get("kind") == "request"]
    return requests[0] if requests else stored[0] if stored else None


def _stored_records(client, deploy_id, block_hash):
    """Returns (records, left_out). `records` are the records among everything the deploy stored at its
    deploy ID, in the node's order, or None if the node gives no data there. A deploy can store several
    values; a record is any of them that is a map. `left_out` are the request records that were left out
    of `records`, in the node's order; it is empty unless the deploy stored more than one request."""
    data = client.get_data_at_deploy_id(deploy_id, block_hash=block_hash)
    if data is None or not data.par:
        return None, []
    stored = [value for value in map(par_value, data.par) if isinstance(value, dict)]
    # A request is known by its deploy ID: its response and its supersede name that ID and nothing else.
    # Two request records at one ID cannot be told apart by anything that refers to them, so neither is a
    # request anyone can answer, and neither is returned. Our writer stores one record per deploy. Other
    # kinds of record name what they refer to and are all returned.
    requests = [value for value in stored if value.get("kind") == "request"]
    if len(requests) > 1:
        return [value for value in stored if value.get("kind") != "request"], requests
    return stored, []


class FinalizedRecords:
    """Finds finalized records signed by given keys, by following parent links from the last finalized block.

    `signers` are public keys in hex. A deploy counts only if it is signed by one
    of them, did not fail, and its finalization status is "finalized".

    Several blocks exist at one height: each validator proposes one, and a block
    names every block of the height before as a parent. The blocks of one height
    do not reach a node at the same moment, so a height cannot be counted as read
    when the node returns some block for it. Each poll therefore starts at the
    node's last finalized block and follows the parents until it meets blocks it
    has read, or blocks below `from_height`. A block is read when it has become an
    ancestor of a finalized block, whenever it reached the node.

    A node that is restarting can report a last finalized block below the
    heights it reported before. A poll made then returns nothing and changes
    nothing.

    `next_height` is the lowest block height that may still hold an undelivered
    record, as far as this reader can tell. A caller that saves it and passes it
    back as `from_height` after a restart is given every record at or above that
    height again, so the caller must recognise records it has already handled by
    deploy ID. `lowest_read` is the lowest height of a block read by the latest
    poll, or `next_height` as it was before that poll if it read no block: every
    record that poll returned lies at or above it.
    """

    def __init__(self, client, signers, from_height, read_through=None, on_newest_height=None, on_record=None):
        self.client = client
        self.signers = set(signers)
        self.from_height = from_height
        # read_through: a height the caller had read through before it restarted, at or above from_height.
        # Below it every block was read then, so it is where next_height starts, and no record is returned
        # until the node's last finalized block has reached it. Blocks from from_height up are read again.
        self.next_height = from_height if read_through is None else read_through
        self.lowest_read = from_height
        self._settled_blocks = set()
        self._unsettled = set()  # hashes of blocks to ask for again: not served, or without a final deploy status
        self.unserved_blocks = 0  # how many blocks the node did not serve in the latest poll
        self.newest_height = None  # height of the node's last finalized block in the latest poll
        # on_newest_height: called with that height at the start of every poll, before any block is asked
        # for. A caller that must remember the highest block it has seen records it here, so that a process
        # that ends during the walk below that block has already recorded it.
        self.on_newest_height = on_newest_height
        # on_record: called as on_record(block, deploy_id, signer, record, left_out) for every record of a
        # block once the whole block has passed its checks, in the order poll returns them, and then for
        # every request record that was left out because its deploy stored more than one (left_out True).
        # poll returns the same records with or without it. A caller that archives records uses it to
        # learn each record's block and to keep the records that poll leaves out.
        self.on_record = on_record
        self.newest_block = None  # hash of the node's last finalized block in the latest poll
        # complete: whether the latest poll read every block from from_height up to the node's last finalized
        # block, with a final status and the record of every deploy of the signers. False until a poll has.
        # After a poll that was not complete, records at or above next_height can still be missing from
        # what was returned: a caller for which a later record changes what an earlier one means (the
        # bridge: a supersede closes a request) must not act on the records of such a poll.
        self.complete = False
        # incomplete: for the latest poll, what kept it from being complete, as (height, deploy ID or block
        # hash, reason), so that a caller can say what it is waiting for.
        self.incomplete = []
        # ambiguous: (height, deploy ID) of every deploy, since this reader was made, whose request records
        # were left out because it stored more than one. A caller takes what it has reported out of the list.
        self.ambiguous = []

    def poll(self):
        """Returns [(deploy_id, signer, record)] for records finalized since the last call, lowest block first."""
        newest = self.client.last_finalized_block()
        self.newest_height = newest.blockInfo.blockNumber
        self.newest_block = newest.blockInfo.blockHash
        if self.on_newest_height:
            self.on_newest_height(self.newest_height)
        if newest.blockInfo.blockNumber + 1 < self.next_height:
            # The node's last finalized block lies below what this reader has covered, or below the height
            # its caller had read through: the node is restarting and has not caught up. Nothing is read
            # and nothing changes until it has.
            self.complete, self.unserved_blocks = False, 0
            self.incomplete = [(self.newest_height, None, f"the node's last finalized block is below {self.next_height - 1}")]
            return []
        in_range = newest.blockInfo.blockNumber >= self.from_height
        blocks, unserved, waiting = ({newest.blockInfo.blockHash: newest} if in_range else {}), set(), {}
        above_floor = newest.blockInfo.blockNumber > self.from_height
        to_visit = (list(newest.blockInfo.parentsHashList) if above_floor else []) + list(self._unsettled)
        while to_visit:
            block_hash = to_visit.pop()
            if block_hash in self._settled_blocks or block_hash in blocks or block_hash in unserved:
                continue
            try:
                block = self.client.show_block(block_hash)
            except F1r3flyClientException:
                # The node does not serve this block (not received yet, or deleted by a node that
                # deletes old blocks). It is asked for again in the next poll.
                unserved.add(block_hash)
                continue
            if block.blockInfo.blockNumber < self.from_height:
                continue
            blocks[block_hash] = block
            if block.blockInfo.blockNumber > self.from_height:
                # A parent lies below its child. The parents of a block at from_height are below the range
                # and are not asked for: a node that has deleted old blocks could not serve them.
                to_visit += block.blockInfo.parentsHashList
        found, self.incomplete = [], []
        for block_hash, block in sorted(blocks.items(), key=lambda item: item[1].blockInfo.blockNumber):
            if block_hash in self._settled_blocks:
                continue  # the last finalized block itself, read by an earlier poll
            if self._read_block(block_hash, block, found):
                self._settled_blocks.add(block_hash)
            else:
                waiting[block_hash] = block.blockInfo.blockNumber
        self.lowest_read = min([block.blockInfo.blockNumber for block in blocks.values()] + [self.next_height])
        self._unsettled = set(waiting) | unserved
        self.unserved_blocks = len(unserved)
        self.incomplete += [(None, block_hash, "block not served") for block_hash in sorted(unserved)]
        self.complete = not unserved and not waiting
        # A block that was not served hides its ancestors, and how far down they reach is not known. Then
        # next_height stays where it was: below it every block had been read before this poll.
        self.next_height = min(list(waiting.values()) + [self.next_height if unserved else newest.blockInfo.blockNumber + 1])
        return found

    def _read_block(self, block_hash, block, found):
        """Appends the block's finalized records to `found`. Returns False if the
        node does not yet give a final answer for a deploy in the block, in which
        case nothing is appended and the block is read again."""
        deploys = [d for d in block.deploys if d.deployer in self.signers and not d.errored]
        block_records, block_left_out = [], []
        for deploy in deploys:
            status = self.client.deploy_finalization_status(deploy.sig)
            if status.state in _NO_RECORD_STATES:
                continue
            if status.state != DEPLOY_STATE_FINALIZED:
                # pending, or a state the node reports before it knows
                self.incomplete.append((block.blockInfo.blockNumber, deploy.sig, "no final status yet"))
                return False
            # A deploy can appear in more than one block. Its record is delivered
            # once, from the block its finalization status names.
            if status.latestBlockHash.hex() != block_hash:
                continue
            stored, left_out = _stored_records(self.client, deploy.sig, block_hash)
            if left_out:
                self.ambiguous.append((block.blockInfo.blockNumber, deploy.sig))
                block_left_out += [(deploy.sig, deploy.deployer, record) for record in left_out]
            if stored is None:
                # The node can report a deploy finalized before it serves its data, so no data is waited
                # for. The one case that is not waited for is a deploy whose source the node gives and which
                # never names `rho:system:deployId`: it has no way to store anything at its deploy ID (a
                # contract installation or a transfer signed with the same key). A deploy whose source is
                # missing could be a record and is waited for.
                if deploy.term and "rho:system:deployId" not in deploy.term:
                    continue
                self.incomplete.append((block.blockInfo.blockNumber, deploy.sig, "no data at the deploy ID yet"))
                return False
            # Values that are not records are passed over: they are there and will not become records.
            # Every record is delivered, so that one stored beside another value, or beside another
            # record, is not hidden.
            block_records += [(deploy.sig, deploy.deployer, record) for record in stored]
        found.extend(block_records)
        if self.on_record:
            for left_out, occurrences in ((False, block_records), (True, block_left_out)):
                for deploy_id, signer, record in occurrences:
                    self.on_record(block, deploy_id, signer, record, left_out)
        return True


def _wait_for_bridge_record(client, bridge_public_key, kind, field, deploy_id, start_height, timeout_seconds):
    found = FinalizedRecords(client, [bridge_public_key], start_height)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        for _, _, record in found.poll():
            if record.get("kind") == kind and record.get(field) == deploy_id:
                return record
        time.sleep(2)
    raise TimeoutError(f"no finalized {kind} record for {field} {deploy_id[:16]} after {timeout_seconds}s")


def wait_for_response(client, bridge_public_key, request_deploy_id, start_height, timeout_seconds):
    """Waits for the bridge's finalized response record to the given request and returns it.

    `start_height` is a block height no higher than the block that holds the request."""
    return _wait_for_bridge_record(client, bridge_public_key, "response", "request", request_deploy_id,
                                   start_height, timeout_seconds)


def wait_for_release(client, bridge_public_key, supersede_deploy_id, start_height, timeout_seconds):
    """Waits for the bridge's finalized release record for the given supersede record of iter's and returns it."""
    return _wait_for_bridge_record(client, bridge_public_key, "release", "supersede", supersede_deploy_id,
                                   start_height, timeout_seconds)


def call_provider_through_chain(client, key, bridge_public_key, session, attempt, body, timeout_seconds):
    """Stores a request record, waits for the bridge's response record to be
    finalized, and returns (request deploy ID, response record).

    `client` is the caller's own node. `body` is the exact HTTP request body.
    """
    start_height = client.show_blocks(1)[0].blockNumber
    deploy = sign_record(client, key, request_record(session, attempt, body))
    request_deploy_id = client.send_deploy(deploy)
    wait_finalized(client, request_deploy_id, timeout_seconds)
    return request_deploy_id, wait_for_response(client, bridge_public_key, request_deploy_id, start_height, timeout_seconds)
