"""Unit tests — the pure-function surface that runs locally without Catalyst/Zoho.

Covers normalization, status derivation, the missing-required-field path, and the Zoho
field mapping. The Ingest->Pool->Processor seam is validated on the dev project
(design note §7), not here.
"""
import json
import os

import pytest

from models import derive_status, IntakeRecord
from mapper import map_to_zoho
from sources.retell import normalize as retell_normalize
from sources.stub import normalize as stub_normalize

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "call_analyzed.json")


def load():
    with open(FIXTURE) as f:
        return json.load(f)


# ── derive_status ────────────────────────────────────────────────
def test_status_clean():
    assert derive_status(True, "user_hangup") == "Clean"


def test_status_transferred():
    assert derive_status(False, "transfer_bridged") == "Transferred"


def test_status_voicemail():
    assert derive_status(True, "voicemail") == "Voicemail"
    assert derive_status(False, "transfer_cancelled") == "Voicemail"


def test_status_unexpected_defaults_clean():
    assert derive_status(False, "asteroid_strike") == "Clean"


# ── retell normalize ─────────────────────────────────────────────
def test_retell_normalize_happy():
    rec = retell_normalize(load())
    assert rec.call_id == "call_synthetic_0001"
    assert rec.name == "Jane Testpatient"
    assert rec.email == "jane.test@example.com"
    assert rec.date_of_birth == "January 1, 1980"
    assert rec.phone == "+15550000001"
    assert rec.duration_seconds == 180
    assert rec.call_successful is True
    assert rec.status == "Clean"
    assert rec.source == "retell"
    assert rec.raw_call_id == rec.call_id


def test_retell_normalize_missing_call_id_raises():
    payload = load()
    del payload["call"]["call_id"]
    with pytest.raises(ValueError):
        retell_normalize(payload)


def test_retell_normalize_missing_email_raises():
    payload = load()
    del payload["call"]["call_analysis"]["custom_analysis_data"]["email"]
    with pytest.raises(ValueError):
        retell_normalize(payload)


# ── stub normalize (lenient) ─────────────────────────────────────
def test_stub_normalize_is_lenient():
    payload = load()
    del payload["call"]["call_analysis"]["custom_analysis_data"]["email"]
    rec = stub_normalize(payload)  # must not raise
    assert rec.source == "stub"
    assert rec.email is None
    assert rec.call_id == "call_synthetic_0001"


# ── mapper ───────────────────────────────────────────────────────
def test_mapper_uses_call_id_as_name_and_keeps_fields():
    z = map_to_zoho(retell_normalize(load()))
    assert z["Name"] == "call_synthetic_0001"        # call_id is the identity field
    assert z["Caller_Name"] == "Jane Testpatient"    # caller name in custom field
    assert "Call_ID" not in z                         # no separate Call_ID field
    assert z["Status"] == "Clean"
    assert z["Duration_Seconds"] == 180
    assert z["Call_Successful"] is True
    assert z["Call_Timestamp"].startswith("1980-01-01")


def test_mapper_drops_none_values():
    rec = IntakeRecord(call_id="x", status="Needs Review", source="stub", raw_call_id="x")
    z = map_to_zoho(rec)
    assert z["Name"] == "x"
    assert z["Status"] == "Needs Review"
    assert "Caller_Name" not in z
    assert "Email" not in z
    assert "Phone" not in z
    assert "Call_Timestamp" not in z
