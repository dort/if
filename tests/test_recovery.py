"""Offline regression tests for two recovery defects Codex reproduced on 2026-12-22.

They use the in-memory observer from test_audit.py. No shard and no provider is needed.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import grpc
from f1r3fly.client import DeployAdmissionRefused, DeploySubmissionUnknown
from f1r3fly.crypto import PrivateKey

from chain_llm import bridge, fake_provider, records, supersede
from tests.test_audit import Observer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "iter"))
import utils  # noqa: E402  (iter/utils.py)


class LostSubmissionReplyTests(unittest.TestCase):
    """The node accepts Iter's request, the bridge answers it, and the node's
    reply to Iter's submission is lost."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(work.name)  # chain_pending.json is written to the working directory
        self.observer = Observer()
        self.observer.add(1, "00", "nobody", {"kind": "other"})
        self.provider_calls = 0
        self.lose_reply = True
        node = Mock(wraps=self.observer)
        node.resolve_deploy_phlo = Mock(return_value=(1, 100000))
        node.send_deploy = Mock(side_effect=self.accept)
        self.node = node
        self.client = {"records": records, "node": node, "key": PrivateKey.generate(),
                       "session": "test-session", "next_attempt": 1}
        self.enterContext(patch.object(utils, "CHAIN_BRIDGE_PUBLIC_KEY", "bridge"))

    def accept(self, deploy):
        """Stands for the node and the bridge: a request that is new to the chain
        is finalized and answered by one provider call."""
        deploy_id = deploy.sig.hex()
        if deploy_id not in self.observer.states:
            request = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
            self.observer.add(2, deploy_id, deploy.deployer.hex(), request)
            self.provider_calls += 1
            self.observer.add(3, "aa" + deploy_id, "bridge", records.response_record(
                deploy_id, request["session"], request["attempt"], "answered", 200, fake_provider.COMPLETION))
        if self.lose_reply:
            self.lose_reply = False
            raise DeploySubmissionUnknown(deploy_id, "connection reset")

    def test_same_request_is_resumed_without_a_second_provider_call(self):
        ask = dict(model="primary", backup_model="backup", messages=[{"role": "user", "content": "hello"}])
        with self.assertRaises(DeploySubmissionUnknown):
            utils.chat_completion(self.client, **ask)
        self.assertTrue(os.path.exists(utils.CHAIN_PENDING_FILE))
        response, model = utils.chat_completion(self.client, **ask)
        self.assertEqual(model, "primary")
        self.assertEqual(response.id, "fake-completion")
        first, second = self.node.send_deploy.call_args_list
        self.assertEqual(first.args[0].SerializeToString(), second.args[0].SerializeToString())
        self.assertEqual(self.provider_calls, 1)
        self.assertTrue(os.path.exists(utils.CHAIN_PENDING_FILE))  # kept until the caller has used the answer


class RefusedResendOfFinalizedRequestTests(LostSubmissionReplyTests):
    """Seen on the live shard on 2026-12-24: a request was finalized, its answer was
    late, and when the deploy's validity window had passed the node refused the
    resend of it. Iter dropped the attempt and sent a second request for the step."""

    def accept(self, deploy):
        deploy_id = deploy.sig.hex()
        if deploy_id in self.observer.states:
            raise DeployAdmissionRefused.__new__(DeployAdmissionRefused)  # deploy_expired
        request = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add(2, deploy_id, deploy.deployer.hex(), request)
        self.answer = lambda: self.observer.add(3, "aa" + deploy_id, "bridge", records.response_record(
            deploy_id, request["session"], request["attempt"], "answered", 200, fake_provider.COMPLETION))

    def test_same_request_is_resumed_without_a_second_provider_call(self):
        ask = dict(model="primary", messages=[{"role": "user", "content": "hello"}])
        with patch.object(utils, "LLM_TIMEOUT", 0), self.assertRaises(TimeoutError):
            utils.chat_completion(self.client, **ask)  # finalized, not answered in time
        self.answer()
        response, _ = utils.chat_completion(self.client, **ask)
        self.assertEqual(response.id, "fake-completion")
        self.assertEqual(sum(1 for deploy_id, _ in self.observer.data if not deploy_id.startswith("aa")), 2)  # block 1's and the request
        self.assertTrue(os.path.exists(utils.CHAIN_PENDING_FILE))  # kept until the caller has used the answer


