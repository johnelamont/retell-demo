"""Stub destination — logs the record instead of writing to Zoho. No external calls."""
import time

import structlog

from models import IntakeRecord

log = structlog.get_logger()


def write(record: IntakeRecord) -> dict:
    log.info("stub_write", record=record.model_dump(mode="json"))
    return {"success": True, "record_id": f"stub-{int(time.time())}"}
