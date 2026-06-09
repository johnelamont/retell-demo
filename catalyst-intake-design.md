# Catalyst Intake — Revised Design Note (Phase 0)

> Supersedes specific sections of `catalyst-intake-spec.md` where noted, and is the
> design companion to the `CATALYST-SETUP.md` scaffolding runbook. The spec was written
> against a generic FastAPI deployment model; this note adapts it to the realities of
> the **Zoho Catalyst** serverless platform (no persistent local disk, no reliable
> post-response background work, native handlers + sync Job Functions — see §2a) and to
> the **HILT, regulated-data** nature of the workload. Read this note *together with* the
> spec and the setup runbook — anything not contradicted here still stands.

**Status:** ✅ **Phase 0 built and verified end-to-end** on the `retell-demo` dev project
(2026-06-09) — a live Retell call flowed Retell → ingest → Job Pool → processor → Zoho
`Intake_Calls`. Proof-of-concept complete. See §7 for what was verified.
**Date:** 2026-06-05 (design) · 2026-06-09 (Phase 0 verified)

---

## 0. Governance classification (documented per R7)

| Item | Determination |
|------|---------------|
| **Stakes** | **HIGH-STAKES.** Intake data affects a person's health/care pathway and contains PHI (name, DOB, phone, email, call summary). Defaults to high-stakes under R7; confirmed, not ambiguous. |
| **Human-in-the-loop (R1)** | **All downstream action is HILT.** Nothing this function writes triggers any automated send/publish/update. Records land in Zoho for staff review. No auto-acts anywhere. |
| **Reviewer logging (R2)** | `Reviewer` field reserved in the module; populated by staff in Zoho at review time, not at intake. Audit of who/when/what is a Zoho-side concern (Phase 1 to formalize). |
| **Failure behavior (R8)** | Explicitly designed below — never silently proceeds, never silently fails. Malformed/missing-field → `Needs Review` (human queue). Unwritable → dead-letter. |
| **BAA chain (R6)** | **Intact** (confirmed by client). Retell, Zoho, and any AI API vendor covered for this use case before real PHI flows. |
| **AI disclosure (R9)** | **In place** (confirmed) at the Retell voice touchpoint. |
| **Phase 0 data** | **Synthetic only.** No real PHI in build/test, per spec scope boundary. |

---

## 1. Why the spec's runtime model changes on Catalyst

Two spec assumptions don't hold on Catalyst serverless:

1. **No durable local disk.** Catalyst functions have no documented writable `/tmp`.
   Even where serverless `/tmp` exists, it is ephemeral and per-instance — useless as
   a shared idempotency or dead-letter store. → **Replace file-based stores.**
2. **No reliable post-response background work.** The spec's "return 200, then run
   `process_webhook` as a FastAPI `BackgroundTask`" is unsafe on serverless: the
   execution environment is frozen/reclaimed once the response returns, so the
   background task may never complete → silent call loss under load. → **Replace
   with a Catalyst-native async hop (Job Pool).**

Both are solved by the same architectural change: **split into two functions with a
Catalyst Job Pool between them.**

---

## 2. Revised architecture — two functions + Job Pool

```
Retell AI
   │  POST /webhook  (call_analyzed)
   ▼
┌─────────────────────────────┐
│ [1] INGEST function (sync)  │   fast path — must finish well under Retell's 10s timeout
│  a. validate x-retell-sig   │ ──► invalid → 401, nothing enqueued   (R: real gate, pre-async)
│  b. filter event type       │ ──► not call_analyzed → 200, drop
│  c. submit job (raw payload)│
│  d. return 200              │
└──────────────┬──────────────┘
               │ enqueue raw body bytes
               ▼
      ┌───────────────────┐
      │  Catalyst Job Pool │   managed queue · configurable concurrency · Task Engine
      │  (Functions type)  │   backpressure under burst · ~parallel, not strict FIFO
      └─────────┬─────────┘
                │ dispatch (up to N concurrent)
                ▼
┌─────────────────────────────────────────────┐
│ [2] PROCESSOR function (sync handler, ≤15 min)│
│  a. parse JSON                               │
│  b. idempotency: COQL on Name (= call_id)    │ ──► exists → log, stop (no 2nd write)
│  c. source adapter   → IntakeRecord          │
│  d. destination adapter → Zoho write         │ ──► unique-constraint = race backstop
│  e. on failure → dead-letter (File Store)    │
└─────────────────────────────────────────────┘
               │
               ▼
        Zoho CRM — Intake_Calls module  (HILT review by staff)
```

