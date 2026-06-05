# Catalyst Intake Middleware — Project Setup Runbook

> ⚠️ **Superseded in places.** This runbook was written before the SDK was verified. The
> following were **wrong** and are corrected in `catalyst-intake-design.md` §2a and
> `SCAFFOLD.md` (verified against `zcatalyst-sdk==1.4.0` + a working reference app):
> - Handler signatures: real is Ingest `def handler(request)` (Flask) and Processor
>   `def handler(job_request, context)` — **not** `handler(request, response)` / `handler(event)`.
> - SDK context: `zcatalyst_sdk.initialize()` (no args).
> - Job submit: `app.job_scheduling().JOB.submit_job(job_meta)` — not `.job_pool(name)`.
> - Package: `zcatalyst-sdk` — not `zcatalyst-sdk-python`. Runtime: `python_3_12`, not 3.9.
> The conceptual steps (Job Pool, env vars, deploy-to-dev) below still hold.

> Companion to `catalyst-intake-spec.md` and `catalyst-intake-design.md`.
> This is the scaffolding sequence: CLI setup → console configuration → local
> serve/test. Read it once before touching the keyboard. Order matters.

---

## Prerequisites

```bash
npm install -g zcatalyst-cli   # installs the catalyst CLI globally
catalyst --version             # confirm install
catalyst login                 # authenticate against your Zoho account
```

Python 3.9 is the supported runtime. Use it for both functions.

---

## Project structure you're building

```
catalyst-intake/
├── catalyst.json                     # project manifest — auto-generated
├── functions/
│   ├── ingest/                       # Advanced I/O — receives Retell webhook
│   │   ├── main.py
│   │   ├── catalyst-config.json      # auto-generated; type = "Advanced_IO"
│   │   └── requirements.txt
│   └── processor/                    # Job Function — does all the actual work
│       ├── main.py
│       ├── catalyst-config.json      # auto-generated; type = "Job"
│       └── requirements.txt
└── .catalystrc                       # CLI environment binding — auto-generated
```

There is no `client/` directory — this is a backend-only project.

---

## Step 1 — Initialize the Catalyst project

```bash
mkdir catalyst-intake && cd catalyst-intake
catalyst init
```

The CLI prompts:
- **Select project:** choose an existing Catalyst project or create a new one
  from the console first (Console → New Project → give it a name like
  `voice-intake-dev`).
- **Initialize functions?** Yes
- **Initialize client?** **No** — backend only.

This creates `catalyst.json` and `.catalystrc` in the project root.

---

## Step 2 — Add the Ingest function (Advanced I/O)

```bash
catalyst functions:add
```

Prompts:
- **Function name:** `ingest`
- **Stack:** Python
- **Type:** `Advanced_IO`
- **Install SDK dependencies?** Yes

This creates `functions/ingest/` with `main.py`, `catalyst-config.json`,
and `requirements.txt` (with `zcatalyst-sdk-python` already in it).

> ⚠️ Do not copy boilerplate from a Basic I/O function into this directory.
> The module signatures differ and the mismatch fails silently on deploy.

---

## Step 3 — Add the Processor function (Job Function)

```bash
catalyst functions:add
```

Prompts:
- **Function name:** `processor`
- **Stack:** Python
- **Type:** `Job`
- **Install SDK dependencies?** Yes

This creates `functions/processor/` with the same file set, but the
`catalyst-config.json` type will be `"Job"` and the `main.py` boilerplate
will export the Job function signature (not an HTTP handler).

---

## Step 4 — Install dependencies in each function

The `zcatalyst-sdk-python` package is installed by the CLI step above and
recorded in `requirements.txt`. Additional packages go into the same file:

```
# functions/ingest/requirements.txt
zcatalyst-sdk-python
structlog

# functions/processor/requirements.txt
zcatalyst-sdk-python
structlog
requests
```

Catalyst installs from `requirements.txt` at deploy time. To install locally
for development:

```bash
cd functions/ingest && pip install -r requirements.txt
cd ../processor && pip install -r requirements.txt
```

Do not put shared code in a top-level directory and expect it to be available
at runtime — each function is zipped and deployed independently. If you have
shared modules (source adapters, mapper, etc.), duplicate them into each
function directory or use a pre-deploy copy step.

---

## Step 5 — Configure environment variables

Environment variables are set per-function in the Catalyst console:

Console → Serverless → Functions → `ingest` → **Configurations** tab →
Environment Variables

Add:
```
RETELL_WEBHOOK_SECRET    <from Retell dashboard>
JOB_POOL_NAME            intake-processor        (match what you create in Step 6)
```

For `processor`:
```
ZOHO_CLIENT_ID
ZOHO_CLIENT_SECRET
ZOHO_REFRESH_TOKEN
ZOHO_BASE_URL            https://www.zohoapis.com
DESTINATION              zoho                    (or "stub" for testing)
LOG_LEVEL                info
```

> There is no `.env` file at deploy time — Catalyst injects these at
> runtime. The `.env.example` from the spec is still useful for local
> `catalyst serve`, which reads from a local `.env` in the function
> directory.

---

## Step 6 — Create the Job Pool in the console

The Job Pool must exist before you deploy, because `ingest` submits jobs to
it by name.

Console → **Job Scheduling** → Job Pool → **New Job Pool**

- **Pool name:** `intake-processor`
- **Type:** Functions
- **Target function:** `processor` (if already deployed; otherwise come back
  after Step 8 and set this)
