"""Shared extraction logic for the Retell-shaped call_analyzed payload.

Retell wraps call data under "call". Flow-extracted intake variables (from
Extract-Variables nodes / dynamic variables) land in `call.collected_dynamic_variables`;
post-call-analysis custom fields land in `call.call_analysis.custom_analysis_data`. Real
calls populate the former and often leave the latter `{}`, so we read
collected_dynamic_variables first and fall back to custom_analysis_data. A flat shape is
tolerated so synthetic stub payloads are easy to author.

`strict=True` (retell source) raises ValueError when a required field is absent.
`strict=False` (stub source, and the degraded fallback) builds whatever it can.
"""
from datetime import datetime, timezone

from models import IntakeRecord, derive_status

# Fields the live Retell path requires; absence routes to the "Needs Review" queue.
REQUIRED = ("call_id", "name", "email", "phone")


def _get_call(payload: dict) -> dict:
    call = payload.get("call")
    return call if isinstance(call, dict) else payload


def normalize_common(payload: dict, source: str, *, strict: bool) -> IntakeRecord:
    call = _get_call(payload)
    analysis = call.get("call_analysis") or {}
    collected = call.get("collected_dynamic_variables") or {}
    custom = analysis.get("custom_analysis_data") or {}

    def pick(*keys):
        """First non-empty value across both stores (collected wins), for any of `keys`."""
        for store in (collected, custom):
            for key in keys:
                if store.get(key):
                    return store.get(key)
        return None

    values = {
        "call_id": call.get("call_id") or payload.get("call_id"),
        "name": pick("name"),
        "email": pick("email"),
        "phone": call.get("from_number") or pick("phone"),
    }

    if strict:
        missing = [k for k, v in values.items() if not v]
        if missing:
            raise ValueError(f"missing required fields: {', '.join(missing)}")

    call_id = values["call_id"] or "unknown"

    start_ms = call.get("start_timestamp")
    call_timestamp = (
        datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
        if isinstance(start_ms, (int, float)) else None
    )

    duration_ms = call.get("duration_ms")
    duration_seconds = duration_ms // 1000 if isinstance(duration_ms, int) else None

    call_successful = analysis.get("call_successful")
    disconnection_reason = call.get("disconnection_reason")

    return IntakeRecord(
        name=values["name"],
        email=values["email"],
        date_of_birth=pick("birthday", "date_of_birth"),
        phone=values["phone"],
        call_id=call_id,
        call_timestamp=call_timestamp,
        duration_seconds=duration_seconds,
        call_successful=call_successful,
        disconnection_reason=disconnection_reason,
        call_summary=analysis.get("call_summary"),
        status=derive_status(bool(call_successful), disconnection_reason or ""),
        source=source,
        raw_call_id=call_id,
    )
