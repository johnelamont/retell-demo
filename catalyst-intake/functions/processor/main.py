"""Processor function — Catalyst Job Function (the async worker).

Receives an event dict from the Job Pool (no request/response). Flow (design note §2):
  parse params -> normalize -> idempotency -> write -> dead-letter on failure.

Raising an exception marks the job failed and triggers the pool's retry machinery; we
raise only for transient/unexpected conditions, and dead-letter anything we've decided
not to retry so no call data is silently lost.
"""
import json
import time

import structlog
import zcatalyst_sdk as catalyst

import settings
from sources import get_normalizer
from sources._common import normalize_common
from destinations import get_writer
from idempotency import is_duplicate, mark_processed
from deadletter import dead_letter

log = structlog.get_logger()


def handler(event):
    # Catalyst context — only needed for File Store dead-letter; non-fatal if absent.
    app = None
    try:
        app = catalyst.initialize(event)
    except Exception as exc:
        log.warning("catalyst_init_failed", error=str(exc))

    # Job Pool params are strings — deserialize the payload blob.
    try:
        payload = json.loads(event["params"]["payload"])
    except (KeyError, ValueError, TypeError) as exc:
        log.error("bad_job_params", error=str(exc))
        return  # un-actionable; retrying the same bad params won't help

    # Normalize. Missing required field -> degraded partial record, routed to review.
    normalize = get_normalizer()
    try:
        record = normalize(payload)
    except ValueError as exc:
        log.error("missing_required_field", error=str(exc))
        record = normalize_common(payload, settings.SOURCE, strict=False)
        record.status = "Needs Review"

    rlog = log.bind(call_id=record.call_id, source=record.source,
                    destination=settings.DESTINATION)

    # No usable idempotency key / trace id -> can't dedupe or trace; dead-letter.
    if not record.call_id or record.call_id == "unknown":
        rlog.error("no_call_id_dead_letter")
        dead_letter(record, "missing call_id", app=app)
        return

    # Idempotency (COQL on Zoho; skipped for stub). Don't block the write on a flaky
    # read — the Call_ID unique constraint is the hard backstop.
    try:
        if is_duplicate(record.call_id):
            rlog.info("duplicate_skip")
            return
    except Exception as exc:
        rlog.warning("idempotency_check_failed", error=str(exc))

    # Write with one retry, then dead-letter.
    write = get_writer()
    try:
        result = _write_with_retry(write, record)
        mark_processed(record.call_id)  # no-op; the write is the mark
        rlog.info("intake_record_written",
                  status=record.status,
                  record_id=result.get("record_id"),
                  duplicate=result.get("duplicate", False))
    except Exception as exc:
        rlog.error("zoho_write_failed", error=str(exc))
        dead_letter(record, str(exc), app=app)


def _write_with_retry(write, record):
    try:
        return write(record)
    except Exception as first:
        log.warning("zoho_write_retry", error=str(first))
        time.sleep(2)
        return write(record)
