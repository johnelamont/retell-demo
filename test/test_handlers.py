"""Handler tests for the two function entrypoints.

These mock the Catalyst SDK (and use Flask for Ingest) to exercise the real handler
signatures off-platform. They lock regressions that would otherwise only surface on
deploy — e.g. the structlog reserved-key collision on `event=`.

Skipped if Flask isn't installed (it's provided by the Catalyst runtime, not a function
dependency). The two functions both expose a module named `main`, so we load each from
its file path under a distinct module name to avoid the collision.
"""
import hashlib
import hmac
import importlib.util
import json
import os
import sys
import time
import types

import pytest

pytest.importorskip("flask")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INGEST = os.path.join(ROOT, "functions", "ingest")
PROCESSOR = os.path.join(ROOT, "functions", "processor")
FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "synthetic_call.json")
API_KEY = "key_test_webhook_badged"


def _raw():
    with open(FIXTURE, "rb") as f:
        return f.read()


def _sign(body: bytes) -> str:
    """Build a real Retell-format header: v={ts},d={HMAC(api_key, body+ts)}."""
    ts = str(int(time.time() * 1000))
    digest = hmac.new(API_KEY.encode(), body + ts.encode(), hashlib.sha256).hexdigest()
    return f"v={ts},d={digest}"


def _install_fake_sdk(submit_sink=None, init_ok=True):
    fake = types.ModuleType("zcatalyst_sdk")

    class _Job:
        def submit_job(self, meta):
            if submit_sink is not None:
                submit_sink["meta"] = meta
            return {"job_id": "1"}

    class _JS:
        JOB = _Job()

    class _App:
        def job_scheduling(self):
            return _JS()

    def _init():
        if not init_ok:
            raise RuntimeError("no catalyst context")
        return _App()

    fake.initialize = _init
    sys.modules["zcatalyst_sdk"] = fake


def _load(modname, path, extra_path):
    if extra_path not in sys.path:
        sys.path.insert(0, extra_path)
    spec = importlib.util.spec_from_file_location(modname, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── Ingest ───────────────────────────────────────────────────────
def _ingest_handler(submit_sink):
    os.environ["RETELL_API_KEY"] = API_KEY
    os.environ["JOB_POOL_NAME"] = "intake-processor"
    os.environ["PROCESSOR_TARGET"] = "processor"
    _install_fake_sdk(submit_sink=submit_sink)
    mod = _load("ingest_main", os.path.join(INGEST, "main.py"), INGEST)
    return mod.handler


def _request(body: bytes, sig: str):
    from werkzeug.test import EnvironBuilder
    from flask import Request
    env = EnvironBuilder(method="POST", data=body, headers={"x-retell-signature": sig}).get_environ()
    return Request(env)


def test_ingest_invalid_signature_401():
    from flask import Flask
    handler = _ingest_handler({})
    with Flask(__name__).app_context():
        assert handler(_request(_raw(), "bad")).status_code == 401


def test_ingest_wrong_event_200_no_enqueue():
    from flask import Flask
    sink = {}
    handler = _ingest_handler(sink)
    body = json.dumps({"event": "call_started", "call": {"call_id": "x"}}).encode()
    with Flask(__name__).app_context():
        assert handler(_request(body, _sign(body))).status_code == 200
    assert sink == {}  # nothing enqueued


def test_ingest_valid_enqueues_wellformed_job_meta():
    from flask import Flask
    sink = {}
    handler = _ingest_handler(sink)
    raw = _raw()
    with Flask(__name__).app_context():
        assert handler(_request(raw, _sign(raw))).status_code == 200
    meta = sink["meta"]
    assert meta["job_name"].startswith("intake_")
    assert 1 <= len(meta["job_name"]) <= 20                       # length rule
    assert all(c.isalnum() or c == "_" for c in meta["job_name"])  # charset rule
    assert meta["jobpool_name"] == "intake-processor"
    assert meta["target_type"] == "Function"

    payload_str = meta["params"]["payload"]
    assert len(payload_str) < 5000                                # Catalyst param limit
    slim = json.loads(payload_str)
    assert slim["event"] == "call_analyzed"
    assert slim["call"]["call_id"] == "call_synthetic_0001"       # kept
    assert "to_number" not in slim["call"]                        # bulk dropped
    assert "user_sentiment" not in slim["call"]["call_analysis"]  # bulk dropped


# ── Processor ────────────────────────────────────────────────────
class _FakeJobRequest:
    def __init__(self, params):
        self._params = params

    def get_job_param(self, key):
        return self._params.get(key)


class _FakeContext:
    def __init__(self):
        self.result = None

    def close_with_success(self):
        self.result = "success"

    def close_with_failure(self):
        self.result = "failure"


def _processor_handler():
    os.environ["SOURCE"] = "stub"
    os.environ["DESTINATION"] = "stub"
    _install_fake_sdk(init_ok=False)  # off-platform: init fails -> log-fallback path
    mod = _load("processor_main", os.path.join(PROCESSOR, "main.py"), PROCESSOR)
    return mod.handler


def test_processor_happy_path_closes_success():
    handler = _processor_handler()
    ctx = _FakeContext()
    handler(_FakeJobRequest({"payload": _raw().decode()}), ctx)
    assert ctx.result == "success"


def test_processor_missing_param_closes_success_no_retry():
    handler = _processor_handler()
    ctx = _FakeContext()
    handler(_FakeJobRequest({}), ctx)  # no payload -> un-actionable, don't retry
    assert ctx.result == "success"
