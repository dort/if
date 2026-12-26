"""Offline tests using the same protobuf types as the shard's observer."""
import base64
import http.client
import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from f1r3fly.client import F1r3flyClientException, RhoDataPayload
from f1r3fly.crypto import PrivateKey
from f1r3fly.pb import DeployServiceCommon_pb2 as pb
from f1r3fly.pb.RhoTypes_pb2 import Par

from chain_llm import audit, bridge, fake_provider, records

SESSION = "test-session"
REQUEST = '{"content":"a \\"quote\\" and 模型"}'.encode()
REPLY = b'{"answer": 1}\n'


def as_par(record):
    value = Par()
    entries = value.exprs.add().e_map_body.kvs
    for key, item in record.items():
        entry = entries.add()
        entry.key.exprs.add().g_string = key
        if type(item) is int:
            entry.value.exprs.add().g_int = item
        else:
            entry.value.exprs.add().g_string = item
    return value


class Observer:
    def __init__(self):
        self.node = pb.Status(isReadOnly=True, isReady=True, shardId="root")
        self.blocks = {}
        self.unserved = set()  # hashes of blocks the node does not serve at the moment
        self.states = {}
        self.data = {}

    def add(self, height, deploy_id, signer, record, state=pb.DEPLOY_STATE_FINALIZED):
        block_hash = f"{len(self.blocks) + 1:064x}"
        header = pb.LightBlockInfo(blockHash=block_hash, blockNumber=height, isFinalized=True)
        deploy = pb.DeployInfo(sig=deploy_id, deployer=signer, term=records.record_term(record))
        block = pb.BlockInfo(blockInfo=header, deploys=[deploy])
        self.blocks[block_hash] = block
        self.states[deploy_id] = pb.DeployFinalizationStatusInfo(
            state=state, latestBlockHash=bytes.fromhex(block_hash))
        self.data[deploy_id, block_hash] = RhoDataPayload(par=[as_par(record)])
        return block

    def add_on_top(self, deploy_id, signer, record):
        """A block above every block so far, as a newly proposed block is."""
        return self.add(max(b.blockInfo.blockNumber for b in self.blocks.values()) + 1, deploy_id, signer, record)

    def status(self):
        return self.node

    def show_blocks(self, depth):
        return sorted((b.blockInfo for b in self.blocks.values()),
                      key=lambda header: header.blockNumber, reverse=True)[:depth]

    def get_blocks_by_heights(self, low, high):
        return [b.blockInfo for b in reversed(self.blocks.values()) if low <= b.blockInfo.blockNumber <= high]

    # The reader follows parent links from the last finalized block. Here every block names all blocks of
    # the nearest lower height as its parents, as on the shard, and the last finalized block is an empty
    # block above all others.
    LAST_FINALIZED = "ff" * 32

    def _parents(self, height):
        below = [b.blockInfo.blockNumber for b in self.blocks.values() if b.blockInfo.blockNumber < height]
        return [h for h, b in self.blocks.items() if below and b.blockInfo.blockNumber == max(below)]

    def last_finalized_block(self):
        height = max(b.blockInfo.blockNumber for b in self.blocks.values())
        return pb.BlockInfo(blockInfo=pb.LightBlockInfo(
            blockHash=self.LAST_FINALIZED, blockNumber=height, isFinalized=True, parentsHashList=self._parents(height + 1)))

    def show_block(self, block_hash):
        if block_hash in self.unserved:
            raise F1r3flyClientException(f"Block {block_hash} is not available")
        block = pb.BlockInfo()
        block.CopyFrom(self.blocks[block_hash])
        block.blockInfo.parentsHashList[:] = self._parents(block.blockInfo.blockNumber)
        return block

    def is_finalized(self, block_hash):
        return self.blocks[block_hash].blockInfo.isFinalized

    def deploy_finalization_status(self, deploy_id):
        # the node reports "pending", with no block, for a deploy it has never seen
        return self.states.get(deploy_id, pb.DeployFinalizationStatusInfo(state=pb.DEPLOY_STATE_PENDING))

    def get_data_at_deploy_id(self, deploy_id, block_hash):
        return self.data[deploy_id, block_hash]


class AuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.log = Path(temp.name) / "provider.jsonl"
        self.request = records.request_record(SESSION, 1, REQUEST)
        self.response = records.response_record("01", SESSION, 1, "answered", 200, REPLY)
        self.call = {"session": SESSION, "attempt": "1", "request_deploy_id": "01",
                     "body": self.request["body"], "status": 200, "response_body": self.response["body"]}
        self.write_log(self.call)
        self.observer = Observer()
        self.first = self.observer.add(1, "01", "iter", self.request)
        self.last = self.observer.add(2, "02", "bridge", self.response)

    def write_log(self, *rows):
        self.log.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def audit(self, **options):
        return audit.audit_session(self.observer, SESSION, "iter", "bridge", self.log, **options)

    def test_multiple_attempts_shared_heights_forks_and_unrelated_sessions(self):
        self.observer.add(1, "01", "iter", self.request)  # same deploy, canonical occurrence changes
        self.observer.add(2, "03", "iter", dict(self.request, attempt=2))
        self.observer.add(3, "04", "bridge", dict(self.response, request="03", attempt=2, status=429))
        self.observer.add(3, "05", "iter", dict(self.request, session="other"))
        self.write_log(dict(self.call, session="other"), self.call,
                       dict(self.call, attempt="2", request_deploy_id="03", status=429))
        rows = self.audit(expected_attempts=2)
        self.assertEqual(len(rows), 2)
        self.assertIn("HTTP 429", rows[1])

    def test_missing_final_response(self):
        del self.observer.blocks[self.last.blockInfo.blockHash]
        with self.assertRaisesRegex(audit.AuditError, "missing response"):
            self.audit()

    def test_missing_request(self):
        self.first.ClearField("deploys")
        with self.assertRaisesRegex(audit.AuditError, "missing request"):
            self.audit()

    def test_missing_attempt_and_expected_length(self):
        with self.assertRaisesRegex(audit.AuditError, "missing attempt 2"):
            self.audit(expected_attempts=2)
        self.write_log(self.call, dict(self.call, attempt="3"))
        with self.assertRaisesRegex(audit.AuditError, "missing attempt 2"):
            self.audit()
        with self.assertRaisesRegex(audit.AuditError, "unexpected attempt 3"):
            self.audit(expected_attempts=1)

    def test_empty_session_and_truncated_log(self):
        self.write_log()
        with self.assertRaisesRegex(audit.AuditError, "missing provider call"):
            self.audit()
        with self.assertRaisesRegex(audit.AuditError, "empty session"):
            audit.audit_session(self.observer, "absent", "iter", "bridge", self.log)
        self.log.write_text(json.dumps(self.call) + '\n{"session":')
        with self.assertRaisesRegex(audit.AuditError, "line 2"):
            self.audit()

    def test_duplicates_are_not_overwritten(self):
        self.write_log(self.call, self.call)
        with self.assertRaisesRegex(audit.AuditError, "duplicate provider"):
            self.audit()
        self.write_log(self.call)
        for signer, row in (("iter", self.request), ("bridge", self.response)):
            with self.subTest(signer=signer):
                duplicate = self.observer.add(3, "03", signer, row)
                with self.assertRaisesRegex(audit.AuditError, "duplicate " + row["kind"]):
                    self.audit()
                del self.observer.blocks[duplicate.blockInfo.blockHash]

    def test_status_ids_and_raw_bytes_must_match(self):
        for change, reason in [
            ({"request_deploy_id": "ff"}, "different request deploy"),
            ({"status": 500}, "HTTP status mismatch"),
            ({"body": base64.b64encode(REQUEST + b" ").decode()}, "request bytes differ"),
            ({"response_body": base64.b64encode(REPLY.strip()).decode()}, "response bytes differ"),
            ({"body": "??"}, "invalid base64"),
            ({"attempt": "1.0"}, "invalid provider attempt"),
            ({"session": None}, "unattributed"),
        ]:
            with self.subTest(reason=reason):
                self.write_log(dict(self.call, **change))
                with self.assertRaisesRegex(audit.AuditError, reason):
                    self.audit()

    def test_malformed_inconsistent_and_unresolved_records(self):
        for change, reason in [
            ({"attempt": 0}, "malformed"), ({"kind": "bad"}, "malformed"),
            ({"request": "ff"}, "different request deploy"), ({"session": "other"}, "missing or malformed"),
            ({"body": "%%%"}, "invalid base64"), ({"outcome": "unknown"}, "unresolved outcome unknown"),
            ({"outcome": "rejected"}, "unresolved outcome rejected"),
        ]:
            with self.subTest(reason=reason):
                data = self.observer.data["02", self.last.blockInfo.blockHash]
                data.par[0].CopyFrom(as_par(dict(self.response, **change)))
                with self.assertRaisesRegex(audit.AuditError, reason):
                    self.audit()

    def test_wrong_signer_and_extra_value(self):
        for block in self.first, self.last:
            deploy = block.deploys[0]
            original = deploy.deployer
            deploy.deployer = "other"
            with self.assertRaisesRegex(audit.AuditError, "signer"):
                self.audit()
            deploy.deployer = original
        self.observer.data["01", self.first.blockInfo.blockHash].par.add()
        with self.assertRaisesRegex(audit.AuditError, "multiple values"):
            self.audit()

    def test_incomplete_or_nonfinal_observer_evidence(self):
        self.observer.node.isReadOnly = False
        with self.assertRaisesRegex(audit.AuditError, "read-only"):
            self.audit()
        self.observer.node.isReadOnly = True
        self.observer.states["02"].state = pb.DEPLOY_STATE_PENDING
        with self.assertRaisesRegex(audit.AuditError, "unresolved deploy"):
            self.audit()
        self.observer.states["02"].state = pb.DEPLOY_STATE_FINALIZED
        self.last.blockInfo.isFinalized = False
        with self.assertRaisesRegex(audit.AuditError, "unfinalized block"):
            self.audit()
        self.last.deploys[0].errored = True
        with self.assertRaisesRegex(audit.AuditError, "failed record"):
            self.audit()

    def test_missing_height(self):
        del self.observer.blocks[self.first.blockInfo.blockHash]
        with self.assertRaisesRegex(audit.AuditError, "incomplete observer history"):
            self.audit()

    def test_missing_canonical_block_and_absent_post_state(self):
        state = self.observer.states["02"]
        saved = state.latestBlockHash
        state.latestBlockHash = b"unavailable"
        with self.assertRaisesRegex(audit.AuditError, "missing canonical block"):
            self.audit()
        state.latestBlockHash = saved
        self.observer.data["02", saved.hex()] = None
        with self.assertRaisesRegex(audit.AuditError, "missing or malformed"):
            self.audit()

    def test_paged_scan_finds_late_duplicate(self):
        for height in range(3, 51):
            self.observer.add(height, str(height), "other", dict(self.request, session="other"))
        self.observer.add(51, "51", "iter", self.request)
        with self.assertRaisesRegex(audit.AuditError, "duplicate request"):
            self.audit()

    def test_command_status_and_no_body_disclosure(self):
        args = ["--session", SESSION, "--iter-public-key", "iter", "--bridge-public-key", "bridge",
                "--provider-log", str(self.log)]
        out, err = io.StringIO(), io.StringIO()
        with patch.object(audit, "F1r3flyClient") as connect, redirect_stdout(out), redirect_stderr(err):
            connect.return_value.__enter__.return_value = self.observer
            self.assertEqual(audit.main(args), 0)
            self.assertEqual(connect.call_args.args, ("127.0.0.1", 40451))
            self.write_log(self.call, self.call)
            self.assertEqual(audit.main(args), 1)
        self.assertIn("PASS session", out.getvalue())
        self.assertIn("FAIL", err.getvalue())
        self.assertNotIn(self.call["body"], out.getvalue() + err.getvalue())


