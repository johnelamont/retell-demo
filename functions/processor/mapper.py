"""Map a normalized IntakeRecord -> Zoho CRM Intake_Calls API payload.

Field mapping per spec / design note §Zoho. None values are dropped so Zoho does not
reject typed fields (Email, Phone, Date/Time, Integer, Checkbox) with explicit nulls.
`reviewer` is always None at intake and is intentionally never sent.

Note: Zoho's record-identity field API name is always `Name`. We use call_id as that
identity (it is the dedup key and is the field enforced unique on the module). The
caller's actual name goes to the custom `Caller_Name` field.
"""
from models import IntakeRecord


def map_to_zoho(record: IntakeRecord) -> dict:
    data = {
        "Name": record.call_id,                       # record identity + unique dedup key
        "Caller_Name": record.name,                   # caller's actual name (custom field)
        "Email": record.email,
        "Date_of_Birth": record.date_of_birth,        # string in Phase 0
        "Phone": record.phone,
        "Duration_Seconds": record.duration_seconds,
        "Call_Successful": record.call_successful,
        "Disconnection_Reason": record.disconnection_reason,
        "Call_Summary": record.call_summary,
        "Status": record.status,
    }
    if record.call_timestamp is not None:
        # Zoho Date/Time wants ISO 8601 with offset and NO microseconds.
        data["Call_Timestamp"] = record.call_timestamp.replace(microsecond=0).isoformat()

    return {k: v for k, v in data.items() if v is not None}
