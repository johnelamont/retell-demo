"""Retell webhook signature validation.

HMAC-SHA256 of the *raw request body bytes* using the Retell webhook secret.
Validate against the raw body — never parse JSON first (re-serialization would
change the bytes and break the signature). See design note §3.
"""
import hashlib
import hmac


def verify_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """Return True iff `signature` is a valid HMAC-SHA256 of `raw_body`."""
    if not signature or not secret:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
