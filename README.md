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
| [CATALYST-SETUP.md](CATALYST-SETUP.md) | Platform setup runbook: CLI → console → deploy. |
| [catalyst-intake/SCAFFOLD.md](catalyst-intake/SCAFFOLD.md) | How to generate the CLI-owned manifests around this code, and test on the dev project. |

When the spec and the design note disagree, the **design note wins** — it supersedes the
spec where the platform forced a change.

---

## Project layout

```
catalyst-intake/
├── functions/
│   ├── ingest/                 # Advanced I/O — the HTTP gate
│   │   ├── main.py             # handler: sig-gate → filter → enqueue → 200
│   │   └── webhook_retell.py   # HMAC-SHA256 over raw body
│   └── processor/              # Job Function — the worker
│       ├── main.py             # parse → idempotency → normalize → write → dead-letter
│       ├── settings.py         # env-var config
│       ├── models.py           # IntakeRecord + derive_status()
│       ├── mapper.py           # IntakeRecord → Zoho payload
│       ├── idempotency.py      # COQL dedup (no-op mark_processed)
│       ├── zoho_auth.py        # OAuth token cache + COQL helper
│       ├── deadletter.py       # File Store dead-letter (log fallback)
│       ├── sources/            # router + retell.py + stub.py
│       └── destinations/       # router + zoho.py + stub.py
├── test/                       # unit tests, fixture, signing helper
├── .env.example                # documented key list (values set as Catalyst env vars)
└── SCAFFOLD.md
```

Each function is zipped and deployed independently. Ingest is kept deliberately thin so
there is effectively nothing to share between the two functions.

The CLI-generated manifests (`catalyst.json`, per-function `catalyst-config.json`) are
**not** in the repo — generate them with the Catalyst CLI (see
[SCAFFOLD.md](catalyst-intake/SCAFFOLD.md)).

---

## Quickstart

### Unit tests (local, no Catalyst/Zoho)

```bash
cd catalyst-intake/functions/processor
pip install -r requirements.txt && pip install pytest
cd ../.. && python -m pytest test -q
```

Covers normalization, status derivation, the Zoho field mapping, and the
missing-required-field paths. The Ingest→Pool→Processor seam is **not** testable locally
(no local Job Pool) — it is validated on the dev project.

### End-to-end (deploy-to-dev)

There is no single-command local end-to-end run. Deploy to a `voice-intake-dev` Catalyst
project and exercise the full pipeline there. Full steps in
[SCAFFOLD.md](catalyst-intake/SCAFFOLD.md); in short: generate manifests → create the
`intake-processor` Job Pool → set env vars → `catalyst deploy` → sign a fixture with
`test/sign_fixture.py` → POST it with `curl --data-binary`.

Run fully stubbed first (`SOURCE=stub DESTINATION=stub`, no external calls), then flip
`DESTINATION=zoho` to validate COQL idempotency + the real module write.

---

## Configuration

Set as Catalyst environment variables, **per function** (see
[.env.example](catalyst-intake/.env.example) for the full list):

| Function | Key vars |
|----------|----------|
| Ingest | `RETELL_WEBHOOK_SECRET`, `JOB_POOL_NAME`, `PROCESSOR_FUNCTION` |
| Processor | `SOURCE`, `DESTINATION`, `ZOHO_CLIENT_ID/SECRET/REFRESH_TOKEN`, `ZOHO_BASE_URL`, `ZOHO_ACCOUNTS_URL`, `ZOHO_MODULE`, `LOG_LEVEL` |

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
