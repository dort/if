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

from f1r3fly.client import F1r3flyClient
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
_SCAN_CHUNK_BLOCKS = 50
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
    """Returns the record that the deploy stored, read at the given block, or None."""
    data = client.get_data_at_deploy_id(deploy_id, block_hash=block_hash)
    if data is None or not data.par:
        return None
    value = par_value(data.par[0])
    return value if isinstance(value, dict) else None


class FinalizedRecords:
    """Finds finalized records signed by given keys, by reading blocks in height order.

    `signers` are public keys in hex. A deploy counts only if it is signed by one
    of them, did not fail, and its finalization status is "finalized".

    `next_height` is the lowest block height that may still hold an undelivered
    record. A caller that saves it and passes it back as `from_height` after a
    restart is given every record at or above that height again, so the caller
    must recognise records it has already handled by deploy ID.
    """

    def __init__(self, client, signers, from_height):
        self.client = client
        self.signers = set(signers)
        self.next_height = from_height
        self._settled_blocks = set()

    def poll(self):
        """Returns [(deploy_id, signer, record)] for records finalized since the last call."""
        found = []
        tip = self.client.show_blocks(1)[0].blockNumber
        lowest_unsettled = None
        for start in range(self.next_height, tip + 1, _SCAN_CHUNK_BLOCKS):
            end = min(start + _SCAN_CHUNK_BLOCKS - 1, tip)
            # Every height up to the tip holds at least one block. A height the
            # node returned no block for was read incompletely and is read again.
            returned, pending = set(), set()
            for light in self.client.get_blocks_by_heights(start, end):
                returned.add(light.blockNumber)
                if light.blockHash in self._settled_blocks:
                    continue
                if self._read_block(light.blockHash, found):
                    self._settled_blocks.add(light.blockHash)
                else:
                    pending.add(light.blockNumber)
            unsettled = (set(range(start, end + 1)) - returned) | pending
            if unsettled and lowest_unsettled is None:
                lowest_unsettled = min(unsettled)
        self.next_height = tip + 1 if lowest_unsettled is None else lowest_unsettled
        return found

    def _read_block(self, block_hash, found):
        """Appends the block's finalized records to `found`. Returns False if the
        node does not yet give a final answer for a deploy in the block, in which
        case nothing is appended and the block is read again."""
        deploys = [d for d in self.client.show_block(block_hash).deploys
                   if d.deployer in self.signers and not d.errored]
        block_records = []
        for deploy in deploys:
            status = self.client.deploy_finalization_status(deploy.sig)
            if status.state in _NO_RECORD_STATES:
                continue
            if status.state != DEPLOY_STATE_FINALIZED:
                return False  # pending, or a state the node reports before it knows
            # A deploy can appear in more than one block. Its record is delivered
            # once, from the block its finalization status names.
            if status.latestBlockHash.hex() != block_hash:
                continue
            record = read_record(self.client, deploy.sig, block_hash)
            if record is None:
                # A finalized deploy of a signer always stored a record. The node
                # can report the deploy finalized before it serves the data.
                return False
            block_records.append((deploy.sig, deploy.deployer, record))
        found.extend(block_records)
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
