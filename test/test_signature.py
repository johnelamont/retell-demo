"""Unit tests for the Retell signature verifier.

Cross-checked against the official retell-sdk during development; these lock the scheme:
header `v={ts},d={HMAC-SHA256(raw_body + ts, api_key)}`, replay window, raw-body binding.
"""
import hashlib
import hmac
import importlib.util
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_KEY = "key_test_webhook_badged"
BODY = b'{"event":"call_analyzed","call":{"call_id":"call_x"}}'


def _load_verify():
    path = os.path.join(ROOT, "functions", "ingest", "webhook_retell.py")
    spec = importlib.util.spec_from_file_location("webhook_retell", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.verify_signature


verify_signature = _load_verify()


def _header(body=BODY, key=API_KEY, ts=None):
    ts = ts if ts is not None else str(int(time.time() * 1000))
    digest = hmac.new(key.encode(), body + ts.encode(), hashlib.sha256).hexdigest()
    return f"v={ts},d={digest}"


def test_valid_signature():
    assert verify_signature(BODY, _header(), API_KEY) is True


def test_tampered_body_rejected():
    assert verify_signature(BODY + b" ", _header(), API_KEY) is False


def test_wrong_api_key_rejected():
    assert verify_signature(BODY, _header(), "key_wrong") is False


def test_bare_digest_without_header_format_rejected():
    bare = hmac.new(API_KEY.encode(), BODY, hashlib.sha256).hexdigest()
    assert verify_signature(BODY, bare, API_KEY) is False


def test_empty_inputs_rejected():
    assert verify_signature(BODY, "", API_KEY) is False
    assert verify_signature(BODY, _header(), "") is False


def test_stale_timestamp_rejected_by_replay_window():
    old_ts = str(int(time.time() * 1000) - 10 * 60 * 1000)  # 10 min ago
    assert verify_signature(BODY, _header(ts=old_ts), API_KEY) is False


def test_replay_window_disabled_allows_old_timestamp():
    old_ts = str(int(time.time() * 1000) - 10 * 60 * 1000)
    assert verify_signature(BODY, _header(ts=old_ts), API_KEY, max_age_ms=0) is True
