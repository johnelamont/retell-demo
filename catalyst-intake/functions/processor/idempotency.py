"""Idempotency — Zoho is the source of truth (design note §4).

is_duplicate: COQL lookup on the Name field (= call_id) against the Intake_Calls module.
mark_processed: no-op — the Zoho write *is* the mark; the next COQL finds it.

The Name field is enforced unique and is the hard race backstop: if a tight-race
duplicate slips past the (slightly indexing-delayed) COQL read, the write is rejected
with DUPLICATE_DATA, which the destination treats as success.

Stub destination skips the COQL check (no external calls) — dedup is validated on the
Zoho path. See design note §7.
"""
import structlog

import settings
from zoho_auth import coql_query

log = structlog.get_logger()


def is_duplicate(call_id: str) -> bool:
    if settings.DESTINATION != "zoho":
        return False
    safe = call_id.replace("'", "")  # guard the COQL string literal
    rows = coql_query(
        f"SELECT id FROM {settings.ZOHO_MODULE} WHERE Name = '{safe}' LIMIT 1"
    )
    return len(rows) > 0


def mark_processed(call_id: str) -> None:
    """No-op. The write is the mark. Interface preserved per spec."""
    return None