class BridgeRecoveryTests(unittest.TestCase):
    """Run the real bridge journal and HTTP handler with an in-memory shard."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work = Path(temp.name)
        key = PrivateKey.generate()
        self.signer = key.get_public_key().to_hex()
        (work / "signing.key").write_text(key.to_hex())
        self.options = SimpleNamespace(state_dir=work, signing_key_file=work / "signing.key",
                                       iter_public_key="iter", owner_public_key="owner",
                                       provider_url="http://fake/chat/completions",
                                       provider_key_file=None, send_attempt_headers=True, start_height=1,
                                       node_grpc_address="unused:40421", node_grpc_port=40421)
        self.log = work / "provider.jsonl"
        self.request = records.request_record(SESSION, 1, REQUEST)
        self.observer = Observer()
        self.observer.add(1, "01", "iter", self.request)
        self.node = Mock(wraps=self.observer)
        self.node.resolve_deploy_phlo = Mock(return_value=(1, 100000))
        self.node.send_deploy = Mock(side_effect=self.publish)
        self.enterContext(patch.object(records, "connect", return_value=self.node))
        self.urlopen = self.enterContext(patch("urllib.request.urlopen", side_effect=self.serve))
        self.enterContext(patch.object(fake_provider.Handler, "served", 0))
        self.enterContext(redirect_stdout(io.StringIO()))

    def publish(self, deploy):
        # Decode the signed term without consulting the bridge's state files.
        row = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add(2, deploy.sig.hex(), deploy.deployer.hex(), row)

    def serve(self, request, timeout):
        # Run both HTTP implementations over byte buffers without opening ports.
        with self.log.open("a") as log, patch.object(fake_provider.Handler, "log_file", log):
            outgoing, incoming = io.BytesIO(), io.BytesIO()
            with closing(http.client.HTTPConnection("fake")) as connection:
                connection.sock = Mock(sendall=outgoing.write)
                connection.request("POST", request.selector, body=request.data, headers=request.headers)
                server = Mock(sendall=incoming.write)
                server.makefile.return_value = io.BytesIO(outgoing.getvalue())
                fake_provider.Handler(server, ("local", 0), None)
                connection.sock.makefile.return_value = io.BytesIO(incoming.getvalue())
                result = connection.getresponse()
                if result.status >= 400:
                    error = urllib.error.HTTPError(request.full_url, result.status, result.reason, result.headers, result)
                    self.addCleanup(error.close)
                    raise error
                return result

    def audit(self):
        return audit.audit_session(self.observer, SESSION, "iter", self.signer, self.log, expected_attempts=1)

    def test_interrupted_after_provider_receipt(self):
        # send_response follows the provider log's fsync. Interrupt before the
        # bridge can save an answer, then construct a fresh bridge on disk.
        with patch.object(fake_provider.Handler, "send_response", side_effect=SystemExit), self.assertRaises(SystemExit):
            bridge.Bridge(self.options).answer("01", self.request)
        bridge.Bridge(self.options).answer("01", self.request)
        self.assertEqual(self.urlopen.call_count, 1)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        with self.assertRaisesRegex(audit.AuditError, "unresolved outcome unknown"):
            self.audit()

    def test_interrupted_after_saving_signed_response(self):
        self.node.send_deploy.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            bridge.Bridge(self.options).answer("01", self.request)
        self.node.send_deploy.side_effect = self.publish
        bridge.Bridge(self.options).answer("01", self.request)
        first, second = self.node.send_deploy.call_args_list
        self.assertEqual(first.args[0].SerializeToString(), second.args[0].SerializeToString())
        self.assertEqual(self.urlopen.call_count, 1)
        self.assertEqual(len(self.audit()), 1)

    def test_held_finality_then_http_error(self):
        self.observer.states["01"].state = pb.DEPLOY_STATE_PENDING
        worker = bridge.Bridge(self.options)
        with patch.object(bridge.time, "sleep", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                worker.run()
            self.urlopen.assert_not_called()
            self.observer.states["01"].state = pb.DEPLOY_STATE_FINALIZED
            with patch.object(fake_provider.Handler, "status", 429), self.assertRaises(SystemExit):
                worker.run()
        self.assertEqual(self.urlopen.call_count, 1)
        self.assertIn("HTTP 429", self.audit()[0])


if __name__ == "__main__":
    unittest.main()
