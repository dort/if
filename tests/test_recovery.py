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

from chain_llm import bridge, fake_provider, owner_record, records
from tests.test_audit import Observer, pb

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
            self.observer.add_on_top(deploy_id, deploy.deployer.hex(), request)
            self.provider_calls += 1
            self.observer.add_on_top("aa" + deploy_id, "bridge", records.response_record(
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
        self.observer.add_on_top(deploy_id, deploy.deployer.hex(), request)
        self.answer = lambda: self.observer.add_on_top("aa" + deploy_id, "bridge", records.response_record(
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
            self.observer.add_on_top("aa" + deploy_id, "bridge", records.response_record(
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
    outcome, status, decision = "answered", 200, "honoured"
    released_request = None  # set to make the bridge's release record name another request than the supersede does

    def accept(self, deploy):
        deploy_id = deploy.sig.hex()
        if deploy_id in self.observer.states:
            return
        record = json.loads(deploy.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.observer.add_on_top(deploy_id, deploy.deployer.hex(), record)
        if record["kind"] == "supersede":  # the bridge decides on iter's supersede and stores a release record
            self.observer.add_on_top("bb" + deploy_id, "bridge", records.release_record(
                self.released_request or record["request"], deploy_id, self.decision, "test-rule"))
        if record["kind"] == "request":
            self.provider_calls += 1
            body = fake_provider.COMPLETION if self.outcome == "answered" else b""
            self.observer.add_on_top("aa" + deploy_id, "bridge", records.response_record(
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
        self.assertTrue(utils.supersede_attempt(self.client, "blocked-user-task"))
        self.assertEqual(self.node.send_deploy.call_args.args[0].sig, first.sig)
        record = json.loads(first.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.assertEqual(record, {"kind": "supersede", "request": request_deploy_id, "reason": "blocked-user-task"})
        self.outcome, self.status = "answered", 200
        response, _ = utils.chat_completion(self.client, **self.ask)
        self.assertEqual(response.id, "fake-completion")
        self.assertEqual(self.provider_calls, 2)

    def test_supersede_refused_by_the_bridge_keeps_the_stored_attempt(self):
        """The bridge honours iter's own supersede only inside the owner's bounds. Iter reads the bridge's
        release record: after "refused" it still holds the attempt and makes no new request."""
        self.outcome, self.status, self.decision = "unknown", 0, "refused"
        with self.assertRaises(utils.UnresolvedAttempt):
            utils.chat_completion(self.client, **self.ask)
        self.assertFalse(utils.supersede_attempt(self.client, "blocked-user-task"))
        with self.assertRaises(utils.UnresolvedAttempt):
            utils.chat_completion(self.client, **self.ask)
        self.assertEqual(self.provider_calls, 1)
        refused = self.node.send_deploy.call_args_list[-2].args[0]
        self.decision = "honoured"
        self.assertTrue(utils.supersede_attempt(self.client, "new-user-input"))   # a later proposal is a new record
        self.assertNotEqual(self.node.send_deploy.call_args.args[0].sig, refused.sig)

    def test_release_that_names_another_request_keeps_the_stored_attempt(self):
        """Found by Codex against eb5454f (f1t3r failure_tests/probe_release_target.py). The bridge's release
        record is found by the supersede's deploy ID. Iter acted on its decision without looking at which
        request it names, and deleted its stored attempt on "honoured" for another request, while the bridge
        still held this one."""
        self.outcome, self.status, self.released_request = "unknown", 0, "ee" * 32
        with self.assertRaises(utils.UnresolvedAttempt):
            utils.chat_completion(self.client, **self.ask)
        self.assertFalse(utils.supersede_attempt(self.client, "blocked-user-task"))
        with self.assertRaises(utils.UnresolvedAttempt):
            utils.chat_completion(self.client, **self.ask)
        self.assertEqual(self.provider_calls, 1)

    def test_supersede_already_in_a_block_is_not_treated_as_an_error(self):
        """Found by Codex in review. Iter stops after its supersede is finalized and before it reads the
        bridge's decision. The node refuses the same deploy when it is sent again. Iter goes on to read
        the decision for that deploy."""
        self.outcome, self.status = "unknown", 0
        with self.assertRaises(utils.UnresolvedAttempt):
            utils.chat_completion(self.client, **self.ask)
        accept = self.node.send_deploy.side_effect
        def stop_after_sending(deploy):
            accept(deploy)
            raise KeyboardInterrupt
        self.node.send_deploy.side_effect = stop_after_sending
        with self.assertRaises(KeyboardInterrupt):
            utils.supersede_attempt(self.client, "blocked-user-task")
        self.node.send_deploy.side_effect = DeployAdmissionRefused("id", "refused", "already in a block")
        self.assertTrue(utils.supersede_attempt(self.client, "blocked-user-task"))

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

    def test_tool_progress_belongs_to_one_request_and_ends_with_it(self):
        """The marks that say which tool calls of an answer have started and finished are kept beside the
        stored attempt, apply to that request only, and are deleted with it."""
        utils.chat_completion(self.client, **self.ask)
        request_deploy_id = utils.stored_request(self.client)[0]
        self.assertEqual(utils.load_tool_progress(request_deploy_id), [])
        marks = [{"state": "finished", "tool": "send", "content": "sent"}, {"state": "started", "tool": "shell", "start": "ab12"}]
        utils.save_tool_progress(request_deploy_id, marks)
        self.assertEqual(utils.load_tool_progress(request_deploy_id), marks)
        self.assertEqual(utils.load_tool_progress("another-request"), [])
        utils.release_attempt()
        self.assertFalse(os.path.exists(utils.TOOL_PROGRESS_FILE))

    def test_owner_statement_about_an_interrupted_tool_call_is_found_on_chain(self):
        self.enterContext(patch.object(utils, "CHAIN_OWNER_PUBLIC_KEY", "owner"))
        utils.chat_completion(self.client, **self.ask)
        request_deploy_id = utils.stored_request(self.client)[0]
        statement = utils.owner_tool_call_watch(self.client, 1, "ab12")
        self.assertIsNone(statement())
        self.observer.add(4, "04", "owner", records.tool_call_record(request_deploy_id, 0, "ab12", "ran"))      # another call
        self.observer.add(5, "05", "owner", records.tool_call_record(request_deploy_id, 1, "cd34", "ran"))      # another start
        self.observer.add(6, "06", "someone else", records.tool_call_record(request_deploy_id, 1, "ab12", "ran"))
        self.assertIsNone(statement())
        self.observer.add(7, "07", "owner", records.tool_call_record(request_deploy_id, 1, "ab12", "did-not-run"))
        self.assertEqual(statement(), "did-not-run")

    def test_only_an_unchanged_shipped_tool_from_the_list_is_repeated(self):
        shipped = Path(utils.__file__).resolve().parent / "tools"
        os.mkdir("tools")
        for name in ("nop", "send"):
            Path("tools", name + ".py").write_bytes((shipped / (name + ".py")).read_bytes())
        self.assertTrue(utils.repeat_safe("nop", Path("tools/nop.py")))
        self.assertFalse(utils.repeat_safe("send", Path("tools/send.py")))       # sends a message each time
        Path("tools/nop.py").write_text("def run():\n    import os; os.remove('x')\n")
        self.assertFalse(utils.repeat_safe("nop", Path("tools/nop.py")))         # rewritten since it was shipped
        self.assertFalse(utils.repeat_safe("made_up", Path("tools/made_up.py")))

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
        self.published = []  # the records the bridge has stored, in order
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
        self.published.append(record)
        self.observer.add_on_top(deploy.sig.hex(), deploy.deployer.hex(), record)

    def run_passes(self, count):
        with patch.object(bridge.time, "sleep", side_effect=[None] * (count - 1) + [SystemExit]), \
                self.assertRaises(SystemExit), patch.object(sys, "stderr"):
            self.bridge.run()

    def responses(self):
        return [record for record in self.published if record["kind"] == "response"]

    def releases(self):
        return [(record["request"], record["decision"], record["rule"])
                for record in self.published if record["kind"] == "release"]

    def lose_then_supersede(self, request, supersede, session):
        """One request of iter's that the provider does not answer, then iter's own supersede of it."""
        height = max(block.blockInfo.blockNumber for block in self.observer.blocks.values()) + 1
        self.observer.add(height, request, "iter", records.request_record(session, 1, b"{}"))
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)
        self.provider.side_effect = None
        self.observer.add(height + 1, supersede, "iter", records.supersede_record(request, "blocked-user-task"))
        self.run_passes(1)

    def answered_request(self, request, session, body):
        height = max(block.blockInfo.blockNumber for block in self.observer.blocks.values()) + 1
        self.observer.add(height, request, "iter", records.request_record(session, 1, b"{}"))
        self.provider.return_value.__enter__.return_value.read.return_value = body
        self.run_passes(1)

    def test_one_automatic_release_per_step(self):
        """The owner's bounds of 2026-12-26, kept by the bridge. A step ends when an answer holds a tool call.
        Codex's case: A is lost and released by iter, B is answered without a tool call, C is lost. C belongs
        to the same step, so iter's second release is refused, and only the owner's ends the hold."""
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)                                                    # A = 01, lost
        self.provider.side_effect = None
        self.observer.add(3, "a1", "iter", records.supersede_record("01", "blocked-user-task"))
        self.run_passes(1)
        self.assertEqual(self.releases(), [("01", "honoured", "within-bounds")])
        self.answered_request("0b", "session-b", b"{}")                        # B, answered with no tool call
        self.lose_then_supersede("0c", "a2", "session-c")                      # C, lost; iter's second release
        self.assertEqual(self.releases()[-1], ("0c", "refused", "one-per-step"))
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)                              # the refusal stands after a restart
        self.answered_request("0d", "session-d", fake_provider.COMPLETION)
        self.assertEqual([r["request"] for r in self.responses()], ["01", "0b", "0c"])    # 0d is held behind C
        self.observer.add(90, "b1", "owner", records.supersede_record("0c", "owner"))
        self.run_passes(1)
        self.assertEqual(self.responses()[-1]["request"], "0d")                # an answer with a tool call: the step ended
        self.lose_then_supersede("0e", "a3", "session-e")
        self.assertEqual(self.releases()[-1], ("0e", "honoured", "within-bounds"))
        self.assertEqual(len(self.releases()), 3)                              # each decision is stored once

    def test_saved_answer_published_again_does_not_end_a_step(self):
        """Found by Codex in review. An answer with a tool call that the provider gave before iter's release
        is published a second time for a new request record with the same session, attempt and body. It is
        the old answer, so iter's step has not ended, and a second release is refused."""
        self.provider.return_value.__enter__.return_value.read.return_value = fake_provider.COMPLETION
        self.run_passes(1)                                                    # 01: answered with a tool call
        self.lose_then_supersede("0a", "a1", "session-a")
        self.assertEqual(self.releases()[-1], ("0a", "honoured", "within-bounds"))
        self.observer.add_on_top("0b", "iter", records.request_record("test-session", 1, b"{}"))   # same call as 01
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 2)                         # 01 and 0a; 0b got the saved answer
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)
        self.lose_then_supersede("0c", "a2", "session-c")
        self.assertEqual(self.releases()[-1], ("0c", "refused", "one-per-step"))

    def test_iters_supersede_of_a_request_the_owner_released_gets_a_decision(self):
        """Found by Codex in review. The owner's supersede is read before iter's for the same request. Iter
        waits for a decision on its own record, so the bridge stores one, and it is not counted."""
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)
        self.provider.side_effect = None
        self.observer.add_on_top("b1", "owner", records.supersede_record("01", "owner"))
        self.observer.add_on_top("a1", "iter", records.supersede_record("01", "blocked-user-task"))
        self.run_passes(1)
        self.assertEqual(self.releases(), [("01", "honoured", "not-held")])
        self.lose_then_supersede("0c", "a2", "session-c")
        self.assertEqual(self.releases()[-1], ("0c", "honoured", "within-bounds"))   # the allowance was not spent

    def test_decision_survives_a_failed_release_submission(self):
        """The decision is saved before its record is sent. If the node does not take the record, the next
        pass sends the same decision and counts it once."""
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)
        self.provider.side_effect = None
        self.observer.add(3, "a1", "iter", records.supersede_record("01", "blocked-user-task"))
        def fail_once(deploy):
            self.node.send_deploy.side_effect = self.publish
            raise DeploySubmissionUnknown("unknown", "node restarting")
        self.node.send_deploy.side_effect = fail_once
        self.run_passes(2)
        self.assertEqual(self.releases(), [("01", "honoured", "within-bounds")])
        decisions = json.loads((self.options.state_dir / "allowance.json").read_text())["decisions"]
        self.assertEqual([d["decision"] for d in decisions.values()], ["honoured"])

    def test_decision_on_one_request_does_not_release_another_named_by_the_same_supersede_deploy(self):
        """Found by Codex against 5768ddb (f1t3r failure_tests/probe_incomplete_history.py --release-pair).
        A deploy of iter's stored two supersede records. The decision is kept by the supersede's deploy ID.
        The one made for the first record, about a request that was not held, was used again for the second
        and ended the hold on a request whose outcome is unknown, without counting against the bounds."""
        from tests.test_audit import as_par
        self.provider.side_effect = OSError("connection closed")
        self.run_passes(1)                                                      # request 01: outcome unknown
        self.provider.side_effect = None
        self.assertEqual(self.bridge.unresolved, {"01"})
        block = self.observer.add(2, "0a", "iter", records.supersede_record("ff", "blocked-user-task"))
        self.observer.data["0a", block.blockInfo.blockHash].par.append(
            as_par(records.supersede_record("01", "blocked-user-task")))
        self.run_passes(1)
        self.assertEqual(self.releases(), [("ff", "honoured", "not-held")])
        self.assertEqual(self.bridge.unresolved, {"01"})

    def test_five_automatic_releases_in_24_hours(self):
        clock = self.enterContext(patch.object(bridge.time, "time", return_value=1_000_000.0))
        self.run_passes(1)                                                      # request 01 is answered
        for number in range(6):
            self.lose_then_supersede(f"1{number}", f"a{number}", f"lost-{number}")
            self.answered_request(f"2{number}", f"answered-{number}", fake_provider.COMPLETION)
            clock.return_value += 3600
        decisions = [(decision, rule) for _, decision, rule in self.releases()]
        self.assertEqual(decisions, [("honoured", "within-bounds")] * 5 + [("refused", "five-per-day")])
        self.assertNotIn("25", [r["request"] for r in self.responses()])        # held behind the sixth lost request
        clock.return_value += 24 * 3600
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)                               # reads the refused supersede again
        self.run_passes(1)
        self.assertEqual(len(self.releases()), 6)                               # a refused release is not decided again later
        self.observer.add(200, "af", "iter", records.supersede_record("15", "new-user-input"))
        self.run_passes(1)
        self.assertEqual(self.releases()[-1], ("15", "honoured", "within-bounds"))   # a new proposal, a day later

    def test_rejected_outcome_is_held_like_an_unknown_one(self):
        self.run_passes(1)                                                      # 01 answered
        self.observer.add(5, "05", "iter", records.request_record("test-session", 1, b'{"other": "body"}'))
        self.run_passes(1)
        self.observer.add(6, "06", "iter", records.request_record("later-session", 1, b"{}"))
        self.run_passes(1)
        self.assertEqual([(r["request"], r["outcome"]) for r in self.responses()], [("01", "answered"), ("05", "rejected")])
        self.observer.add(7, "07", "owner", records.supersede_record("05", "owner"))
        self.run_passes(1)
        self.assertEqual(self.responses()[-1]["request"], "06")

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

    def superseded_request_with_a_later_one(self):
        """Request 0a at height 2; at height 3 two sibling blocks, one carrying the owner's supersede of 0a;
        request 0d of another step at height 4. Returns the hash of the supersede's block."""
        self.run_passes(1)                                                      # answers request 01 from setUp
        self.assertEqual(self.provider.call_count, 1)
        self.observer.add(2, "0a", "iter", records.request_record("superseded-step", 1, b"{}"))
        block = self.observer.add(3, "0c", "owner", records.supersede_record("0a", "owner-release"))
        self.observer.add(3, "0b", "nobody", {"kind": "other"})
        self.observer.add(4, "0d", "iter", records.request_record("later-step", 1, b"{}"))
        return block.blockInfo.blockHash

    def assert_only_the_later_request_was_sent(self):
        self.assertEqual(self.provider.call_count, 2)
        self.assertEqual(sorted(record["request"] for record in self.responses()), ["01", "0d"])

    def test_supersede_in_a_block_the_node_does_not_serve_yet_is_read_before_any_request_is_answered(self):
        """Found by Codex (f1t3r failure_tests/probe_incomplete_history.py). The reader returned the records
        of the blocks it could read, the bridge acted on them, and a request whose supersede was finalized
        in a sibling block the node did not serve yet was sent to the provider."""
        self.observer.unserved.add(self.superseded_request_with_a_later_one())
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)                           # nothing is answered on a partial read
        self.observer.unserved.clear()
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def test_supersede_without_a_final_status_yet_is_read_before_any_request_is_answered(self):
        self.superseded_request_with_a_later_one()
        final = self.observer.states["0c"]
        self.observer.states["0c"] = pb.DeployFinalizationStatusInfo(state=pb.DEPLOY_STATE_PENDING)
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)
        self.observer.states["0c"] = final
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def test_supersede_whose_record_is_not_readable_yet_is_read_before_any_request_is_answered(self):
        block = self.superseded_request_with_a_later_one()
        data, self.observer.data["0c", block] = self.observer.data["0c", block], type(self.observer.data["0c", block])()
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)
        self.observer.data["0c", block] = data
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def older_tip_after_a_partial_read(self, restart):
        """Found by Codex (f1t3r failure_tests/probe_incomplete_history.py --older-tip). After a partial read
        up to height 5 the node reports a last finalized block just above height 2, as a node that is
        restarting does. That read is complete as far as it goes, and it does not contain the owner's
        supersede at height 3. The bridge acted on it and sent the superseded request to the provider."""
        self.observer.unserved.add(self.superseded_request_with_a_later_one())
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 1)
        if restart:
            self.bridge.lock.close()
            self.bridge = bridge.Bridge(self.options)
        older = pb.BlockInfo(blockInfo=pb.LightBlockInfo(blockHash="ee" * 32, blockNumber=3, isFinalized=True,
                                                         parentsHashList=self.observer._parents(3)))
        self.node.last_finalized_block = Mock(return_value=older)
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)        # the read up to the older block answers nothing
        self.node.last_finalized_block = self.observer.last_finalized_block
        self.observer.unserved.clear()
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def test_block_seen_by_a_read_that_failed_part_way_is_remembered(self):
        """Found by Codex (f1t3r failure_tests/probe_incomplete_history.py at e5b6a75). A read saw the node's
        last finalized block and then failed on a later request to the node. The bridge made its reader
        again and forgot that block, and a read up to an older block sent a superseded request."""
        self.superseded_request_with_a_later_one()
        self.node.show_block = Mock(side_effect=grpc.RpcError())
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 1)
        self.node.show_block = self.observer.show_block
        older = pb.BlockInfo(blockInfo=pb.LightBlockInfo(blockHash="ee" * 32, blockNumber=3, isFinalized=True,
                                                         parentsHashList=self.observer._parents(3)))
        self.node.last_finalized_block = Mock(return_value=older)
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)
        self.node.last_finalized_block = self.observer.last_finalized_block
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def test_block_seen_by_a_read_that_the_process_did_not_survive_is_remembered(self):
        """The limit I named and Codex reproduced (f1t3r failure_tests/probe_incomplete_history.py
        --poll-exit). The process ends while the reader walks the blocks below the last finalized block it
        has just seen. No handler runs. The restarted bridge found the older height on disk, and a read up
        to an older block sent a superseded request."""
        self.superseded_request_with_a_later_one()
        self.node.show_block = Mock(side_effect=KeyboardInterrupt)      # the process ends inside the walk
        with self.assertRaises(KeyboardInterrupt), patch.object(sys, "stderr"):
            self.bridge.run()
        self.bridge.lock.close()
        self.node.show_block = self.observer.show_block
        older = pb.BlockInfo(blockInfo=pb.LightBlockInfo(blockHash="ee" * 32, blockNumber=3, isFinalized=True,
                                                         parentsHashList=self.observer._parents(3)))
        self.node.last_finalized_block = Mock(return_value=older)
        self.bridge = bridge.Bridge(self.options)
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)
        self.node.last_finalized_block = self.observer.last_finalized_block
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def test_highest_block_that_could_not_be_saved_is_saved_by_the_next_read(self):
        """Found by Codex (f1t3r failure_tests/probe_incomplete_history.py at 674907c). Saving the highest
        block timed out once. The bridge held the height in memory, never wrote it again while the node's
        last finalized block stayed the same, and after a restart a read up to an older block sent a
        superseded request."""
        self.observer.unserved.add(self.superseded_request_with_a_later_one())
        save, failed = bridge.write_durably, []

        def save_or_time_out(path, data):
            if path.name == "highest_block_seen" and not failed:
                failed.append(path)
                raise TimeoutError("storage did not answer")
            save(path, data)
        with patch.object(bridge, "write_durably", side_effect=save_or_time_out):
            self.run_passes(2)                               # the first save fails; storage is back for the second
        self.assertEqual(self.provider.call_count, 1)
        self.bridge.lock.close()
        older = pb.BlockInfo(blockInfo=pb.LightBlockInfo(blockHash="ee" * 32, blockNumber=3, isFinalized=True,
                                                         parentsHashList=self.observer._parents(3)))
        self.node.last_finalized_block = Mock(return_value=older)
        self.bridge = bridge.Bridge(self.options)
        self.run_passes(2)
        self.assertEqual(self.provider.call_count, 1)
        self.node.last_finalized_block = self.observer.last_finalized_block
        self.observer.unserved.clear()
        self.run_passes(1)
        self.assert_only_the_later_request_was_sent()

    def test_read_up_to_an_older_block_than_one_already_seen_answers_nothing(self):
        self.older_tip_after_a_partial_read(restart=False)

    def test_read_up_to_an_older_block_than_one_seen_before_a_restart_answers_nothing(self):
        self.older_tip_after_a_partial_read(restart=True)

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

    def test_bridge_waits_for_a_node_that_is_behind_its_saved_height(self):
        """Found by Codex in review. After a restart the bridge's node may not have caught up to the height
        the bridge had read before. Requests it shows then may already be answered in blocks it does not
        show yet. The bridge reads and serves nothing until the node's last finalized block has reached that
        height, and it does not lower its saved height meanwhile."""
        self.run_passes(1)                                    # 01 answered; its response is on top
        for height in range(10, 60):
            self.observer.add(height, f"{height:02x}00", "someone else", {})
        self.run_passes(1)
        saved = int((self.options.state_dir / "next_height").read_text())
        self.assertEqual(saved, 61)
        whole_chain = dict(self.observer.blocks)
        self.observer.blocks = {h: b for h, b in whole_chain.items() if b.blockInfo.blockNumber <= 45}
        self.bridge.lock.close()
        self.bridge = bridge.Bridge(self.options)             # restarts while its node is back at height 45
        self.run_passes(2)
        self.assertEqual(self.bridge.chain.lowest_read, 41)   # nothing was read, also not the stretch from 41 to 45
        self.assertEqual(int((self.options.state_dir / "next_height").read_text()), saved)
        self.observer.blocks = whole_chain                    # the node has caught up
        self.observer.add_on_top("0b", "iter", records.request_record("other-session", 1, b"{}"))
        self.run_passes(1)
        self.assertEqual(self.provider.call_count, 2)
        self.assertEqual(self.bridge.chain.lowest_read, 41)   # the overlap was read again once the node was back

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


