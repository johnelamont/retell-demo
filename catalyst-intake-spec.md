# Catalyst Intake Function — Build Spec (Python / FastAPI)
> For VSCode / Claude. This is the complete spec to build the Catalyst middleware
> that sits between Retell AI and Zoho CRM. Read this entirely before writing any code.

---

## What this function does

Receives a `call_analyzed` webhook from Retell AI, validates it, extracts the
structured intake data, and writes a record to the **Intake Calls** custom module
in Zoho CRM. It is the only piece of code that writes intake data — the voice
platform (Retell) and the destination (Zoho) are both behind swappable adapters.

---

## Architecture position

```
Retell AI  ──►  Catalyst Function (this)  ──►  Zoho CRM (Intake Calls module)
               ├─ validates webhook sig
               ├─ filters to call_analyzed only
               ├─ idempotent on call_id
               ├─ maps payload → record
               └─ async processing (200 OK returned immediately)
```

---

## Project structure

```
catalyst-intake/
├── main.py                        # Entry point — FastAPI app + webhook route
├── src/
│   ├── webhook/
│   │   └── retell.py              # Retell signature validator
│   ├── sources/
│   │   ├── __init__.py            # Source router — returns active normalizer
│   │   ├── retell.py              # Retell-specific normalizer (active)
│   │   └── stub.py                # Stub source — accepts synthetic test payloads
│   ├── destinations/
│   │   ├── __init__.py            # Destination router — returns active writer
│   │   ├── zoho.py                # Zoho CRM writer (active)
│   │   └── stub.py                # Stub destination for local dev / testing
│   ├── models.py                  # IntakeRecord pydantic model
│   ├── mapper.py                  # Maps normalized IntakeRecord → Zoho API payload
│   └── idempotency.py             # call_id dedup store
├── config.py                      # Env vars + feature flags (pydantic BaseSettings)
├── test/
│   ├── fixtures/
│   │   └── call_analyzed.json     # Sanitized real payload shape with synthetic data
│   └── test_webhook.py
├── requirements.txt
└── .env.example
```

---

## Entry point behavior (`main.py`)

```python
@app.post("/webhook")
async def webhook(request: Request, background_tasks: BackgroundTasks):
    raw_body = await request.body()
    background_tasks.add_task(process_webhook, raw_body)
    return Response(status_code=200)
```

1. Receive POST from Retell
2. Return **200 OK immediately** — Retell has a 10s timeout
3. `process_webhook` runs as a FastAPI `BackgroundTask`:
   a. Validate `x-retell-signature` header
   b. Parse JSON body
   c. Filter: only process `event == "call_analyzed"` — ignore all others silently
   d. Idempotency check on `call_id` — if already seen, log and exit
   e. Route through source adapter → normalize to `IntakeRecord`
   f. Route through destination adapter → write record
   g. Mark `call_id` as processed

---

## Webhook validation (`src/webhook/retell.py`)

> ⚠️ **This section's algorithm is WRONG and caused a live `401 Invalid signature`.**
> Corrected in design note §3 and `functions/ingest/webhook_retell.py` (verified against
> the official `retell-sdk`). Retell actually sends `X-Retell-Signature: v={ts},d={digest}`,
> signs **`HMAC-SHA256(raw_body + timestamp, api_key)`**, and the secret is the **Retell API
> key with the webhook badge** — not a bare-digest HMAC of just the body. The note below is
> kept for historical context only.

Header: `x-retell-signature`
Method: HMAC-SHA256 of the raw request body using the Retell webhook secret.
**Use the raw body bytes for validation — do not parse JSON first.**

```python
import hmac
import hashlib

def verify_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(
        secret.encode(),
        raw_body,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)
```

Raise `HTTPException(status_code=401)` if validation fails.

---

## IntakeRecord model (`src/models.py`)

Pydantic model — the normalized shape passed between source and destination adapters.

