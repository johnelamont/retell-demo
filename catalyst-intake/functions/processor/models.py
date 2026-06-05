"""IntakeRecord — the normalized shape passed from source to destination adapters.

Identity/content fields are Optional so the degraded "Needs Review" path can write a
partial record without losing data (design note §6, error table). `call_id` is the one
field that is always required — it is the idempotency key and trace id.
"""
from datetime import datetime
from typing import Optional

import structlog
from pydantic import BaseModel

log = structlog.get_logger()


class IntakeRecord(BaseModel):
    # Identity
    name: Optional[str] = None
    email: Optional[str] = None
    date_of_birth: Optional[str] = None      # "October 13, 1951" — string in Phase 0
    phone: Optional[str] = None              # E.164 e.g. "+17327575748"

    # Call metadata
    call_id: str                             # idempotency key — always required
    call_timestamp: Optional[datetime] = None  # start_timestamp (Unix ms -> datetime)
    duration_seconds: Optional[int] = None     # duration_ms // 1000
    call_successful: Optional[bool] = None     # call_analysis.call_successful
    disconnection_reason: Optional[str] = None  # e.g. "user_hangup"

    # Content
    call_summary: Optional[str] = None         # call_analysis.call_summary

    # Routing
    status: str                                # "Clean" | "Transferred" | "Voicemail" | "Needs Review"
    reviewer: None = None                      # always None at intake; staff populate in Zoho

    # Source metadata
    source: str                                # "retell" | "stub"
    raw_call_id: str                           # duplicate of call_id for trace logging


def derive_status(call_successful: bool, disconnection_reason: str) -> str:
    if call_successful and disconnection_reason == "user_hangup":
        return "Clean"
    if disconnection_reason == "transfer_bridged":
        return "Transferred"
    if disconnection_reason in ("transfer_cancelled", "voicemail"):
        return "Voicemail"
    log.warning("unexpected_disconnection_reason",
                disconnection_reason=disconnection_reason, defaulting_to="Clean")
    return "Clean"
