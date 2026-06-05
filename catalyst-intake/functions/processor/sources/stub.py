"""Stub source — accepts the same synthetic JSON shape, lenient for local/dev testing."""
from sources._common import normalize_common
from models import IntakeRecord


def normalize(payload: dict) -> IntakeRecord:
    """Accepts the same synthetic shape as retell, without requiring every field.
    Used for testing without a live Retell call."""
    return normalize_common(payload, "stub", strict=False)
