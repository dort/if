"""Which attempt a request or response record belongs to.

The transcript uses this before it groups requests or attributes an answer.
It needs nothing but the standard library, so a record can be judged where
the node client is not installed.

The bridge applies the same rule to a request in bridge.well_formed, in its
own words: bridge.py imports nothing of this package but records, and the
probes in dort/f1t3r load it on that assumption. tests/test_identity.py holds
the two to the same answers.
"""
import re

_SESSION = re.compile(r"[A-Za-z0-9-]{1,64}\Z")


def attempt_identity(record):
    """(session, attempt) if the record names both in the form the bridge accepts, else None.

    A session is 1 to 64 letters, digits or hyphens. An attempt is an integer from 0 up: not true
    or false, and not 1.0, which compare equal to 1. Two records whose identities are both None
    have not been shown to belong together."""
    session, attempt = record.get("session"), record.get("attempt")
    if not (isinstance(session, str) and _SESSION.match(session)):
        return None
    if type(attempt) is not int or attempt < 0:
        return None
    return session, attempt
