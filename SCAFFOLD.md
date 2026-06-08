# Deploying & testing the Catalyst project

The Catalyst project is initialized at the **repo root** (`catalyst init` already ran).
The CLI-generated manifests are committed: `catalyst.json` (root) and each
`functions/<fn>/catalyst-config.json` (+ `processor/catalyst-inputs.json`). Stack is
`python_3_12`; types are `advancedio` (ingest) and `job` (processor).

> If you re-run `catalyst functions:add`, it scaffolds boilerplate `main.py` /
> `requirements.txt` — **don't** let it overwrite the files in this repo; keep the
> committed code and the generated `catalyst-config.json`. Confirm each
> `catalyst-config.json` `type` (`advancedio` / `job`) — a mismatch fails silently at
> invocation.

## 1. Job Pool (must exist before the first webhook)

Console → Job Scheduling → Job Pool → New Job Pool
- name: `intake-processor` (must match `JOB_POOL_NAME`)
- type: Functions · target: `processor` · memory: 256 MB · max concurrent: **5**
  (placeholder — tune against Zoho rate limits; design note §8.2)

## 2. File Store folder (for dead-letter)

Console → File Store → create a folder for dead-lettered records. Note its **numeric
folder id** and set it as `FILESTORE_FOLDER_ID` on the processor. If unset, dead-letter
falls back to structured error logs (still recoverable, less durable).

## 3. Environment variables

Set in the **Catalyst Console, per function, after deploy** (Serverless → Functions →
select the function → Configurations → Environment Variables). Each function has its own
set — they are **not** shared. **No leading/trailing whitespace** in values (a stray space
in the OAuth creds causes `invalid_client`).

> ⚠️ **Do not let `catalyst-config.json` carry an `"env_variables"` key.** An
> `"env_variables": {}` there **wipes the console-set vars on every deploy** (confirmed in
> the zoho-file-import-app reference app). We've removed it from both configs — keep it out.

Variables (see `.env.example` for the full key list):
- **ingest:** `RETELL_API_KEY` (**the Retell API key with the webhook badge** — this is the
  signing secret, not a separate "webhook secret"), `RETELL_VERIFY_MAX_AGE_MS` (replay
  window, default 5 min; set `0` to replay fixtures), `JOB_POOL_NAME`, `PROCESSOR_TARGET`
- **processor:** `SOURCE`, `DESTINATION`, `ZOHO_*`, `ZOHO_MODULE`, `FILESTORE_FOLDER_ID`, `LOG_LEVEL`

## 4. Deploy

```bash
catalyst deploy
```

> ⚠️ **Verify the job submission on first deploy.** `ingest` submits via
> `app.job_scheduling().JOB.submit_job(job_meta)`. The exact `job_meta` identifiers are
> unverified — we send `jobpool_name` + `target_name`. If Catalyst rejects them, switch to
> the numeric `jobpool_id` / `target_id` (visible in the console after deploy) and set
> `PROCESSOR_TARGET` to the function id. Watch the `enqueue_failed` log on the first call.

## 5. Local tests (pure functions + mocked handlers, no Catalyst/Zoho)

```bash
pip install structlog pydantic requests pytest flask   # flask enables the handler tests
python -m pytest test -q
```

Covers normalize / derive_status / mapper / missing-field paths, plus both handler
entrypoints with mocked Flask + SDK. The Ingest→Pool→Processor seam has **no local
equivalent** — validate it on the dev project (design note §7).

## 6. End-to-end on the dev project (`retell-demo`, Development env)

```bash
# Sign the exact bytes you will send (the 401 gate is real — no bypass):
python test/sign_fixture.py "$RETELL_API_KEY" test/fixtures/call_analyzed.json

# POST with --data-binary to preserve the signed bytes:
curl -X POST "<deployed-ingest-url>" \
  -H "Content-Type: application/json" \
  -H "x-retell-signature: <output-of-sign_fixture>" \
  --data-binary @test/fixtures/call_analyzed.json
```

Run fully stubbed first (`SOURCE=stub DESTINATION=stub`): expect `200 OK`, an `enqueued`
log in ingest, and a `stub_write` log in the processor job. Then flip `DESTINATION=zoho`
(and `SOURCE=retell`) to validate COQL idempotency + the real module write.

> The Advanced I/O handler routes on `request.path`; this function processes any POST, so
> confirm the deployed URL/route after first deploy and adjust the curl target.
