"""Dev helper: compute the x-retell-signature header for a fixture.

The signature gate is real (no bypass), so to POST a fixture to the dev project you need
a valid HMAC. Sign the EXACT bytes you will send, and POST with `curl --data-binary @file`
(not `-d`, which can mangle whitespace and break the signature).

    python test/sign_fixture.py <webhook_secret> [path/to/fixture.json]
"""
import hashlib
import hmac
import sys


def main():
    if len(sys.argv) < 2:
        print("usage: python test/sign_fixture.py <webhook_secret> [fixture.json]")
        raise SystemExit(2)

    secret = sys.argv[1]
    path = sys.argv[2] if len(sys.argv) > 2 else "test/fixtures/call_analyzed.json"
    with open(path, "rb") as f:
        raw = f.read()

    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    print(sig)


if __name__ == "__main__":
    main()