```python
from pydantic import BaseModel
from datetime import datetime
from typing import Optional

class IntakeRecord(BaseModel):
    # Identity
    name:                 str
    email:                str
    date_of_birth:        str        # "October 13, 1951" — stored as string, Phase 0
    phone:                str        # E.164 e.g. "+17327575748"

    # Call metadata
    call_id:              str        # idempotency key
    call_timestamp:       datetime   # start_timestamp (Unix ms → datetime)
    duration_seconds:     int        # duration_ms // 1000
    call_successful:      bool       # call_analysis.call_successful
    disconnection_reason: str        # e.g. "user_hangup"

    # Content
    call_summary:         str        # call_analysis.call_summary

    # Routing
    status:               str        # "Clean" | "Transferred" | "Voicemail"
    reviewer:             None = None  # always None at intake; staff populates in Zoho

    # Source metadata
    source:               str        # "retell" | "stub"
    raw_call_id:          str        # duplicate of call_id for trace logging
```

### Status derivation logic

```python
def derive_status(call_successful: bool, disconnection_reason: str) -> str:
    if call_successful and disconnection_reason == "user_hangup":
        return "Clean"
    if disconnection_reason == "transfer_bridged":
        return "Transferred"
    if disconnection_reason in ("transfer_cancelled", "voicemail"):
        return "Voicemail"
    # fallback
    logger.warning(f"Unexpected disconnection_reason: {disconnection_reason}, defaulting to Clean")
    return "Clean"
```

---

## Source adapter interface (`src/sources/`)

Every source module exposes a single function:

```python
# src/sources/retell.py
def normalize(payload: dict) -> IntakeRecord:
    """Extracts fields from a Retell call_analyzed payload.
    Raises ValueError if required fields are missing."""
    ...

# src/sources/stub.py
def normalize(payload: dict) -> IntakeRecord:
    """Accepts the same synthetic JSON shape.
    Used for local testing without a live Retell call."""
    ...
```

The source router (`src/sources/__init__.py`) reads `settings.SOURCE` and
imports the matching module. Default: `"retell"`. Set to `"stub"` for testing.

```python
# src/sources/__init__.py
from config import settings

def get_normalizer():
    if settings.SOURCE == "retell":
        from .retell import normalize
    elif settings.SOURCE == "stub":
        from .stub import normalize
    # Phase 1: elif settings.SOURCE == "ehr": from .ehr import normalize
    # Phase 1: elif settings.SOURCE == "webform": from .webform import normalize
    else:
        raise ValueError(f"Unknown source: {settings.SOURCE}")
    return normalize
```

---

## Destination adapter interface (`src/destinations/`)

Every destination module exposes a single async function:

```python
# src/destinations/zoho.py
async def write(record: IntakeRecord) -> dict:
    """Writes to Zoho CRM Intake Calls module.
    Returns {"success": True, "record_id": "..."} or raises."""
    ...

# src/destinations/stub.py
async def write(record: IntakeRecord) -> dict:
    """Logs the record to console/dead-letter file.
    Returns {"success": True, "record_id": f"stub-{int(time.time())}"}"""
    ...
```

The destination router (`src/destinations/__init__.py`) reads `settings.DESTINATION`
and imports the matching module. Default: `"zoho"`. Set to `"stub"` for local dev.

```python
# src/destinations/__init__.py
from config import settings

def get_writer():
    if settings.DESTINATION == "zoho":
        from .zoho import write
    elif settings.DESTINATION == "stub":
        from .stub import write
    # Phase 1: elif settings.DESTINATION == "ehr": from .ehr import write
    else:
        raise ValueError(f"Unknown destination: {settings.DESTINATION}")
    return write
```

---

## Zoho CRM — Intake Calls module (`src/destinations/zoho.py`)

### Module API name
`Intake_Calls` (confirm after creating the module in Zoho CRM)

### Authentication
Zoho CRM v3 API — OAuth 2.0 server-to-server (self-client).
Use `httpx.AsyncClient` for all calls.

Token refresh: simple in-memory cache with expiry.
Refresh before every write if the cached token is within 60s of expiry.

```python
# Token cache (module-level)
_token_cache = {"access_token": None, "expires_at": 0}

async def get_access_token() -> str:
    if time.time() < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]
    # POST to Zoho token endpoint with client_id, client_secret, refresh_token
    # Cache result with expires_at = time.time() + expires_in
    ...
```

