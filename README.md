# Catalyst Intake Middleware

Middleware that sits between **Retell AI** (voice) and **Zoho CRM**. It receives a
`call_analyzed` webhook from Retell, validates it, normalizes the call into a structured
intake record, and writes it to the **Intake Calls** custom module in Zoho — behind
swappable source and destination adapters. Runs as two native **Zoho Catalyst**
serverless functions.

> **Phase 0.** Build and test on **synthetic data only** — no real PHI. See
> [scope](#scope--status).

---

## Architecture

```
Retell AI ──► [Ingest]  ──►  Job Pool  ──►  [Processor]  ──►  Zoho CRM (Intake_Calls)
              Advanced I/O    Catalyst       Job Function       HILT review by staff
              • HMAC gate     queue +        • idempotency
              • filter event  backpressure   • normalize
              • enqueue       (concurrency)  • write
              • 200 fast                      • dead-letter
```

- **Ingest** (Advanced I/O) is thin and fast: validate the `x-retell-signature` HMAC
  over the **raw body**, return **401** on failure, filter to `call_analyzed`, enqueue
  the raw payload to the Job Pool, and return **200** within milliseconds (Retell has a
  10s timeout). Enqueue failure → 500 so Retell retries; no call is silently dropped.
- **Job Pool** decouples acknowledgment from processing — survives instance freeze,
  smooths bursts, and rate-limits writes against Zoho via its concurrency setting.
- **Processor** (Job Function, synchronous) does the work: COQL idempotency check →
  source-adapter normalize → destination-adapter write → dead-letter on failure.

Why this shape (and why not the spec's original FastAPI + `BackgroundTask`): see the
[design note](catalyst-intake-design.md) §1–§2.

---

## Documents

| File | What it is |
|------|------------|
| [catalyst-intake-spec.md](catalyst-intake-spec.md) | Original build spec (the "what"). |
| [catalyst-intake-design.md](catalyst-intake-design.md) | **Revised design note — the source of truth.** Adapts the spec to Catalyst (COQL idempotency, File Store dead-letter, two-function queue, native sync stack) and records all decisions. |
| [CATALYST-SETUP.md](CATALYST-SETUP.md) | Platform setup runbook: CLI → console → deploy. ⚠️ Its SDK handler signatures predate verification — design note §2a corrects them. |
| [SCAFFOLD.md](SCAFFOLD.md) | How the CLI manifests fit around this code, and how to deploy/test on the dev project. |

When the spec and the design note disagree, the **design note wins** — it supersedes the
spec where the platform forced a change. Likewise, design note §2a (verified against the
real SDK) supersedes `CATALYST-SETUP.md` on handler signatures, package name, and runtime.

---

## Project layout

The Catalyst project is rooted at the repo root (`catalyst.json` → `source: functions`):

```
retell-demo/                    # repo root = Catalyst project root
├── catalyst.json               # CLI-generated project manifest
├── functions/
│   ├── ingest/                 # Advanced I/O — the HTTP gate
│   │   ├── main.py             # def handler(request): sig-gate → filter → JOB.submit_job → 200
│   │   ├── webhook_retell.py   # HMAC-SHA256 over raw body
│   │   └── catalyst-config.json
│   └── processor/              # Job Function — the worker
│       ├── main.py             # def handler(job_request, context): parse → idempotency → write → dead-letter
│       ├── settings.py         # env-var config
│       ├── models.py           # IntakeRecord + derive_status()
│       ├── mapper.py           # IntakeRecord → Zoho payload
│       ├── idempotency.py      # COQL dedup on Name (no-op mark_processed)
│       ├── zoho_auth.py        # OAuth token cache + COQL helper
│       ├── deadletter.py       # File Store dead-letter (log fallback)
│       ├── sources/            # router + retell.py + stub.py
│       ├── destinations/       # router + zoho.py + stub.py
│       └── catalyst-config.json, catalyst-inputs.json
├── test/                       # unit + handler tests, fixture, signing helper
├── .env.example                # documented key list (values set as Catalyst env vars)
└── SCAFFOLD.md
```

Each function is zipped and deployed independently. Ingest is kept deliberately thin so
there is effectively nothing to share between the two functions. The CLI-generated
manifests (`catalyst.json`, per-function `catalyst-config.json` / `catalyst-inputs.json`)
are committed; see [SCAFFOLD.md](SCAFFOLD.md).

---

## Quickstart

### Unit tests (local, no Catalyst/Zoho)

```bash
pip install structlog pydantic requests pytest flask   # flask enables the handler tests
python -m pytest test -q
```

Covers normalization, status derivation, the Zoho field mapping, the missing-required-field
paths, and both handler entrypoints (mocked Flask/SDK). The Ingest→Pool→Processor seam is
**not** testable locally (no local Job Pool) — it is validated on the dev project.

### End-to-end (deploy-to-dev)

There is no single-command local end-to-end run. Deploy to the `retell-demo` Catalyst
project (Development env) and exercise the full pipeline there. Full steps in
[SCAFFOLD.md](SCAFFOLD.md); in short: create the `intake-processor` Job Pool → set env
vars → `catalyst deploy` → sign a fixture with `test/sign_fixture.py` → POST it with
`curl --data-binary`.

Run fully stubbed first (`SOURCE=stub DESTINATION=stub`, no external calls), then flip
`DESTINATION=zoho` to validate COQL idempotency + the real module write.

---

## Configuration

Set as Catalyst environment variables, **per function** (see
[.env.example](.env.example) for the full list):

| Function | Key vars |
|----------|----------|
| Ingest | `RETELL_API_KEY` (webhook-badged key = signing secret), `RETELL_VERIFY_MAX_AGE_MS`, `JOB_POOL_NAME`, `PROCESSOR_TARGET` |
| Processor | `SOURCE`, `DESTINATION`, `ZOHO_CLIENT_ID/SECRET/REFRESH_TOKEN`, `ZOHO_BASE_URL`, `ZOHO_ACCOUNTS_URL`, `ZOHO_MODULE`, `FILESTORE_FOLDER_ID`, `LOG_LEVEL` |

**Zoho identity field:** Zoho's record-identity API name is always `Name`. `call_id` is
written to `Name` (label "Call Id"; the unique field and dedup key); the caller's name
goes to the custom `Caller_Name` field.

---

## Scope & status

**Phase 0 (in scope):** inbound Retell webhook → clean-call path → Zoho write; stub
source/destination; COQL idempotency; File Store dead-letter. **Synthetic data only.**

**Out of scope (Phase 1+):** transcript field, Transferred/Voicemail routing, reviewer
population, alerting hooks, DB-backed idempotency, real PHI.

**Open item:** Job Pool concurrency value — pending the org's Zoho CRM API rate limits
(≈5 placeholder). See design note §8.

**Governance:** classified **high-stakes / HILT** — nothing this middleware writes
triggers an automated action; records route to staff for review. See design note §0.
