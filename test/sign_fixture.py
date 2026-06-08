"""Dev helper: compute a valid X-Retell-Signature header for a fixture.

Retell format: v={timestamp_ms},d={HMAC-SHA256(raw_body + timestamp, api_key)}.
The signature gate is real (no bypass), so sign the EXACT bytes you will send and POST
with `curl --data-binary @file` (not `-d`, which can mangle whitespace).

    python test/sign_fixture.py <retell_api_key> [path/to/fixture.json]

Prints the full header value, e.g.:  v=1733700000000,d=ab12...
Note: the timestamp is stamped now, so use it promptly (5-min replay window), or set
RETELL_VERIFY_MAX_AGE_MS=0 on the ingest function to disable the window for testing.
"""
import hashlib
import hmac
import sys
import time


def main():
    if len(sys.argv) < 2:
        print("usage: python test/sign_fixture.py <retell_api_key> [fixture.json]")
        raise SystemExit(2)

    api_key = sys.argv[1]
    path = sys.argv[2] if len(sys.argv) > 2 else "test/fixtures/call_analyzed.json"
    with open(path, "rb") as f:
        raw = f.read()

    ts = str(int(time.time() * 1000))
    digest = hmac.new(api_key.encode(), raw + ts.encode(), hashlib.sha256).hexdigest()
    print(f"v={ts},d={digest}")


if __name__ == "__main__":
    main()
