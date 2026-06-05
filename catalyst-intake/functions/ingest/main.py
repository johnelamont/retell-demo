"""Ingest function — Catalyst Advanced I/O (the fast HTTP gate).

Flow (design note §2, §2a):
  1. Validate x-retell-signature synchronously over raw body bytes  -> real 401 gate
  2. Filter to event == "call_analyzed"; ignore everything else (200)
  3. Submit the raw body to the Processor via the Job Pool (params are strings)
  4. Return 200 immediately (Retell has a 10s timeout)

Intentionally thin: it carries no Zoho/adapter code. Anything heavy lives in the
Processor. If the enqueue itself fails we return 500 so Retell retries — we never
silently drop a call.
"""
import json
import os

import structlog
import zcatalyst_sdk as catalyst

from webhook_retell import verify_signature

log = structlog.get_logger()

RETELL_WEBHOOK_SECRET = os.environ.get("RETELL_WEBHOOK_SECRET", "")
JOB_POOL_NAME = os.environ.get("JOB_POOL_NAME", "intake-processor")
PROCESSOR_FUNCTION = os.environ.get("PROCESSOR_FUNCTION", "processor")


def handler(request, response):
    raw_body = request.get_data()  # bytes — used for signature, not parsed first
    signature = request.headers.get("x-retell-signature", "")

    # 1. Signature gate — synchronous, before any enqueue.
    if not verify_signature(raw_body, signature, RETELL_WEBHOOK_SECRET):
        log.warning("invalid_signature")
        return response.send(401, "invalid signature")

    # 2. Parse + filter.
    try:
        payload = json.loads(raw_body)
    except (ValueError, TypeError):
        log.warning("unparseable_body")
        return response.send(400, "bad request")

    event = payload.get("event")
    if event != "call_analyzed":
        log.debug("ignored_event", event=event)
        return response.send(200, "ignored")

    call = payload.get("call") or {}
    call_id = call.get("call_id") or payload.get("call_id") or "unknown"

    # 3. Enqueue to the Job Pool. params is the only channel; keep it a string blob.
    try:
        app = catalyst.initialize(request)
        job_pool = app.job_scheduling().job_pool(JOB_POOL_NAME)
        job_pool.submit_job({
            "job_name": f"intake-{call_id}",
            "target_function": PROCESSOR_FUNCTION,
            "params": {"payload": raw_body.decode("utf-8")},
        })
    except Exception as exc:  # do not silently drop — let Retell retry
        log.error("enqueue_failed", call_id=call_id, error=str(exc))
        return response.send(500, "enqueue failed")

    log.info("enqueued", call_id=call_id, event=event, job_pool=JOB_POOL_NAME)
    return response.send(200, "OK")
