"""Retell-specific normalizer (active)."""
from sources._common import normalize_common
from models import IntakeRecord


def normalize(payload: dict) -> IntakeRecord:
    """Extract fields from a Retell call_analyzed payload.
    Raises ValueError if required fields are missing."""
    return normalize_common(payload, "retell", strict=True)
