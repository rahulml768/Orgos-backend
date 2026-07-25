"""
Webhook request signing for outbound calls to third-party (external) agents.

Every call Zavorik AI makes to a vendor's endpoint is signed with a per-agent shared
secret so the vendor can prove the request really came from Zavorik AI (and reject spoofed
or replayed calls) - the same pattern Stripe/monday use.

Contract for vendors:
    signed_payload = "<X-OrgOS-Timestamp>.<raw request body>"
    signature      = HMAC_SHA256(secret, signed_payload)   # hex
    header sent:    X-OrgOS-Signature: sha256=<signature>
                    X-OrgOS-Timestamp: <unix seconds>

Vendor verifies by recomputing the HMAC with their copy of the secret and
comparing (constant-time), and rejecting timestamps older than a few minutes.
"""

import hashlib
import hmac
import secrets
import time

SIGNATURE_HEADER = "X-OrgOS-Signature"
TIMESTAMP_HEADER = "X-OrgOS-Timestamp"


def new_secret() -> str:
    """A fresh signing secret to hand a vendor once, at registration."""
    return "whsec_" + secrets.token_hex(24)


def sign(secret: str, body: str, timestamp: str | None = None) -> tuple[str, str]:
    """Return (timestamp, 'sha256=<hex>') for the given raw body."""
    ts = timestamp or str(int(time.time()))
    mac = hmac.new(secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    return ts, f"sha256={mac}"


def signed_headers(secret: str | None, body: str) -> dict:
    """Signature headers to attach to an outbound request. No secret → no headers
    (older listings without a secret keep working, unsigned)."""
    if not secret:
        return {}
    ts, sig = sign(secret, body)
    return {TIMESTAMP_HEADER: ts, SIGNATURE_HEADER: sig}


def verify(secret: str, body: str, timestamp: str, signature: str,
           *, max_age_s: int = 300) -> bool:
    """Reference verifier (what a vendor runs). Constant-time + replay window."""
    if not secret or not signature:
        return False
    try:
        if abs(int(time.time()) - int(timestamp)) > max_age_s:
            return False
    except (TypeError, ValueError):
        return False
    _, expected = sign(secret, body, timestamp)
    return hmac.compare_digest(expected, signature)
