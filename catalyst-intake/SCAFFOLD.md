# Scaffolding the Catalyst project around this code

This repo contains the **application code** for the two functions. The two
CLI-generated manifests — `catalyst.json` (project root) and each
`functions/<fn>/catalyst-config.json` — are **intentionally not hand-written**: their
schema is owned by the Catalyst CLI, and a guessed manifest is exactly the
"deploy succeeds, invocation fails silently" trap the setup runbook warns about.
Generate them with the CLI, then the code below drops into place.

## 1. Generate the manifests (one time)

```bash
npm install -g zcatalyst-cli
catalyst login
catalyst init            # in this catalyst-intake/ dir; functions = yes, client = NO
catalyst functions:add   # name: ingest    | stack: Python (3.9) | type: Advanced_IO
catalyst functions:add   # name: processor | stack: Python (3.9) | type: Job
```

`functions:add` will scaffold `main.py` / `requirements.txt` boilerplate in each
function dir. **Overwrite that boilerplate with the files already in this repo** (keep
the generated `catalyst-config.json`). Confirm each `catalyst-config.json` `type` is
`Advanced_IO` (ingest) and `Job` (processor) — a mismatch fails silently at invocation.

## 2. Job Pool (must exist before the first webhook)

Console -> Job Scheduling -> Job Pool -> New Job Pool
- name: `intake-processor`  (must match `JOB_POOL_NAME`)
- type: Functions · target: `processor` · memory: 256 MB · max concurrent: **5**
  (placeholder — tune against Zoho rate limits; design note §8.2)

## 3. Environment variables

Set per function in the console (see `.env.example` for the full key list):
- **ingest:** `RETELL_WEBHOOK_SECRET`, `JOB_POOL_NAME`, `PROCESSOR_FUNCTION`
- **processor:** `SOURCE`, `DESTINATION`, `ZOHO_*`, `ZOHO_MODULE`, `LOG_LEVEL`

## 4. Deploy

```bash
catalyst deploy
```

## 5. Test on the dev project (design note §7 — deploy-to-dev, not local e2e)

Local unit tests (pure functions, no Catalyst/Zoho):

```bash
cd functions/processor && pip install -r requirements.txt && pip install pytest
cd ../.. && python -m pytest test -q
```

Full stub pipeline on the `voice-intake-dev` project (`SOURCE=stub DESTINATION=stub`):

```bash
# Sign the exact bytes you will send (the 401 gate is real — no bypass):
python test/sign_fixture.py "$RETELL_WEBHOOK_SECRET" test/fixtures/call_analyzed.json

# POST with --data-binary to preserve the signed bytes:
curl -X POST "<deployed-ingest-url>/webhook" \
  -H "Content-Type: application/json" \
  -H "x-retell-signature: <output-of-sign_fixture>" \
  --data-binary @test/fixtures/call_analyzed.json
```

Expect: `200 OK`, an `enqueued` log in ingest, and a `stub_write` log in the processor
job. Flip `DESTINATION=zoho` to validate the COQL idempotency + real module write.

> Note: the Ingest endpoint route (`/webhook` vs `/`) depends on how the Advanced I/O
> function exposes its handler — confirm the deployed URL/route after first deploy.
