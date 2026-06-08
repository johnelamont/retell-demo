"""Ingest function — Catalyst Advanced I/O (the fast HTTP gate).

Flow (design note §2, §2a):
  1. Validate x-retell-signature synchronously over raw body bytes  -> real 401 gate
  2. Filter to event == "call_analyzed"; ignore everything else (200)
  3. Submit the raw body to the Processor via the Job Pool (params are strings)
  4. Return 200 immediately (Retell has a 10s timeout)

Intentionally thin: it carries no Zoho/adapter code. Anything heavy lives in the
Processor. If the enqueue itself fails we return 500 so Retell retries — we never
silently drop a call.

Advanced I/O handler signature and SDK usage verified against the real zcatalyst-sdk
1.4.0 (Flask request -> response; zcatalyst_sdk.initialize() with no args;
app.job_scheduling().JOB.submit_job(job_meta)).
"""
import json
import os
import re

import structlog
import zcatalyst_sdk
from flask import Request, make_response

from webhook_retell import verify_signature

log = structlog.get_logger()

# The signing secret is the Retell API key that carries the "webhook" badge.
RETELL_API_KEY = os.environ.get("RETELL_API_KEY", "")
# Replay window in ms (Retell recommends 5 min). Set 0 to disable (e.g. replaying fixtures).
RETELL_VERIFY_MAX_AGE_MS = int(os.environ.get("RETELL_VERIFY_MAX_AGE_MS", "300000"))
JOB_POOL_NAME = os.environ.get("JOB_POOL_NAME", "intake-processor")
PROCESSOR_TARGET = os.environ.get("PROCESSOR_TARGET", "processor")  # function name/id

# Catalyst job param values are capped at 5000 chars; stay safely under.
JOB_PARAM_LIMIT = 4900


def _slim_payload(payload: dict) -> dict:
    """Keep only the fields the processor needs.

    Two reasons: (1) R5 minimum-data — don't push the full transcript / conversation
    content through the queue when the processor only needs identity + summary; and
    (2) the raw Retell payload is ~20KB (transcripts, word timings, latency, costs),
    far over Catalyst's 5000-char job-param limit. Keeps the Retell shape so the
    processor's source adapter is unchanged.
    """
    call = payload.get("call") or {}
    analysis = call.get("call_analysis") or {}
    return {
        "event": payload.get("event"),
        "call": {
            "call_id": call.get("call_id"),
            "from_number": call.get("from_number"),
            "start_timestamp": call.get("start_timestamp"),
            "duration_ms": call.get("duration_ms"),
            "disconnection_reason": call.get("disconnection_reason"),
            "collected_dynamic_variables": call.get("collected_dynamic_variables"),
            "call_analysis": {
                "call_successful": analysis.get("call_successful"),
                "call_summary": analysis.get("call_summary"),
                "custom_analysis_data": analysis.get("custom_analysis_data"),
            },
        },
    }


def handler(request: Request):
    raw_body = request.get_data()  # bytes — used for signature, not parsed first
    signature = request.headers.get("x-retell-signature", "")

    # 1. Signature gate — synchronous, before any enqueue.
    if not verify_signature(raw_body, signature, RETELL_API_KEY,
                            max_age_ms=RETELL_VERIFY_MAX_AGE_MS):
        log.warning("invalid_signature")
        return make_response("invalid signature", 401)

    # 2. Parse + filter.
    try:
        payload = json.loads(raw_body)
    except (ValueError, TypeError):
        log.warning("unparseable_body")
        return make_response("bad request", 400)

    event = payload.get("event")
    if event != "call_analyzed":
        log.info("ignored_event", event_type=event)
        return make_response("ignored", 200)

    call = payload.get("call") or {}
    call_id = call.get("call_id") or payload.get("call_id") or "unknown"

    # 3. Enqueue to the Job Pool. params is string-only; ship the raw body as a blob.
    #    NOTE: job_meta keys verified against the SDK TypedDict (ICatalystFunctionJob).
    #    If Catalyst rejects jobpool_name/target_name, switch to the numeric jobpool_id /
    #    target_id (available after first deploy) — see SCAFFOLD.md.
    try:
        app = zcatalyst_sdk.initialize()
        # Catalyst job_name rule: 1-20 chars, alphanumeric/underscore only. It's just a
        # label (the real call_id travels in params + logs), so sanitize and truncate.
        safe_id = re.sub(r"[^A-Za-z0-9_]", "_", call_id)

        # Trim to the minimum fields (R5 + Catalyst's 5000-char param limit).
        slim = _slim_payload(payload)
        body = json.dumps(slim)
        if len(body) > JOB_PARAM_LIMIT:
            # Pathologically long summary — truncate it to stay under the limit.
            summary = slim["call"]["call_analysis"].get("call_summary") or ""
            slim["call"]["call_analysis"]["call_summary"] = summary[:3500] + "...[truncated]"
            body = json.dumps(slim)
            log.warning("payload_summary_truncated", call_id=call_id)

        job_meta = {
            "job_name": ("intake_" + safe_id)[:20],
            "jobpool_name": JOB_POOL_NAME,
            "target_type": "Function",
            "target_name": PROCESSOR_TARGET,
            "params": {"payload": body},
        }
        app.job_scheduling().JOB.submit_job(job_meta)
    except Exception as exc:  # do not silently drop — let Retell retry
        log.error("enqueue_failed", call_id=call_id, error=str(exc))
        return make_response("enqueue failed", 500)

    log.info("enqueued", call_id=call_id, event_type=event, job_pool=JOB_POOL_NAME)
    return make_response("OK", 200)
