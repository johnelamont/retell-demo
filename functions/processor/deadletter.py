"""Dead-letter — no call data is silently lost (design note §5).

Production path: Catalyst File Store (durable, independent of Zoho availability — so it
still works in exactly the Zoho-outage case the dead-letter exists to cover).

Fallback: a structured error log carrying the full record, used when no Catalyst
context / File Store folder is configured (e.g. local testing). Either way the record
is recoverable.

File Store API verified against the real zcatalyst-sdk 1.4.0:
app.filestore().folder(<numeric folder id>).upload_file(name=..., file=<file-like>).
The folder id is numeric (created in the console); set it via FILESTORE_FOLDER_ID.
"""
import io
import json
from datetime import datetime, timezone

import structlog

import settings

log = structlog.get_logger()


def dead_letter(record, error: str, *, app=None) -> None:
    entry = {
        "record": record.model_dump(mode="json") if hasattr(record, "model_dump") else record,
        "error": error,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if app is not None and settings.FILESTORE_FOLDER_ID:
        try:
            call_id = entry["record"].get("call_id", "unknown") if isinstance(entry["record"], dict) else "unknown"
            name = f"intake-{call_id}-{entry['timestamp']}.json"
            folder = app.filestore().folder(settings.FILESTORE_FOLDER_ID)
            folder.upload_file(name=name, file=io.BytesIO(json.dumps(entry).encode("utf-8")))
            log.info("dead_letter_filestore", file=name)
            return
        except Exception as exc:
            log.error("dead_letter_filestore_failed", error=str(exc))

    # Fallback — never silently drop.
    log.error("dead_letter_log", entry=entry)