- **Memory allocation:** start at 256 MB; tune against observed performance.
  The docs note that dispatch delays occur if allocated memory is
  insufficient for the job function's footprint.
- **Max concurrent jobs:** 5 (conservative start; see design note §8 open
  item 2)

Write down the exact pool name — `ingest`'s SDK call references it by name.

---

## Step 7 — The function signatures

### `functions/ingest/main.py` — Advanced I/O entry point

```python
# Advanced I/O functions receive a Flask-compatible (request, response) pair.
# The Catalyst runtime calls the handler function by name.
import zcatalyst_sdk as catalyst

def handler(request, response):
    # 1. validate x-retell-signature (sync, pre-enqueue)
    # 2. filter to call_analyzed only
    # 3. submit job to Job Pool with raw body as params
    # 4. return response.send(200, 'OK')
    pass
```

### Submitting a job from ingest (Python SDK)

```python
import os
import json
import zcatalyst_sdk as catalyst

def handler(request, response):
    # ... validation/filtering above ...

    app = catalyst.initialize(request)
    job_scheduling = app.job_scheduling()
    job_pool = job_scheduling.job_pool(os.environ['JOB_POOL_NAME'])

    job_pool.submit_job({
        'job_name': f'intake-{call_id}',
        'target_function': 'processor',
        'params': {'payload': json.dumps(raw_body)}
    })

    return response.send(200, 'OK')
```

> The `params` field is the only channel for passing data to the processor.
> Keep it a stringified JSON blob — the processor parses it back out.

### `functions/processor/main.py` — Job Function entry point

```python
# Job Functions receive an event dict — no request/response.
# Raise an exception to signal failure to the Job Pool retry machinery.
import json
import zcatalyst_sdk as catalyst

def handler(event):
    raw_body = json.loads(event['params']['payload'])
    # ... idempotency check, normalize, write to Zoho ...
```

The Job Function does **not** return an HTTP response. Raising an unhandled
exception marks the job as failed and triggers the pool's retry logic.

---

## Step 8 — Deploy

```bash
# from project root
catalyst deploy --only functions/ingest
catalyst deploy --only functions/processor
```

Or deploy both at once:

```bash
catalyst deploy
```

After first deploy, go back to the Job Pool (Step 6) and set the target
function to `processor` if you couldn't do it at creation time.

---

## Step 9 — Local development and testing

### Serve the Ingest function locally

```bash
cd functions/ingest
catalyst serve
# → http://localhost:3000
```

`catalyst serve` only works for Advanced I/O (and Basic I/O) functions — not
Job Functions. To test the Processor locally, use the function shell:

```bash
catalyst functions:shell
# then invoke the processor handler directly with a test payload
```

### Local test flow

1. Run `catalyst serve` in `functions/ingest/` with `DESTINATION=stub` in
   the local `.env`.
2. POST a fixture:
   ```bash
   curl -X POST http://localhost:3000/webhook \
     -H "Content-Type: application/json" \
     -H "x-retell-signature: <computed-hmac>" \
     -d @test/fixtures/call_analyzed.json
   ```
3. Confirm 200 response and that the job submission was logged.
4. For the Processor, use `catalyst functions:shell` and feed it the same
   fixture payload manually. Note: the shell launches a Node.js REPL — to
   test a Python Job Function locally, invoke `main.handler(event)` directly
   from a Python script with a synthetic event dict instead.

---

## Gotchas and known friction points

**Module type mismatch.** The boilerplate in `main.py` differs by function
type. If you initialize an Advanced I/O function and then accidentally use
the Job Function boilerplate (or vice versa), deploy succeeds but the
function will fail at invocation with an unhelpful error. Check
`catalyst-config.json` → `"type"` field to confirm.

**Python functions cannot be edited in the Catalyst console.** The console
editor is Node.js only. All edits must be made locally and deployed via the
CLI. Don't expect to make quick fixes in the browser.

**Job Pool must exist before ingest deploys.** The pool name is a runtime
reference, not a deploy-time one, so deploy technically succeeds without it —
but the first real webhook will throw. Create the pool in Step 6 before
testing.

**SDK `catalyst.initialize(request)` is required in Ingest.** Advanced I/O
functions must call `catalyst.initialize(request)` to get a context-bound SDK
instance. Calling it without the request object in an HTTPS function is
unsupported and will error.

**Job Functions: no request object.** There is no HTTP request in a Job
Function. Pass `event` to `catalyst.initialize(event)` — the event object
serves as the context.

**Params are strings.** The Job Pool params field is key-value string pairs.
Serialize the payload on enqueue (`json.dumps`) and deserialize it in the
processor (`json.loads`). Do not attempt to pass a nested dict directly.

**Advanced I/O timeout is 30 seconds.** Not a concern for Ingest (which
returns 200 in milliseconds), but it means Ingest cannot do any significant
work itself — everything heavy belongs in the Processor.

**Processor function memory.** The docs warn that insufficient memory
allocation on the Job Pool causes dispatch delays. Start at 256 MB and watch
the APM dashboard after first real calls.

---

## Decisions recorded

| Decision | Value |
|---|---|
| Language | Python 3.9 |
| Ingest function type | Advanced I/O |
| Processor function type | Job Function |
| Queue mechanism | Catalyst Job Pool (Functions type) |
| AppSail | Not used |
| Shared code strategy | Duplicated into each function directory (Phase 0) |
| Job Pool initial concurrency | 5 (open; tune against Zoho 429s) |
