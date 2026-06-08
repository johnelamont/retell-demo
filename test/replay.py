"""One-shot replay: unwrap -> sign -> POST a call_analyzed payload to the ingest URL.

Does the whole thing atomically over the SAME bytes, so there's no edit-between-sign-and-send
window and no PowerShell curl quoting. Auto-unwraps a double-wrapped {"event": {...}} body.
Stdlib only (no pip installs needed).

    python test/replay.py <retell_api_key> <ingest_url> [payload.json]

Example:
    python test/replay.py "key_abc123" "https://your-ingest-url"
"""
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request


def main():
    if len(sys.argv) < 3:
        print("usage: python test/replay.py <retell_api_key> <ingest_url> [payload.json]")
        raise SystemExit(2)

    api_key = sys.argv[1]
    url = sys.argv[2]
    path = sys.argv[3] if len(sys.argv) > 3 else "test/fixtures/call_analyzed.json"

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    # Auto-unwrap: real Retell sends {event: "call_analyzed", call: {...}}. If the file is
    # double-wrapped as {"event": {...real...}}, pull the inner object out.
    if isinstance(data.get("event"), dict) and "call" in data["event"]:
        data = data["event"]

    if data.get("event") != "call_analyzed":
        print(f"WARNING: top-level event is {data.get('event')!r}, not 'call_analyzed' "
              f"-> ingest will ignore it.")

    # Canonical bytes we both sign and send (so the signature always matches).
    body = json.dumps(data).encode("utf-8")
    ts = str(int(time.time() * 1000))
    digest = hmac.new(api_key.encode(), body + ts.encode(), hashlib.sha256).hexdigest()
    signature = f"v={ts},d={digest}"

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "x-retell-signature": signature},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            print("HTTP", resp.status)
            print(resp.read().decode())
    except urllib.error.HTTPError as exc:
        print("HTTP", exc.code)
        print(exc.read().decode())


if __name__ == "__main__":
    main()