class RefusedResendOfPendingRequestTests(RefusedResendOfFinalizedRequestTests):
    """Reproduced offline by Codex on 2026-12-24: the request is in a block that is not finalized
    yet when the node refuses the resend. The request can still be finalized and answered, so the
    attempt has to stay open. Iter dropped it and sent a second request for the step."""

    def accept(self, deploy):
        deploy_id = deploy.sig.hex()
        if deploy_id in self.observer.states:
            raise DeployAdmissionRefused.__new__(DeployAdmissionRefused)
        request = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add(2, deploy_id, deploy.deployer.hex(), request, state=records.DEPLOY_STATE_PENDING)

        def answer():
            self.observer.states[deploy_id].state = records.DEPLOY_STATE_FINALIZED
            self.observer.add(3, "aa" + deploy_id, "bridge", records.response_record(
                deploy_id, request["session"], request["attempt"], "answered", 200, fake_provider.COMPLETION))
        self.answer = answer

    def test_refused_resend_keeps_the_attempt_while_the_request_is_pending(self):
        ask = dict(model="primary", messages=[{"role": "user", "content": "hello"}])
        with patch.object(utils, "LLM_TIMEOUT", 0):
            for _ in range(2):  # the second call is the refused resend
                with self.assertRaises(TimeoutError):
                    utils.chat_completion(self.client, **ask)
                self.assertTrue(os.path.exists(utils.CHAIN_PENDING_FILE))


