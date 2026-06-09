"""Zoho CRM writer (active) — synchronous `requests` (design note §2a).

Writes to the Intake_Calls module. A DUPLICATE_DATA response (Call_ID unique-field
race backstop) is treated as success, not failure — see design note §4.
"""
import structlog
import requests

import settings
from mapper import map_to_zoho
from models import IntakeRecord
from zoho_auth import get_access_token

log = structlog.get_logger()


def write(record: IntakeRecord) -> dict:
    """Write to Zoho CRM Intake Calls module.
    Returns {"success": True, "record_id": "..."} or raises."""
    token = get_access_token()
    payload = {"data": [map_to_zoho(record)]}

    resp = requests.post(
        f"{settings.ZOHO_BASE_URL}/crm/v3/{settings.ZOHO_MODULE}",
        headers={"Authorization": f"Zoho-oauthtoken {token}"},
        json=payload,
        timeout=20,
    )
    if resp.status_code >= 400:
        # Surface Zoho's error body (INVALID_TOKEN / OAUTH_SCOPE_MISMATCH / field errors).
        raise RuntimeError(f"Zoho write {resp.status_code}: {resp.text}")
    result = resp.json()["data"][0]
    code = result.get("code")

    if code == "SUCCESS":
        return {"success": True, "record_id": result["details"]["id"]}

    if code == "DUPLICATE_DATA":
        # Tight-race duplicate caught by the Call_ID unique field — already recorded.
        log.info("duplicate_call_id_race", call_id=record.call_id)
        return {
            "success": True,
            "record_id": (result.get("details") or {}).get("id"),
            "duplicate": True,
        }

    raise RuntimeError(f"Zoho write failed: {result}")


# Phase 1: def notify_staff(record: IntakeRecord) -> None: ...
# Phase 1: def trigger_pipeline(record: IntakeRecord) -> None: ...
