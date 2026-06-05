"""Source router — returns the active normalizer based on settings.SOURCE."""
import settings


def get_normalizer():
    if settings.SOURCE == "retell":
        from sources.retell import normalize
    elif settings.SOURCE == "stub":
        from sources.stub import normalize
    # Phase 1: elif settings.SOURCE == "ehr": from sources.ehr import normalize
    # Phase 1: elif settings.SOURCE == "webform": from sources.webform import normalize
    else:
        raise ValueError(f"Unknown source: {settings.SOURCE}")
    return normalize
