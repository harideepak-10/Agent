"""Small Guesty Open API client used by the Listing Builder.

Tokens are cached in process memory and refreshed before expiry. This follows
Guesty's OAuth client-credentials flow and deliberately creates listings as
unlisted; the separate go-live action is explicit.
"""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..config import settings

_TOKEN: str | None = None
_TOKEN_EXPIRES_AT = 0.0


class GuestyError(RuntimeError):
    pass


def configured() -> bool:
    return bool(settings.guesty_client_id and settings.guesty_client_secret)


def _oauth_url() -> str:
    parts = urlsplit(settings.guesty_api_base)
    return f"{parts.scheme}://{parts.netloc}/oauth2/token"


def _token(force: bool = False) -> str:
    global _TOKEN, _TOKEN_EXPIRES_AT
    if not configured():
        raise GuestyError("Guesty is not configured. Add GUESTY_CLIENT_ID and GUESTY_CLIENT_SECRET.")
    if _TOKEN and not force and time.time() < _TOKEN_EXPIRES_AT - 300:
        return _TOKEN
    try:
        response = httpx.post(
            _oauth_url(),
            data={
                "grant_type": "client_credentials",
                "scope": "open-api",
                "client_id": settings.guesty_client_id,
                "client_secret": settings.guesty_client_secret,
            },
            headers={"Accept": "application/json"},
            timeout=25,
        )
        response.raise_for_status()
        data = response.json()
        token = data.get("access_token")
        if not token:
            raise GuestyError("Guesty authentication response did not include an access token.")
        _TOKEN = token
        _TOKEN_EXPIRES_AT = time.time() + int(data.get("expires_in", 86400))
        return token
    except GuestyError:
        raise
    except httpx.HTTPError as exc:
        raise GuestyError(f"Guesty authentication failed: {exc}") from exc


def _request(method: str, path: str, *, json: dict | None = None) -> dict[str, Any]:
    url = f"{settings.guesty_api_base}/{path.lstrip('/')}"
    for attempt in range(2):
        token = _token(force=bool(attempt))
        try:
            response = httpx.request(
                method,
                url,
                json=json,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=40,
            )
            if response.status_code in (401, 403) and attempt == 0:
                continue
            response.raise_for_status()
            return response.json() if response.content else {}
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:600]
            raise GuestyError(f"Guesty returned HTTP {exc.response.status_code}: {detail}") from exc
        except httpx.HTTPError as exc:
            raise GuestyError(f"Could not reach Guesty: {exc}") from exc
    raise GuestyError("Guesty authorization failed. Check the API credentials and account permissions.")


def create_listing(payload: dict) -> dict[str, Any]:
    return _request("POST", "/listings", json=payload)


def update_listing(listing_id: str, payload: dict) -> dict[str, Any]:
    return _request("PUT", f"/listings/{listing_id}", json=payload)


def set_listed(listing_id: str, listed: bool) -> dict[str, Any]:
    return _request("PUT", f"/listings/{listing_id}", json={"isListed": listed})