### Field mapping (IntakeRecord → Zoho API payload)

> Zoho fields have both a **Label** (display name, editable) and an **API name** (used
> in payloads/COQL, stable). The mapper writes **API names**. The record-identity field's
> API name is always `Name`; here its label is **"Call Id"** and it holds `call_id`.

| IntakeRecord field     | Zoho label        | Zoho field API name   | Zoho field type      |
|------------------------|-------------------|-----------------------|----------------------|
| `call_id`              | Call Id           | `Name`                | Single line (unique) |
| `name`                 | Caller Name       | `Caller_Name`         | Single line          |
| `email`                | Email             | `Email`               | Email                |
| `date_of_birth`        | Date of Birth     | `Date_of_Birth`       | Single line*         |
| `phone`                | Phone             | `Phone`               | Phone                |
| `call_timestamp`       | Call Timestamp    | `Call_Timestamp`      | Date/Time            |
| `duration_seconds`     | Duration Seconds  | `Duration_Seconds`    | Integer              |
| `call_successful`      | Call Successful   | `Call_Successful`     | Checkbox             |
| `disconnection_reason` | Disconnection Reason | `Disconnection_Reason`| Single line       |
| `call_summary`         | Call Summary      | `Call_Summary`        | Multi-line           |
| `status`               | Status            | `Status`              | Picklist             |
| `reviewer`             | Reviewer          | `Reviewer`            | Lookup (Users)       |

*Store DOB as string ("October 13, 1951") for Phase 0 — no date parsing needed yet.

### Write call

```python
async def write(record: IntakeRecord) -> dict:
    token = await get_access_token()
    payload = {"data": [map_to_zoho(record)]}
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{settings.ZOHO_BASE_URL}/crm/v3/Intake_Calls",
            headers={"Authorization": f"Zoho-oauthtoken {token}"},
            json=payload
        )
    response.raise_for_status()
    result = response.json()["data"][0]
    if result["code"] != "SUCCESS":
        raise RuntimeError(f"Zoho write failed: {result}")
    return {"success": True, "record_id": result["details"]["id"]}
```

---

## Idempotency (`src/idempotency.py`)

Simple file-based store for Phase 0.
File: `/tmp/processed_calls.json` — a JSON list of `call_id` strings.

```python
IDEMPOTENCY_FILE = "/tmp/processed_calls.json"

def is_duplicate(call_id: str) -> bool:
    seen = _load()
    return call_id in seen

def mark_processed(call_id: str) -> None:
    seen = _load()
    seen.append(call_id)
    _save(seen)

def _load() -> list:
    try:
        with open(IDEMPOTENCY_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def _save(seen: list) -> None:
    with open(IDEMPOTENCY_FILE, "w") as f:
        json.dump(seen, f)
```

For Phase 1: swap to a Zoho CRM lookup (check if `Call_ID` already exists)
or a proper key-value store. The interface (`is_duplicate` / `mark_processed`) stays the same.

---

## Config (`config.py`)

```python
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # Source / Destination routing
    SOURCE: str = "retell"       # "retell" | "stub"
    DESTINATION: str = "zoho"    # "zoho" | "stub"

    # Retell
    RETELL_WEBHOOK_SECRET: str

    # Zoho CRM
    ZOHO_CLIENT_ID: str
    ZOHO_CLIENT_SECRET: str
    ZOHO_REFRESH_TOKEN: str
    ZOHO_BASE_URL: str = "https://www.zohoapis.com"

    # Runtime
    PORT: int = 3000
    LOG_LEVEL: str = "INFO"

    class Config:
        env_file = ".env"

settings = Settings()
```

---

## Environment variables (`.env.example`)

```bash
# Source / Destination routing
SOURCE=retell              # "retell" | "stub"
DESTINATION=zoho           # "zoho" | "stub"

# Retell
RETELL_WEBHOOK_SECRET=     # From Retell dashboard → webhook settings

# Zoho CRM
ZOHO_CLIENT_ID=
ZOHO_CLIENT_SECRET=
ZOHO_REFRESH_TOKEN=
ZOHO_BASE_URL=https://www.zohoapis.com

# Runtime
PORT=3000
LOG_LEVEL=INFO             # DEBUG | INFO | WARNING | ERROR
```