class StoredAttemptTests(LostSubmissionReplyTests):
    """The owner's decision of 2026-12-25: the stored attempt is not deleted while its outcome is
    unknown or while what its answer led to is unsaved. Asking again for the same step needs a
    supersede record on chain. Before, the attempt was deleted as soon as a response record was read."""
    test_same_request_is_resumed_without_a_second_provider_call = None  # the inherited case does not apply here
    outcome, status = "answered", 200

    def accept(self, deploy):
        deploy_id = deploy.sig.hex()
        if deploy_id in self.observer.states:
            return
        record = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add(2, deploy_id, deploy.deployer.hex(), record)
        if record["kind"] == "request":
            self.provider_calls += 1
            body = fake_provider.COMPLETION if self.outcome == "answered" else b""
            self.observer.add(3, "aa" + deploy_id, "bridge", records.response_record(
                deploy_id, record["session"], record["attempt"], self.outcome, self.status, body))

    def setUp(self):
        super().setUp()
        self.lose_reply = False
        self.ask = dict(model="primary", messages=[{"role": "user", "content": "hello"}])

    def test_answer_is_read_again_until_the_attempt_is_released(self):
        first, _ = utils.chat_completion(self.client, **self.ask)
        # Iter stops here, before it has saved what the answer led to, and starts again.
        second, _ = utils.chat_completion(self.client, **self.ask)
        self.assertEqual((first.id, second.id), ("fake-completion", "fake-completion"))
        self.assertEqual(self.provider_calls, 1)
        utils.release_attempt()
        utils.chat_completion(self.client, **self.ask)
        self.assertEqual(self.provider_calls, 2)

    def test_unknown_outcome_stops_every_call_until_the_attempt_is_superseded(self):
        self.outcome, self.status = "unknown", 0
        for _ in range(2):  # the second call stands for Iter after a restart
            with self.assertRaises(utils.UnresolvedAttempt):
                utils.chat_completion(self.client, **self.ask)
        self.assertEqual(self.provider_calls, 1)
        request_deploy_id = self.node.send_deploy.call_args.args[0].sig.hex()
        # The node does not answer the first time. The retry sends the deploy signed the first time, so one
        # decision leaves one record (found by Codex in review: it was signed again).
        self.node.send_deploy.side_effect = DeploySubmissionUnknown("unknown", "connection reset")
        with self.assertRaises(DeploySubmissionUnknown):
            utils.supersede_attempt(self.client, "blocked-user-task")
        first = self.node.send_deploy.call_args.args[0]
        self.node.send_deploy.side_effect = self.accept
        utils.supersede_attempt(self.client, "blocked-user-task")
        self.assertEqual(self.node.send_deploy.call_args.args[0].sig, first.sig)
        record = json.loads(first.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.assertEqual(record, {"kind": "supersede", "request": request_deploy_id, "reason": "blocked-user-task"})
        self.outcome, self.status = "answered", 200
        response, _ = utils.chat_completion(self.client, **self.ask)
        self.assertEqual(response.id, "fake-completion")
        self.assertEqual(self.provider_calls, 2)

    def test_owner_release_of_the_stored_request_is_found_on_chain(self):
        """The owner's decision of 2026-12-26: a hold that iter's own rule does not end is ended by a supersede
        record signed with the owner's key, which iter cannot reach. Iter reads it from the chain."""
        self.enterContext(patch.object(utils, "CHAIN_OWNER_PUBLIC_KEY", "owner"))
        self.outcome, self.status = "unknown", 0
        with self.assertRaises(utils.UnresolvedAttempt):
            utils.chat_completion(self.client, **self.ask)
        request_deploy_id = self.node.send_deploy.call_args.args[0].sig.hex()
        named, released = utils.owner_release_watch(self.client)
        self.assertEqual(named, request_deploy_id)
        self.assertFalse(released())
        self.observer.add(4, "04", "owner", records.supersede_record("another-request", "owner"))
        self.observer.add(5, "05", self.client["key"].get_public_key().to_hex(),
                          records.supersede_record(request_deploy_id, "owner"))  # signed with iter's key: not the owner's
        self.assertFalse(released())
        self.observer.add(6, "06", "owner", records.supersede_record(request_deploy_id, "owner"))
        self.assertTrue(released())

    def test_error_status_from_the_provider_is_a_known_outcome(self):
        self.status = 500
        with self.assertRaises(RuntimeError):
            utils.chat_completion(self.client, **self.ask)
        self.assertFalse(os.path.exists(utils.CHAIN_PENDING_FILE))  # the next call is a new attempt


class SharedStateDirectoryTests(unittest.TestCase):
    def test_second_bridge_exits_without_touching_the_first_ones_calls(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        state = Path(work.name)
        (state / "signing.key").write_text(PrivateKey.generate().to_hex())
        options = SimpleNamespace(state_dir=state, signing_key_file=state / "signing.key", iter_public_key="iter",
                                  provider_url="http://fake/chat/completions", provider_key_file=None,
                                  send_attempt_headers=False, start_height=1, node_grpc_address="unused:40421",
                                  owner_public_key="owner")
        with patch.object(records, "connect", return_value=Mock()):
            first = bridge.Bridge(options)
            call_file = state / "calls" / "test-session.1.json"
            in_progress = json.dumps({"state": "sent", "request_sha256": "00", "request_deploy_id": "01"})
            call_file.write_text(in_progress)
            with self.assertRaises(SystemExit):
                bridge.Bridge(options)
            self.assertEqual(call_file.read_text(), in_progress)
            first.lock.close()
            restarted = bridge.Bridge(options)  # with the first one gone, a restart takes over and settles the call
            self.addCleanup(restarted.lock.close)
            self.assertEqual(json.loads(call_file.read_text())["state"], "unknown")


class NodeOutageTests(unittest.TestCase):
    """The bridge's node stops answering for a moment, for example while it restarts.
    The bridge must keep running, because the provider key exists only in its memory."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        state = Path(work.name)
        key = PrivateKey.generate()
        (state / "signing.key").write_text(key.to_hex())
        self.signer = key.get_public_key().to_hex()
        self.observer = Observer()
        self.observer.add(1, "01", "iter", records.request_record("test-session", 1, b"{}"))
        self.node = Mock(wraps=self.observer)
        self.node.resolve_deploy_phlo = Mock(return_value=(1, 100000))
        self.node.send_deploy = Mock(side_effect=self.publish)
        self.enterContext(patch.object(records, "connect", return_value=self.node))
        reply = MagicMock(status=200)
        reply.__enter__.return_value.status = 200
        reply.__enter__.return_value.read.return_value = b"{}"
        self.provider = self.enterContext(patch("urllib.request.urlopen", return_value=reply))
        options = SimpleNamespace(state_dir=state, signing_key_file=state / "signing.key", iter_public_key="iter",
                                  provider_url="http://fake/chat/completions", provider_key_file=None,
                                  send_attempt_headers=False, start_height=1, node_grpc_address="unused:40421",
                                  owner_public_key="owner")
        self.options = options
        self.bridge = bridge.Bridge(options)
        self.addCleanup(lambda: self.bridge.lock.close())

    def publish(self, deploy):
        record = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add(2, deploy.sig.hex(), deploy.deployer.hex(), record)

    def run_passes(self, count):
        with patch.object(bridge.time, "sleep", side_effect=[None] * (count - 1) + [SystemExit]), \
                self.assertRaises(SystemExit), patch.object(sys, "stderr"):
            self.bridge.run()

    def responses(self):
        return [block.deploys[0].sig for block in self.observer.blocks.values() if block.deploys[0].deployer == self.signer]

    def test_failed_read_is_repeated_and_the_request_is_served_once(self):
        self.node.get_blocks_by_heights = Mock(side_effect=[grpc.RpcError(), *[self.observer.get_blocks_by_heights(1, 1)] * 2])
        self.run_passes(3)
        self.assertEqual(self.provider.call_count, 1)
        self.assertEqual(len(self.responses()), 1)

    def test_superseded_request_is_not_sent_to_the_provider(self):
        self.observer.add(1, "02", "iter", records.supersede_record("01", "blocked-user-task"))
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 0)
        self.assertEqual(len(self.responses()), 0)

    def test_no_later_request_is_sent_while_an_unknown_outcome_is_not_superseded(self):
        """The owner's decision of 2026-12-25, enforced outside iter: after an unknown outcome the provider
        is not called again for iter until a supersede record names that request."""
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)                                    # request 01: the provider gives no reply
        self.provider.side_effect = None
        self.observer.add(3, "03", "iter", records.request_record("other-session", 1, b"{}"))
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)         # request 03 was not sent
        self.assertEqual(len(self.responses()), 1)            # and has no response record
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)             # a restarted bridge still holds it
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)
        self.observer.add(4, "04", "someone else", records.supersede_record("01", "owner"))
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 1)         # a supersede signed by neither iter nor the owner changes nothing
        self.observer.add(5, "05", "owner", records.supersede_record("01", "owner"))
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 2)         # request 03 is served after the supersede
        self.assertEqual(len(self.responses()), 2)

    def test_held_request_is_served_after_a_restart_many_blocks_later(self):
        """Found by Codex in review: the saved reading height passed a held request, and a restart
        more than RESCAN_OVERLAP_BLOCKS later never read it again."""
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)                                    # request 01: the provider gives no reply
        self.provider.side_effect = None
        self.observer.add(3, "03", "iter", records.request_record("other-session", 1, b"{}"))
        self.observer.add(4, "04", "iter", records.request_record("other-session", 2, b"{}"))
        self.run_passes(1)                                    # 03 and 04 are held
        for height in range(5, 5 + 3 * bridge.RESCAN_OVERLAP_BLOCKS):
            self.observer.add(height, f"{height:02x}00", "someone else", {})
        self.run_passes(1)
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 1)         # still held after the restart
        tip = 5 + 3 * bridge.RESCAN_OVERLAP_BLOCKS
        self.observer.add(tip, "aa", "iter", records.supersede_record("04", "new-user-input"))   # 04 given up while held
        self.observer.add(tip + 1, "bb", "owner", records.supersede_record("01", "owner"))
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 2)         # 03 is served once, 04 never
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)             # with nothing left unanswered, reading resumes near the tip
        self.assertGreater(self.bridge.chain.next_height, 4)
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 2)

    def test_failed_submission_resends_the_saved_answer(self):
        def fail_once(deploy):
            if self.node.send_deploy.call_count == 1:
                raise DeploySubmissionUnknown("01", "node restarting")
            self.publish(deploy)
        self.node.send_deploy.side_effect = fail_once
        self.run_passes(2)
        first, second = self.node.send_deploy.call_args_list
        self.assertEqual(first.args[0].SerializeToString(), second.args[0].SerializeToString())
        self.assertEqual(self.provider.call_count, 1)
        self.assertEqual(len(self.responses()), 1)


class OwnerSupersedeCommandTests(unittest.TestCase):
    """shard/supersede.sh: the owner names a request and a supersede record signed with the owner's key is stored."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.saved = Path(work.name) / "supersedes"
        self.observer = Observer()
        self.observer.add(1, "01", "iter", records.request_record("test-session", 1, b"{}"))
        self.observer.add(2, "02", "someone else", records.request_record("test-session", 1, b"{}"))
        self.observer.add(3, "03", "iter", records.supersede_record("01", "blocked-user-task"))
        self.node = Mock(wraps=self.observer)
        self.node.resolve_deploy_phlo = Mock(return_value=(1, 100000))
        self.node.send_deploy = Mock(side_effect=self.publish)
        self.key = PrivateKey.generate()

    def publish(self, deploy):
        record = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add(4, deploy.sig.hex(), deploy.deployer.hex(), record)

    def test_supersede_names_the_request_and_is_signed_once(self):
        self.node.send_deploy.side_effect = DeploySubmissionUnknown("unknown", "connection reset")
        with self.assertRaises(DeploySubmissionUnknown):
            supersede.supersede(self.node, self.key, "iter", self.saved, "01")
        first = self.node.send_deploy.call_args.args[0]
        self.node.send_deploy.side_effect = self.publish
        supersede.supersede(self.node, self.key, "iter", self.saved, "01")
        second = self.node.send_deploy.call_args.args[0]
        self.assertEqual(first.sig, second.sig)
        self.assertEqual(second.deployer.hex(), self.key.get_public_key().to_hex())
        record = json.loads(second.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.assertEqual(record, {"kind": "supersede", "request": "01", "reason": "owner"})

    def test_signing_uses_no_node(self):
        """The owner's decision of 2026-12-26: the process that reads the owner's key has no network."""
        parameters = supersede.prepare(self.node, "iter", "01")
        self.saved.mkdir()
        calls_before = len(self.node.mock_calls)
        supersede.sign(self.key, json.loads(json.dumps(parameters)), self.saved)   # as read back from the file
        self.assertEqual(len(self.node.mock_calls), calls_before)
        supersede.send(self.node, self.saved, "01")
        sent = self.node.send_deploy.call_args.args[0]
        self.assertEqual(sent.deployer.hex(), self.key.get_public_key().to_hex())
        self.assertEqual(json.loads(sent.term.split("deployId!(", 1)[1].removesuffix(") }"))["request"], "01")

    def test_only_a_finalized_request_record_of_iters_can_be_named(self):
        for not_a_request_of_iters in ("02", "03", "ff", "../01"):
            with self.assertRaises(SystemExit):
                supersede.supersede(self.node, self.key, "iter", self.saved, not_a_request_of_iters)
        self.node.send_deploy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
