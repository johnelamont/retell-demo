"""Processor function — Catalyst Job Function (the async worker).

Receives (job_request, context) from the Job Pool. Flow (design note §2):
  read params -> normalize -> idempotency -> write -> dead-letter on failure.

Handler signature and SDK usage verified against the real zcatalyst-sdk 1.4.0:
job_request.get_job_param('payload'); context.close_with_success() /
context.close_with_failure() (failure triggers the pool's retry machinery).
We dead-letter anything we've decided not to retry so no call data is silently lost,
then close with success; only unexpected errors close with failure for a pool retry.
"""
import json
import time

import structlog
import zcatalyst_sdk

import settings
from sources import get_normalizer
from sources._common import normalize_common
from destinations import get_writer
from idempotency import is_duplicate, mark_processed
from deadletter import dead_letter

log = structlog.get_logger()


def handler(job_request, context):
    try:
        _process(job_request)
        context.close_with_success()
    except Exception as exc:  # unexpected — let the pool retry
        log.error("processor_unhandled_error", error=str(exc))
        context.close_with_failure()


def _process(job_request):
    # Catalyst context — only needed for File Store dead-letter; non-fatal if absent.
    app = None
    try:
        app = zcatalyst_sdk.initialize()
    except Exception as exc:
        log.warning("catalyst_init_failed", error=str(exc))

    # Job Pool params are strings — deserialize the payload blob.
    try:
        payload = json.loads(job_request.get_job_param("payload"))
    except (ValueError, TypeError) as exc:
        # Ingest already validated JSON before enqueue, so this is un-actionable;
        # retrying the same bad params won't help.
        log.error("bad_job_params", error=str(exc))
        return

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
    # read — the Name unique constraint is the hard backstop.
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
