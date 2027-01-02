"""The rule for an attempt's identity, and the bridge's use of it for a request."""
import base64
import unittest

from chain_llm import bridge
from chain_llm.identity import attempt_identity

SESSIONS = ("s1", "a-b-0", "x" * 64, "x" * 65, "", "with space", "under_score", "s1\n", 7, None, True, ["s1"], 1.0)
ATTEMPTS = (0, 1, 10 ** 12, -1, True, False, 1.0, "1", None, [1], {})


class IdentityTests(unittest.TestCase):
    def test_a_well_formed_identity_is_returned_as_it_stands(self):
        self.assertEqual(attempt_identity({"session": "s1", "attempt": 3}), ("s1", 3))

    def test_values_that_compare_equal_to_an_integer_are_not_an_attempt(self):
        for attempt in (True, False, 1.0, "1", None, -1):
            self.assertIsNone(attempt_identity({"session": "s1", "attempt": attempt}), repr(attempt))

    def test_an_absent_field_gives_no_identity(self):
        self.assertIsNone(attempt_identity({"attempt": 1}))
        self.assertIsNone(attempt_identity({"session": "s1"}))
        self.assertIsNone(attempt_identity({}))

    def test_the_bridge_refuses_a_body_that_is_not_base64_whatever_the_identity(self):
        self.assertFalse(bridge.well_formed({"session": "s1", "attempt": 1, "body": "not base64!"}))
        self.assertFalse(bridge.well_formed({"session": "s1", "attempt": 1}))

    def test_the_bridge_s_rule_for_a_request_is_the_shared_one(self):
        from chain_llm.identity import well_formed_request
        self.assertIs(bridge.well_formed, well_formed_request)
        for body in ("e30=", "", "e30=.", "e30", "e30=\n", 7, None):
            record = {"session": "s1", "attempt": 1, "body": body}
            self.assertEqual(well_formed_request(record), body in ("e30=", ""), repr(body))

    def test_the_bridge_accepts_a_request_exactly_when_it_has_an_identity(self):
        body = base64.b64encode(b"{}").decode()
        for session in SESSIONS:
            for attempt in ATTEMPTS:
                record = {"session": session, "attempt": attempt, "body": body}
                self.assertEqual(bridge.well_formed(record), attempt_identity(record) is not None,
                                 (session, attempt))


if __name__ == "__main__":
    unittest.main()
