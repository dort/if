"""Compare one Iter session on the read-only observer with the fake provider's log.

Run after the session has stopped and its last response has finalized. This is
a snapshot through the observer's current tip. No bridge or Iter state is used.
"""
import argparse
import base64
import json
import re
import sys
from pathlib import Path

from f1r3fly.client import F1r3flyClient
from f1r3fly.par import par_value
from f1r3fly.pb.DeployServiceCommon_pb2 import DEPLOY_STATE_FINALIZED

from chain_llm import records


class AuditError(Exception):
    """A discrepancy or a gap in the evidence."""


def _blocks(observer, start, tip):
    """Read every block, including siblings. Refuse to certify a partial scan."""
    if not 0 <= start <= tip:
        raise AuditError(f"invalid starting height {start} for observer tip {tip}")
    for low in range(start, tip + 1, 50):
        high = min(low + 49, tip)
        missing = set(range(low, high + 1))
        seen = set()
        for header in observer.get_blocks_by_heights(low, high):
            if not low <= header.blockNumber <= high or header.blockHash in seen:
                continue
            seen.add(header.blockHash)
            missing.discard(header.blockNumber)
            block = observer.show_block(header.blockHash)
            if block.blockInfo.blockHash != header.blockHash or block.blockInfo.blockNumber != header.blockNumber:
                raise AuditError(f"observer returned a different block at height {header.blockNumber}")
            yield block
        if missing:
            raise AuditError(f"incomplete observer history at height {min(missing)}")


def session_records(observer, session, start, tip):
    """Read the deploy-ID channels independently of the bridge's polling cursor.

    A pending deploy must not hide a finalized sibling. The same signed deploy
    may occur on several branches. Only its canonical occurrence counts.
    """
    marker = f'"session": "{session}"'
    canonical = set()
    observed = set()
    for block in _blocks(observer, start, tip):
        block_hash = block.blockInfo.blockHash
        for deploy in block.deploys:
            # This hint identifies broken writes made by records.record_term.
            # Authoritative values always come from the observer's post-state.
            hint = marker in deploy.term
            status = observer.deploy_finalization_status(deploy.sig)
            if status.state != DEPLOY_STATE_FINALIZED:
                if hint:
                    raise AuditError(f"unresolved deploy {deploy.sig} (state {status.state})")
                continue
            if hint:
                canonical.add(deploy.sig)
            if status.latestBlockHash.hex() != block_hash:
                continue
            if deploy.errored or deploy.systemDeployError:
                if hint:
                    raise AuditError(f"failed record deploy {deploy.sig}")
                continue
            data = observer.get_data_at_deploy_id(deploy.sig, block_hash=block_hash)
            values = data.par if data else []
            for par in values:
                try:
                    value = par_value(par)
                except (TypeError, ValueError):
                    raise AuditError(f"unreadable data for deploy {deploy.sig}") from None
                if isinstance(value, dict) and value.get("session") == session:
                    if len(values) != 1:
                        raise AuditError(f"multiple values on deploy {deploy.sig}")
                    if not observer.is_finalized(block_hash):
                        raise AuditError(f"unfinalized block for deploy {deploy.sig}")
                    observed.add(deploy.sig)
                    yield deploy.sig, deploy.deployer, value
                    break
            else:
                if hint:
                    raise AuditError(f"missing or malformed record for deploy {deploy.sig}")
    missing = canonical - observed
    if missing:
        raise AuditError(f"missing canonical block for deploy {min(missing)}")


def provider_calls(path, session):
    """Read the provider's JSON lines, retaining multiplicity until validated."""
    calls = {}
    with path.open(encoding="utf-8") as log:
        for line_number, line in enumerate(log, 1):
            try:
                row = json.loads(line)
            except ValueError:
                raise AuditError(f"invalid provider JSON at line {line_number}") from None
            if not isinstance(row, dict) or not isinstance(row.get("session"), str) or not row["session"]:
                raise AuditError(f"unattributed provider call at line {line_number}, check --send-attempt-headers")
            if row["session"] != session:
                continue
            # X-Attempt is logged as a string. On chain it is a Rholang integer.
            number = str(row.get("attempt"))
            if not re.fullmatch(r"[1-9][0-9]{0,18}", number):
                raise AuditError(f"invalid provider attempt at line {line_number}")
            attempt = int(number)
            if attempt in calls:
                raise AuditError(f"attempt {attempt}: duplicate provider call at line {line_number}")
            calls[attempt] = row
    return calls


def _decode(row, field, where):
    try:
        return base64.b64decode(row[field], validate=True)
    except (KeyError, TypeError, ValueError):
        raise AuditError(f"{where}: missing or invalid base64 {field}") from None


