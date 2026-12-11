"""Signed links for email: "confirm my sign-up" and "unsubscribe".

Email has no "reply YES", so each email carries a link like
    https://bison-coach.onrender.com/email/confirm?t=<token>
The token says WHO (their email) and is signed with LINK_SECRET, a server-only secret.
Anyone can read a token, but nobody can make a valid one for someone else's email
without the secret, so strangers can't confirm or unsubscribe other people.

Signing uses HMAC-SHA256 from Python's standard library: hmac(secret, message) gives
a fingerprint that changes completely if the message or the secret changes.
"""
import base64
import hashlib
import hmac
import os

ACTIONS = ("confirm", "unsubscribe")


def _secret() -> bytes:
    secret = os.getenv("LINK_SECRET")
    if not secret:
        # Fail closed: without a secret, links would be forgeable.
        raise RuntimeError("Server misconfigured: set LINK_SECRET")
    return secret.encode()


def _signature(action: str, key: str) -> str:
    # Including the action means a "confirm" token can't be reused as "unsubscribe".
    return hmac.new(_secret(), f"{action}:{key}".encode(), hashlib.sha256).hexdigest()[:32]


def make_token(action: str, key: str) -> str:
    who = base64.urlsafe_b64encode(key.encode()).decode().rstrip("=")
    return f"{who}.{_signature(action, key)}"


def read_token(action: str, token: str) -> str | None:
    """Return the email inside a valid token, or None if it's fake or damaged."""
    try:
        who, sig = token.split(".", 1)
        key = base64.urlsafe_b64decode(who + "=" * (-len(who) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    if hmac.compare_digest(sig, _signature(action, key)):
        return key
    return None


def make_link(action: str, key: str) -> str:
    # PUBLIC_BASE_URL if set; else the address Render gives every web service; else local.
    base = (os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL")
            or "http://localhost:8000").rstrip("/")
    return f"{base}/email/{action}?t={make_token(action, key)}"