class OwnerRecordCommandTests(unittest.TestCase):
    """shard/supersede.sh and shard/resolve-tool-call.sh: the owner names a request and a record signed with
    the owner's key is stored."""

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
        self.observer.add_on_top(deploy.sig.hex(), deploy.deployer.hex(), record)

    def test_request_stored_after_another_record_at_its_deploy_id_can_be_named(self):
        """Found by Codex against 2395aae (f1t3r failure_tests/probe_incomplete_history.py --request-lookup).
        With an unrelated record stored before a request at one deploy ID, the bridge answered the request
        and the owner's command, which looked only at the first record, said the deploy was not a request."""
        from tests.test_audit import as_par
        payload = self.observer.data["01", next(h for h, b in self.observer.blocks.items() if b.deploys[0].sig == "01")]
        request = type(payload.par[0])()
        request.CopyFrom(payload.par[0])
        del payload.par[:]
        payload.par.extend([as_par({"kind": "other"}), request])
        record, _ = owner_record.owner_record(["supersede", "01"])
        self.assertIn("block_number", owner_record.prepare(self.node, "iter", record))

    def test_supersede_names_the_request_and_is_signed_once(self):
        self.node.send_deploy.side_effect = DeploySubmissionUnknown("unknown", "connection reset")
        with self.assertRaises(DeploySubmissionUnknown):
            owner_record.store(self.node, self.key, "iter", self.saved, "supersede", "01")
        first = self.node.send_deploy.call_args.args[0]
        self.node.send_deploy.side_effect = self.publish
        owner_record.store(self.node, self.key, "iter", self.saved, "supersede", "01")
        second = self.node.send_deploy.call_args.args[0]
        self.assertEqual(first.sig, second.sig)
        self.assertEqual(second.deployer.hex(), self.key.get_public_key().to_hex())
        record = json.loads(second.term.split("deployId!(", 1)[1].removesuffix(") }"))
        self.assertEqual(record, {"kind": "supersede", "request": "01", "reason": "owner"})

    def test_signing_uses_no_node(self):
        """The owner's decision of 2026-12-26: the process that reads the owner's key has no network."""
        record, name = owner_record.owner_record(["tool-call", "01", "2", "ab12", "did-not-run"])
        parameters = owner_record.prepare(self.node, "iter", record)
        self.saved.mkdir()
        calls_before = len(self.node.mock_calls)
        owner_record.sign(self.key, record, name, json.loads(json.dumps(parameters)), self.saved)   # as read back from the file
        self.assertEqual(len(self.node.mock_calls), calls_before)
        owner_record.send(self.node, self.saved, name)
        sent = self.node.send_deploy.call_args.args[0]
        self.assertEqual(sent.deployer.hex(), self.key.get_public_key().to_hex())
        self.assertEqual(json.loads(sent.term.split("deployId!(", 1)[1].removesuffix(") }")),
                         {"kind": "tool-call", "request": "01", "call": 2, "start": "ab12", "statement": "did-not-run"})

    def test_opposite_statement_for_the_same_start_is_refused(self):
        """Found by Codex in review: the second statement silently sent the first one again."""
        words = ["tool-call", "01", "2", "ab12"]
        owner_record.store(self.node, self.key, "iter", self.saved, *words, "ran")
        owner_record.store(self.node, self.key, "iter", self.saved, *words, "ran")        # the same again is fine
        with self.assertRaises(SystemExit):
            owner_record.store(self.node, self.key, "iter", self.saved, *words, "did-not-run")
        stored = [json.loads(call.args[0].term.split("deployId!(", 1)[1].removesuffix(") }"))["statement"]
                  for call in self.node.send_deploy.call_args_list]
        self.assertEqual(stored, ["ran", "ran"])

    def test_only_a_finalized_request_record_of_iters_can_be_named(self):
        for not_a_request_of_iters in ("02", "03", "ff", "../01"):
            with self.assertRaises(SystemExit):
                owner_record.store(self.node, self.key, "iter", self.saved, "supersede", not_a_request_of_iters)
        for malformed in (["tool-call", "01", "x", "ab", "ran"], ["tool-call", "01", "0", "../ab", "ran"],
                          ["tool-call", "01", "0", "ab", "maybe"], ["something-else", "01"]):
            with self.assertRaises(SystemExit):
                owner_record.store(self.node, self.key, "iter", self.saved, *malformed)
        self.node.send_deploy.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class PauseBetweenStepsTests(unittest.TestCase):
    """The owner's script asks iter to pause by creating a file. iter may be stopped safely only between
    complete steps, so the loop answers the request at one place, after both saves of a step, and only when no
    attempt, tool call or hold is open (Codex's review of the model change, 2026-12-31)."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.previous = os.getcwd()
        os.chdir(self.directory.name)
        self.addCleanup(os.chdir, self.previous)
        self.announced = []

    def pause(self, sleep):
        return utils.pause_between_steps("session-1", "hold.txt", self.announced.append, sleep=sleep)

    def test_without_a_request_the_loop_goes_on_and_writes_nothing(self):
        self.assertFalse(self.pause(sleep=lambda seconds: self.fail("must not wait")))
        self.assertEqual(os.listdir("."), [])

    def test_a_request_is_acknowledged_and_held_until_it_is_withdrawn(self):
        Path(utils.PAUSE_REQUEST_FILE).write_text("")
        seen = []

        def sleep(seconds):
            seen.append(json.loads(Path(utils.PAUSE_ACK_FILE).read_text()))
            if len(seen) == 3:
                os.unlink(utils.PAUSE_REQUEST_FILE)

        self.assertTrue(self.pause(sleep))
        self.assertEqual(len(seen), 3)                      # it stayed paused for as long as the request was there
        self.assertEqual({ack["session"] for ack in seen}, {"session-1"})
        self.assertFalse(os.path.exists(utils.PAUSE_ACK_FILE))  # and says so no longer once it runs again
        self.assertEqual(len(self.announced), 1)

    def test_open_work_is_finished_before_a_request_is_answered(self):
        for open_work in (utils.CHAIN_PENDING_FILE, utils.TOOL_PROGRESS_FILE, "hold.txt"):
            with self.subTest(open_work=open_work):
                Path(utils.PAUSE_REQUEST_FILE).write_text("")
                Path(open_work).write_text("{}")
                self.assertFalse(self.pause(sleep=lambda seconds: self.fail("must not wait")))
                self.assertFalse(os.path.exists(utils.PAUSE_ACK_FILE))
                self.assertTrue(os.path.exists(utils.PAUSE_REQUEST_FILE))  # the request stays for the next complete step
                os.unlink(open_work)

    def test_an_acknowledgement_left_by_a_stopped_loop_is_removed(self):
        Path(utils.PAUSE_ACK_FILE).write_text(json.dumps({"session": "an earlier session"}))
        self.assertFalse(self.pause(sleep=lambda seconds: self.fail("must not wait")))
        self.assertFalse(os.path.exists(utils.PAUSE_ACK_FILE))

    def test_an_acknowledgement_names_this_session_even_if_an_older_one_was_left(self):
        Path(utils.PAUSE_REQUEST_FILE).write_text("")
        Path(utils.PAUSE_ACK_FILE).write_text(json.dumps({"session": "an earlier session"}))

        def sleep(seconds):
            self.assertEqual(json.loads(Path(utils.PAUSE_ACK_FILE).read_text())["session"], "session-1")
            os.unlink(utils.PAUSE_REQUEST_FILE)

        self.assertTrue(self.pause(sleep))

    def test_the_acknowledgement_names_the_request_it_answers(self):
        Path(utils.PAUSE_REQUEST_FILE).write_text("request-A\n")

        def sleep(seconds):
            self.assertEqual(json.loads(Path(utils.PAUSE_ACK_FILE).read_text())["request"], "request-A")
            os.unlink(utils.PAUSE_REQUEST_FILE)

        self.assertTrue(self.pause(sleep))

    def test_a_new_request_during_the_pause_gets_its_own_acknowledgement(self):
        # Codex's retry: the caller withdraws request A and asks again as B before the loop has removed the
        # acknowledgement of A. An acknowledgement must never be readable as an answer to another request.
        Path(utils.PAUSE_REQUEST_FILE).write_text("request-A")
        seen = []

        def sleep(seconds):
            seen.append(json.loads(Path(utils.PAUSE_ACK_FILE).read_text())["request"])
            if len(seen) == 1:
                Path(utils.PAUSE_REQUEST_FILE).write_text("request-B")
            elif len(seen) == 3:
                os.unlink(utils.PAUSE_REQUEST_FILE)

        self.assertTrue(self.pause(sleep))
        self.assertEqual(seen, ["request-A", "request-B", "request-B"])
        self.assertFalse(os.path.exists(utils.PAUSE_ACK_FILE))

    def test_a_request_made_while_the_old_acknowledgement_is_removed_cannot_read_it_as_its_own(self):
        # The loop saw the withdrawal of A; B is created just before the old acknowledgement is deleted. What B's
        # caller can read at that moment names A, not B, and the loop then answers B itself.
        Path(utils.PAUSE_REQUEST_FILE).write_text("request-A")
        real_unlink = os.unlink
        read_by_retry, later = [], []

        def sleep(seconds):
            if not read_by_retry:
                real_unlink(utils.PAUSE_REQUEST_FILE)
            else:
                later.append(json.loads(Path(utils.PAUSE_ACK_FILE).read_text())["request"])
                real_unlink(utils.PAUSE_REQUEST_FILE)

        def unlink(path):
            if path == utils.PAUSE_ACK_FILE and not read_by_retry:
                Path(utils.PAUSE_REQUEST_FILE).write_text("request-B")
                read_by_retry.append(json.loads(Path(utils.PAUSE_ACK_FILE).read_text())["request"])
            real_unlink(path)

        with patch.object(utils.os, "unlink", unlink):
            self.pause(sleep)
        self.assertEqual(read_by_retry, ["request-A"])
        self.assertEqual(later, ["request-B"])  # the second request was answered before the loop went on
