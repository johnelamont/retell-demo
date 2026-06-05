"""Destination router — returns the active writer based on settings.DESTINATION."""
import settings


def get_writer():
    if settings.DESTINATION == "zoho":
        from destinations.zoho import write
    elif settings.DESTINATION == "stub":
        from destinations.stub import write
    # Phase 1: elif settings.DESTINATION == "ehr": from destinations.ehr import write
    else:
        raise ValueError(f"Unknown destination: {settings.DESTINATION}")
    return write
