"""Zoho OAuth token cache + a small COQL helper.

Server-to-server (self-client) OAuth: refresh-token grant, cached in-memory with a
60s safety margin before expiry. Shared by the COQL idempotency check and the Zoho
destination writer so they don't each re-refresh.
"""
import time

import requests
import structlog

import settings

log = structlog.get_logger()

_token_cache = {"access_token": None, "expires_at": 0}


def get_access_token() -> str:
    now = time.time()
    if _token_cache["access_token"] and now < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]

    resp = requests.post(
        f"{settings.ZOHO_ACCOUNTS_URL}/oauth/v2/token",
        params={
            "refresh_token": settings.ZOHO_REFRESH_TOKEN,
            "client_id": settings.ZOHO_CLIENT_ID,
            "client_secret": settings.ZOHO_CLIENT_SECRET,
            "grant_type": "refresh_token",
        },
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    if "access_token" not in data:
        raise RuntimeError(f"token refresh failed: {data}")

    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"] = time.time() + int(data.get("expires_in", 3600))
    return _token_cache["access_token"]


def coql_query(query: str) -> list:
    """Run a COQL select_query. Returns the data rows ([] when none)."""
    token = get_access_token()
    resp = requests.post(
        f"{settings.ZOHO_BASE_URL}/crm/v3/coql",
        headers={"Authorization": f"Zoho-oauthtoken {token}"},
        json={"select_query": query},
        timeout=15,
    )
    if resp.status_code == 204:  # Zoho returns 204 (no content) for an empty result
        return []
    if resp.status_code >= 400:
        # Surface Zoho's error body (code: INVALID_TOKEN / OAUTH_SCOPE_MISMATCH / ...).
        raise RuntimeError(f"COQL {resp.status_code}: {resp.text}")
    return resp.json().get("data", [])