---

## Logging

Use `structlog` for structured logging. Every log entry includes:
- `call_id` (when available)
- `event` type
- `source` and `destination`
- timestamp

```python
import structlog
log = structlog.get_logger()

log.info("intake_record_written",
    call_id=record.call_id,
    event="call_analyzed",
    status=record.status,
    source=record.source,
    destination=settings.DESTINATION
)
```

---

## Error handling

| Failure point          | Behavior                                                       |
|------------------------|----------------------------------------------------------------|
| Invalid signature      | 401, log warning, stop                                         |
| Wrong event type       | 200, log debug `ignored event: call_started`, stop             |
| Duplicate call_id      | 200, log info `duplicate call_id, skipping`, stop              |
| Missing required field | Log error with call_id, write record with nulls, status → "Needs Review" |
| Zoho write failure     | Log error with full payload, retry once after 2s, then dead-letter |
| Token refresh failure  | Log error, dead-letter, Phase 1: alerting hook                 |

Dead-letter file: `/tmp/failed_intake_records.jsonl` — one JSON record per line.
No call data is silently lost even if Zoho is unavailable.

```python
def dead_letter(record: IntakeRecord, error: str) -> None:
    entry = {"record": record.model_dump(), "error": error, "timestamp": datetime.utcnow().isoformat()}
    with open("/tmp/failed_intake_records.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")
```

---

## Requirements (`requirements.txt`)

```
fastapi
uvicorn[standard]
httpx
pydantic
pydantic-settings
structlog
python-dotenv
pytest
pytest-asyncio
httpx                      # also used as async test client
```

---

## Test fixtures

`test/fixtures/call_analyzed.json` — real Retell payload shape with **synthetic data only**:
- `name`: "Jane Testpatient"
- `email`: "jane.test@example.com"
- `birthday`: "January 1, 1980"
- `from_number`: "+15550000001"

### Running locally against stub

```bash
# Install deps
pip install -r requirements.txt

# Run with stub source + stub destination
SOURCE=stub DESTINATION=stub uvicorn main:app --port 3000

# In another terminal, POST the fixture
curl -X POST http://localhost:3000/webhook \
  -H "Content-Type: application/json" \
  -H "x-retell-signature: test" \
  -d @test/fixtures/call_analyzed.json
```

> Note: signature validation will reject the `test` value unless you temporarily
> bypass it for local dev, or compute the correct HMAC against your test secret.

---

## Phase 0 scope boundary

**In scope:**
- Inbound webhook from Retell
- Clean call path → Zoho Intake Calls module write
- Stub source and stub destination
- File-based idempotency
- Dead-letter file

**Out of scope (Phase 1+):**
- Transcript field — field reserved in schema, do not implement yet
- Transferred / Voicemail branch routing logic
- Reviewer population
- Alerting / monitoring hooks
- Database-backed idempotency
- Retell retention / PII redaction configuration
- Any real PHI — build and test on synthetic data only

---

## Phase 1 stub hooks (leave as comments in place)

```python
# src/destinations/zoho.py — bottom of file
# Phase 1: async def notify_staff(record: IntakeRecord) -> None: ...
# Phase 1: async def trigger_pipeline(record: IntakeRecord) -> None: ...

# src/sources/__init__.py — in get_normalizer()
# Phase 1: elif settings.SOURCE == "ehr": from .ehr import normalize
# Phase 1: elif settings.SOURCE == "webform": from .webform import normalize
```

---

## Acceptance criteria

- [ ] POST `/webhook` with valid `call_analyzed` fixture → record appears in Zoho Intake Calls module
- [ ] POST with duplicate `call_id` → 200, no second record written
- [ ] POST with `event: "call_started"` → 200, nothing written
- [ ] POST with invalid signature → 401
- [ ] Zoho unavailable (mock Zoho to fail) → record written to dead-letter file
- [ ] `DESTINATION=stub` → record logged to console, no Zoho call made
- [ ] `SOURCE=stub DESTINATION=stub` → full pipeline runs locally with no external calls
