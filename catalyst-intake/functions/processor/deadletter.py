"""Dead-letter — no call data is silently lost (design note §5).

Production path: Catalyst File Store (durable, independent of Zoho availability — so it
still works in exactly the Zoho-outage case the dead-letter exists to cover).

Fallback: a structured error log carrying the full record, used when no Catalyst
context / File Store is available (e.g. local half-pipeline testing). Either way the
record is recoverable.
"""
import json
from datetime import datetime, timezone

import structlog

log = structlog.get_logger()

DEAD_LETTER_FOLDER = "intake-dead-letter"  # Catalyst File Store folder


def dead_letter(record, error: str, *, app=None) -> None:
    entry = {
        "record": record.model_dump(mode="json") if hasattr(record, "model_dump") else record,
        "error": error,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if app is not None:
        try:
            # NOTE: verify exact File Store method signatures against
            # zcatalyst-sdk-python before relying on this in production.
            call_id = entry["record"].get("call_id", "unknown") if isinstance(entry["record"], dict) else "unknown"
            name = f"intake-{call_id}-{entry['timestamp']}.json"
            file_store = app.file_store()
            folder = file_store.folder(DEAD_LETTER_FOLDER)
            folder.upload_file(name=name, body=json.dumps(entry).encode("utf-8"))
            log.info("dead_letter_filestore", file=name)
            return
        except Exception as exc:
            log.error("dead_letter_filestore_failed", error=str(exc))

    # Fallback — never silently drop.
    log.error("dead_letter_log", entry=entry)
