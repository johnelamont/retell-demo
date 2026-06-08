"""Retell webhook signature validation.

Retell sends:  X-Retell-Signature: v={timestamp_ms},d={hex_digest}
where digest = HMAC-SHA256(raw_body + timestamp, api_key), and the secret is the
**Retell API key that carries the "webhook" badge** (not a separate webhook secret).

Verify against the RAW body bytes — never re-serialize the JSON first (whitespace /
key-order changes break the digest). Optional replay guard rejects timestamps older
than `max_age_ms` (Retell recommends 5 min); pass 0 to disable.

Ref: https://docs.retellai.com/features/secure-webhook
"""
import hashlib
import hmac
import re
import time

_SIG_RE = re.compile(r"v=(\d+),d=(.*)")


def verify_signature(
    raw_body: bytes,
    signature: str,
    api_key: str,
    *,
    max_age_ms: int = 300_000,
) -> bool:
    """Return True iff `signature` is a valid Retell signature over `raw_body`."""
    if not signature or not api_key:
        return False

    match = _SIG_RE.fullmatch(signature.strip())
    if not match:
        return False
    timestamp, digest = match.group(1), match.group(2)

    # Replay guard (Retell recommends 5 minutes). max_age_ms <= 0 disables it.
    if max_age_ms and max_age_ms > 0:
        try:
            age_ms = time.time() * 1000 - int(timestamp)
        except ValueError:
            return False
        if abs(age_ms) > max_age_ms:
            return False

    # Message is the raw body bytes concatenated with the timestamp string.
    message = raw_body + timestamp.encode("utf-8")
    expected = hmac.new(api_key.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, digest)