def audit_session(observer, session, iter_public_key, bridge_public_key, provider_log,
                  start_height=1, expected_attempts=None):
    """Return one summary per attempt, or raise AuditError without printing payloads."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", session):
        raise AuditError("invalid session ID")
    if not iter_public_key or not bridge_public_key or iter_public_key == bridge_public_key:
        raise AuditError("supply distinct Iter and bridge public keys")
    node = observer.status()
    if not node.isReadOnly or not node.isReady or node.shardId != records.SHARD_ID:
        raise AuditError("expected a ready, read-only observer on the root shard")
    latest = observer.show_blocks(1)
    if not latest:
        raise AuditError("observer returned no tip")
    tip = max(header.blockNumber for header in latest)
    calls = provider_calls(Path(provider_log), session)
    signers = {"request": iter_public_key, "response": bridge_public_key}
    entries = {"request": {}, "response": {}}
    for deploy_id, signer, row in session_records(observer, session, start_height, tip):
        kind, number = row.get("kind"), row.get("attempt")
        if type(number) is not int or number < 1 or kind not in ("request", "response"):
            raise AuditError(f"malformed session record in deploy {deploy_id}")
        if signer != signers[kind]:
            raise AuditError(f"attempt {number}: unexpected {kind} signer in deploy {deploy_id}")
        if number in entries[kind]:
            raise AuditError(f"attempt {number}: duplicate {kind} deploy {deploy_id}")
        entries[kind][number] = (deploy_id, row)

    requests, responses = entries["request"], entries["response"]
    attempts = sorted(requests.keys() | responses.keys() | calls.keys())
    if not attempts:
        raise AuditError("empty session: no records or provider calls")
    summaries = []
    for expected, number in enumerate(attempts, 1):
        if expected_attempts is not None and number > expected_attempts:
            raise AuditError(f"unexpected attempt {number}, expected {expected_attempts} in total")
        if number != expected:
            raise AuditError(f"missing attempt {expected}")
        if number not in requests:
            raise AuditError(f"attempt {number}: missing request on observer")
        if number not in responses:
            raise AuditError(f"attempt {number}: missing response on observer")
        request_id, request = requests[number]
        response_id, response = responses[number]
        if response.get("request") != request_id:
            raise AuditError(f"attempt {number}: response references a different request deploy")
        if response.get("outcome") != "answered":
            outcome = response.get("outcome")
            label = outcome if outcome in ("unknown", "rejected") else "invalid"
            raise AuditError(f"attempt {number}: unresolved outcome {label} for {request_id}")
        if number not in calls:
            raise AuditError(f"attempt {number}: unexpected chain pair, missing provider call")
        call = calls[number]
        if call.get("request_deploy_id") != request_id:
            raise AuditError(f"attempt {number}: provider logged a different request deploy")
        status = response.get("status")
        if type(status) is not int or not 100 <= status <= 599 or type(call.get("status")) is not int:
            raise AuditError(f"attempt {number}: missing or invalid HTTP status, use a complete provider log")
        if status != call["status"]:
            raise AuditError(f"attempt {number}: HTTP status mismatch")
        for kind, row, field in (("request", request, "body"), ("response", response, "response_body")):
            on_chain = _decode(row, "body", f"attempt {number} {kind}")
            logged = _decode(call, field, f"attempt {number} provider")
            if on_chain != logged:
                raise AuditError(f"attempt {number}: {kind} bytes differ from provider log")
        summaries.append(f"attempt {number} HTTP {status} request {request_id} response {response_id}")
    if expected_attempts is not None and len(summaries) != expected_attempts:
        raise AuditError(f"missing attempt {len(summaries) + 1}, expected {expected_attempts} in total")
    return summaries


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True)
    parser.add_argument("--provider-log", type=Path, required=True, help="JSONL from chain_llm.fake_provider")
    parser.add_argument("--iter-public-key", required=True)
    parser.add_argument("--bridge-public-key", required=True)
    parser.add_argument("--observer-grpc-address", default="127.0.0.1:40451")
    parser.add_argument("--start-height", type=int, default=1, help="inclusive, at or before the first attempt")
    parser.add_argument("--expected-attempts", type=int, help="also detect a missing tail in both sources")
    args = parser.parse_args(argv)
    try:
        host, port = args.observer_grpc_address.rsplit(":", 1)
        # A block with full prompts can exceed gRPC's default receive limit.
        with F1r3flyClient(host, int(port), grpc_options=(("grpc.max_receive_message_length", -1),)) as observer:
            summaries = audit_session(observer, args.session, args.iter_public_key, args.bridge_public_key,
                                      args.provider_log, args.start_height, args.expected_attempts)
    except (AuditError, OSError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    except Exception as error:
        # gRPC and decoding exceptions can contain full record payloads.
        print(f"FAIL could not complete observer audit ({type(error).__name__})", file=sys.stderr)
        return 1
    for summary in summaries:
        print(summary)
    print(f"PASS session {args.session}: {len(summaries)} attempts matched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