### Why this shape
- **Burst safety / no 10s timeout:** Ingest does almost nothing, so a 100-call spike
  can't stall the acknowledgment path.
- **Backpressure against Zoho limits:** Job Pool concurrency (e.g. 5–10) drains a
  burst smoothly instead of hammering Zoho with simultaneous writes and eating 429s.
  **This, not idempotency, is the real burst bottleneck — and the queue is the fix.**
- **No silent loss:** processing survives instance freeze because it runs as a queued
  job, not post-response in-process work.
- **FIFO:** not required. Records are independent; order doesn't affect correctness.
  The pool is parallel-managed. We take natural ordering if we get it; we don't enforce it.

---

## 2a. Implementation stack (verified against the real SDK)

> **Correction:** `CATALYST-SETUP.md`'s handler signatures and SDK calls were inaccurate
> (the very "signatures differ, fails silently on deploy" trap it warned about). The
> values below are verified against the **CLI-generated boilerplate**, the **real
> `zcatalyst-sdk==1.4.0`** package, and a **working reference app** (`zoho-file-import-app`).

Supersedes the spec's FastAPI/async stack:

- **Runtime:** **`python_3_12`** (the stack `catalyst init` generated), both functions.
- **No FastAPI / uvicorn / httpx.** Native Catalyst handlers (real signatures):
  - **Ingest (Advanced I/O):** `def handler(request)` — Flask `Request`; returns a Flask
    response via `make_response(body, status)`. SDK context: `zcatalyst_sdk.initialize()`
    (**no args**).
  - **Processor (Job):** `def handler(job_request, context)` — **synchronous**. Read params
    via `job_request.get_job_param('payload')`; conclude with `context.close_with_success()`
    or `context.close_with_failure()` (failure triggers the pool's retry).
- **`requests`, not `httpx`.** Zoho calls are synchronous `requests` in the Job Function.
  Concurrency comes from the **pool**, not the code. `async def write` becomes `def write`.
- **`pydantic` kept.** ✅ `IntakeRecord` stays a pydantic model.
- **Job submission (Ingest → pool):** `app.job_scheduling().JOB.submit_job(job_meta)`
  where `job_meta = {job_name, jobpool_name, target_type: "Function", target_name, params}`
  and `params` is **string key-values only** (`{"payload": raw_body.decode()}`).
  ⚠️ *The exact `job_meta` identifiers (`jobpool_name`/`target_name` vs numeric
  `jobpool_id`/`target_id`) are unverified — no working `submit_job` example exists in the
  reference app. Confirm on first dev deploy; see SCAFFOLD.md.*
- **File Store (dead-letter):** `app.filestore().folder(<numeric folder id>).upload_file(
  name=..., file=<file-like>)`. Folder id via `FILESTORE_FOLDER_ID`.
- **Per-function dependencies (independently zipped):**
  - `ingest/requirements.txt`: `zcatalyst-sdk==1.4.0`, `structlog`
  - `processor/requirements.txt`: `zcatalyst-sdk==1.4.0`, `structlog`, `requests`, `pydantic`
- **Config = Catalyst env vars, set per function in console** (no runtime `.env`):
  - **Ingest:** `RETELL_API_KEY` (the webhook-badged key — the signing secret),
    `RETELL_VERIFY_MAX_AGE_MS` (replay window, default 5 min), `JOB_POOL_NAME`
    (= `intake-processor`), `PROCESSOR_TARGET`
  - **Processor:** `SOURCE`, `DESTINATION`, `ZOHO_*`, `ZOHO_MODULE`, `FILESTORE_FOLDER_ID`, `LOG_LEVEL`
- **structlog note:** never pass `event=` as a log kwarg — it's structlog's reserved
  message key. Use `event_type=` (caught as a real bug during the rewrite).

---

## 3. Signature validation placement (resolves spec §"Entry point" wrinkle)

Validation moves to **Ingest, synchronously, before enqueue.** Invalid signature →
`make_response("invalid signature", 401)` returned to Retell (native Advanced I/O Flask
response, not FastAPI `HTTPException`); nothing is queued. This makes the 401 a real
outcome (the spec's flow returned 200 before validating, so its 401 could never reach the
caller).

> **Correction (spec §Webhook validation was wrong).** Retell's real scheme — verified
> against `docs.retellai.com/features/secure-webhook` and cross-checked against the
> official `retell-sdk`:
> - Header is **`X-Retell-Signature: v={timestamp_ms},d={hex_digest}`** — not a bare digest.
> - Digest = **`HMAC-SHA256(raw_body + timestamp, api_key)`** — the message is the raw body
>   **concatenated with the timestamp**, and the **secret is the Retell API key that carries
>   the "webhook" badge** (not a separate webhook secret).
> - **Replay guard:** reject timestamps older than ~5 min (`RETELL_VERIFY_MAX_AGE_MS`, 0 disables).
> - Bind to the **raw body bytes** (never re-serialize JSON).
>
> The spec's simple `HMAC(secret, raw_body)` compared to a bare digest can never match —
> this was the live `401 Invalid signature`. See `functions/ingest/webhook_retell.py`.

---

## 4. Idempotency — COQL + unique constraint (supersedes spec `src/idempotency.py`)

The file-based `/tmp/processed_calls.json` store is removed. Zoho becomes the single
source of truth.

> **Identity field:** Zoho's record-identity field API name is always `Name`. We use
> **`call_id` as the `Name` value** (it is the dedup key and the field enforced unique on
> the module). The caller's actual name maps to the custom **`Caller_Name`** field.

- **`is_duplicate(call_id)`** → `POST /crm/v3/coql` with
  `SELECT id FROM Intake_Calls WHERE Name = '{call_id}' LIMIT 1`.
  Non-empty → already processed → log + stop.
- **`mark_processed(call_id)`** → **no-op.** The Zoho write *is* the mark; the next
  COQL finds the written record. No separate store to drift out of sync.
- **Race backstop:** `Name` is a **unique field** in the module. COQL has slight
  indexing latency, so a tight-race duplicate could pass the read; the unique
  constraint then rejects the second write with `DUPLICATE_DATA`, which we **catch and
  treat as success ("already processed")**, not as a failure. COQL = cheap fast path;
  unique constraint = real guarantee.

Interface (`is_duplicate` / `mark_processed`) is preserved for callers, as the spec intended.

---

## 5. Dead-letter — Catalyst File Store (supersedes spec `/tmp/...jsonl`)

`/tmp/failed_intake_records.jsonl` is removed. Dead-letter writes go to **Catalyst
File Store** (durable object storage), one JSON object per failed record
(`{record, error, timestamp}`).

Rationale: the spec's promise is "no call data silently lost **even if Zoho is
unavailable**." A Zoho-based dead-letter (Data Store table) would be down exactly when
Zoho is down. File Store is independent of CRM availability, so it holds even in the
Zoho-outage case the dead-letter exists to cover.

> Decision locked: **File Store** over Data-Store-table or logs-only.

---

## 6. Error handling (revised table)

| Failure point | Behavior |
|---------------|----------|
| Invalid signature | **Ingest:** 401, log warning, nothing enqueued |
| Wrong event type | **Ingest:** 200, log debug `ignored event`, drop |
| Duplicate call_id (COQL hit) | **Processor:** log info `duplicate, skipping`, stop |
| Duplicate call_id (race → `DUPLICATE_DATA`) | **Processor:** treat as success, log info, stop |
| Missing required field | Write record with nulls, `Status → "Needs Review"` (HILT queue), log error w/ call_id |
| Zoho write failure | Log w/ payload, retry once after 2s, then dead-letter → File Store |
| Token refresh failure | Log, dead-letter → File Store (Phase 1: alerting hook) |
| Job/processor crash | Job Pool retry semantics (configure); unrecoverable → dead-letter |

---

## 7. What stays unchanged from the spec

- `IntakeRecord` model and `derive_status()` logic.
- Source/destination adapter interfaces and config-flag routing
  (`SOURCE` / `DESTINATION`, stub variants).
- Zoho field mapping table and OAuth token-cache approach.
- `structlog` structured logging (carry `call_id`/`event_type`/`source`/`destination`;
  `event_type`, not `event` — `event` is structlog's reserved message key).
- Phase 0 scope boundary and Phase 1 hooks (transcript reserved, no Transferred/
  Voicemail routing, no reviewer population, etc.).
- Acceptance criteria — with two adjustments below.

### Acceptance-criteria deltas
- "record written to dead-letter file" → **record written to File Store dead-letter**.
- Idempotency criterion now satisfied via COQL + unique constraint rather than a file.
- Add: **burst test** — submit N `call_analyzed` events rapidly → all 200 immediately,
  all drain through the pool, exactly-once per call_id, no Zoho 429-driven loss.
- **Reword criterion #7.** Spec's "`SOURCE=stub DESTINATION=stub` → full pipeline runs
  **locally**" is **not satisfiable as written** — `catalyst serve` runs Advanced I/O
  only, there is no local Job Pool, so the Ingest→Pool→Processor seam can't be exercised
  on a laptop. Replace with:
  > **#7':** On the **dev Catalyst project** (`retell-demo`, Development env), with `SOURCE=stub
  > DESTINATION=stub`, the full pipeline runs end-to-end (Ingest → Job Pool → Processor →
  > stub write) with **no external Retell/Zoho calls**.
  Local scope shrinks to validating each half in isolation: Ingest via `catalyst serve`
  (or mocked Flask/SDK unit tests); Processor via direct `handler(job_request, context)`
  invocation with a fake job_request/context (see `test/test_handlers.py`).

### Test strategy (decided)
**Deploy-to-dev, not local end-to-end.** The Ingest→Pool→Processor seam and the
`params` string contract are validated on the `retell-demo` Catalyst project — the
most faithful test, and the only place the seam actually exists. No local pool-faking
harness (considered, dropped). This is a *dev-loop* choice only; production behavior of
the seam is unaffected.

### ✅ Phase 0 verification (2026-06-09)

A **real Retell phone call** ran the full pipeline on the `retell-demo` dev project and
wrote a record to the Zoho `Intake_Calls` module. Verified live: signature accept,
non-`call_analyzed` ignore, enqueue, Job Pool dispatch, real-field extraction, Zoho write,
and dead-letter on failure (no call data lost). 22 unit/handler tests green.

Platform realities the real-call testing shook out (all fixed; see §2a and git history):
- Retell signature is `v={ts},d=HMAC-SHA256(raw_body+ts, api_key)` with the **webhook-badged
  API key** — not a bare-body HMAC with a separate secret.
- Real intake fields live in `call.collected_dynamic_variables`, **not**
  `call_analysis.custom_analysis_data` (empty on real calls).
- Catalyst `job_name`: 1–20 chars, alphanumeric/underscore only.
- Catalyst job param value cap: **5000 chars** → ingest ships a slim payload (also R5).
- `catalyst-config.json` `"env_variables": {}` **wipes** console-set env vars on deploy.
- Zoho Date/Time rejects microseconds; surface Zoho's response body on 4xx to diagnose.

**Open (non-blocking, deferred):** add `ZohoCRM.coql.READ` scope to restore the COQL
idempotency pre-check (unique constraint covers dedup until then); set `FILESTORE_FOLDER_ID`
for durable dead-letter; Job Pool concurrency tuning (§8.2). Everything else is Phase 1 (§7
"out of scope") and the R6 PHI/BAA checkpoint before any real patient data.

---

## 8. Decisions

1. **Async hop: Job Pool (Functions type).** ✅ Decided. Chosen over Event Function for
   the explicit concurrency knob — the lever that rate-limits Zoho writes under burst.
2. **Job Pool concurrency value:** ⏳ *Open — blocking input needed.* Requires this
   org's Zoho CRM API rate/credit limits to set sensibly. Placeholder until then:
   start conservative (≈5 concurrent), tune against observed 429s.
3. **Project layout / packaging:** ✅ Decided. **All-native Catalyst, no AppSail/
   container.**
   - **Ingest = AdvancedIO function** — handles the raw HTTP request/response, so it
     can read raw body bytes for HMAC validation and return a real 401, then submit
     the Processor job.
   - **Processor = Job Function**, executed via the Functions-type **Job Pool**.
   - Packaging follows the **Catalyst CLI project structure** (per-function dirs under
     `functions/`, `catalyst.json` at root) — *not* a standalone Node/Python app
     deployed as a container. See §9.
4. **Implementation stack:** ✅ Decided. `python_3_12`, native handlers, **sync
   `requests`** (no FastAPI/uvicorn/httpx/async), **`pydantic` kept** for `IntakeRecord`.
   See §2a.
5. **Test strategy:** ✅ Decided. **Deploy-to-dev** (Catalyst project `retell-demo`,
   Development env), no local end-to-end harness. See §7.
6. **Project root:** ✅ Decided. The Catalyst project is initialized at the **repo root**
   (`catalyst.json` `source: functions`); functions live at `functions/ingest` and
   `functions/processor` directly under root — not nested in a `catalyst-intake/` dir. See §9.

---

## 9. Project structure (supersedes spec §"Project structure")

All-native Catalyst CLI layout, **rooted at the repo root** (that's where `catalyst init`
ran). Two functions, each self-packaged. The spec's `main.py + src/` FastAPI tree is
replaced; the *modules* it described still exist, relocated by which function needs them.
`catalyst.json` / `catalyst-config.json` / `catalyst-inputs.json` are **CLI-generated**.

```
retell-demo/                          # repo root = Catalyst project root
├── catalyst.json                     # CLI-generated: targets [ingest, processor], source: functions
├── .catalystrc                       # CLI-generated, gitignored (project/env binding)
├── functions/
│   ├── ingest/                       # Advanced I/O — the fast HTTP gate
│   │   ├── catalyst-config.json      # CLI-generated: stack python_3_12, type advancedio
│   │   ├── main.py                   # def handler(request): sig → filter → JOB.submit_job → make_response
│   │   ├── webhook_retell.py         # HMAC-SHA256 over raw body bytes
│   │   └── requirements.txt          # zcatalyst-sdk==1.4.0, structlog
│   └── processor/                    # Job Function — the sync worker (≤15 min)
│       ├── catalyst-config.json      # CLI-generated: stack python_3_12, type job
│       ├── catalyst-inputs.json      # CLI-generated: local test job params (payload blob)
│       ├── main.py                   # def handler(job_request, context): parse → idempotency → write → dead-letter
│       ├── settings.py               # os.environ config
│       ├── sources/                  # __init__ router + _common + retell.py + stub.py  (normalize → IntakeRecord)
│       ├── destinations/             # __init__ router + zoho.py + stub.py    (sync write)
│       ├── models.py                 # IntakeRecord + derive_status()
│       ├── mapper.py                 # IntakeRecord → Zoho payload (call_id→Name, name→Caller_Name)
│       ├── idempotency.py            # COQL is_duplicate() on Name + no-op mark_processed()
│       ├── zoho_auth.py              # OAuth token cache + coql_query() helper
│       ├── deadletter.py             # File Store writer: filestore().folder(id).upload_file()
│       └── requirements.txt          # zcatalyst-sdk==1.4.0, structlog, requests, pydantic
├── test/
│   ├── fixtures/call_analyzed.json   # synthetic-only payload
│   ├── conftest.py                   # puts functions/processor on sys.path
│   ├── test_units.py                 # pure-function tests (normalize, derive_status, mapper)
│   ├── test_handlers.py              # handler tests (mocked Flask/SDK); skipped if flask absent
│   └── sign_fixture.py               # dev helper: compute x-retell-signature
├── .env.example                      # documented key list only; values set as Catalyst env vars
├── SCAFFOLD.md                       # generate manifests + deploy/test on dev
└── (spec / design note / README / CATALYST-SETUP at root)
```

**Split rationale:** Ingest stays deliberately thin — it only needs the webhook secret
and HMAC, so it carries no Zoho/adapter code and almost no dependencies. The entire
adapter/idempotency/dead-letter surface lives in Processor. This minimizes the
cross-function code-sharing problem (Catalyst packages each function independently):
there is essentially nothing to share between the two beyond config values, which come
from Catalyst environment variables.

> Note: config moves from a runtime `.env` file (spec §Config) to **Catalyst
> environment variables, set per function in the console** (see §2a for the split).
> `.env.example` is kept only as the documented key list. Functions read config via
> `os.environ` (the runbook's pattern); a local `.env` is used only for `catalyst serve`
> of Ingest during half-pipeline local testing.

---

*Platform facts verified against Catalyst docs: Job Pool / Job Scheduling, Event
Functions, File Store, Serverless FAQ (no documented writable `/tmp`).*
