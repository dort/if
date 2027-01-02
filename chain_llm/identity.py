"""Which attempt a request or response record belongs to.

One rule for everything that groups or matches records by attempt: the bridge
before it answers a request, the transcript before it groups requests or
attributes an answer, and the comparison of an archive with the bridge's
saved calls. It needs nothing but the standard library, so a record can be
judged where the node client is not installed.
"""
import base64
import binascii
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


def well_formed_request(request):
    """True if a request record has the fields and value shapes the bridge relies on: an identity,
    and a body that is text in base64 with nothing after it."""
    if attempt_identity(request) is None or not isinstance(request.get("body"), str):
        return False
    try:
        base64.b64decode(request["body"], validate=True)
    except (binascii.Error, ValueError):
        return False
    return True
