"""
Online store connector.

RestStore talks to any store / supplier API that offers these two calls
(adapt `place_order` / `get_order` for a specific provider):

  POST {STORE_API_BASE}/orders
       {"reference": "PR-2026-0007",
        "items": [{"sku": "SAF-SMOKE-01", "name": "Smoke detector", "qty": 4}],
        "shipping": {"name": ..., "phone": ..., "address": ...}}
    →  {"id": "<store order id>", "status": "confirmed", "total": 4800, ...}

  GET  {STORE_API_BASE}/orders/{id}
    →  {"status": "confirmed|dispatched|shipped|out_for_delivery|delivered|cancelled",
        "carrier": ..., "tracking_number": ..., "tracking_url": ..., "eta": ...}

Stores can also push updates to POST /webhooks/store (header X-Webhook-Secret).
"""
from __future__ import annotations

from typing import Optional, Protocol

import httpx

from ..config import settings


class StoreError(RuntimeError):
    pass


class Store(Protocol):
    def place_order(self, reference: str, items: list[dict], shipping: dict) -> dict: ...
    def get_order(self, external_id: str) -> dict: ...


class RestStore:
    def __init__(self, base: str, api_key: str):
        if not base:
            raise StoreError("Online store is not configured (STORE_API_BASE)")
        self.base = base
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def _req(self, method: str, path: str, **kw) -> dict:
        try:
            r = httpx.request(method, self.base + path, headers=self.headers, timeout=30, **kw)
        except httpx.HTTPError as exc:
            raise StoreError(f"Store unreachable: {exc}") from exc
        if r.status_code >= 300:
            raise StoreError(f"Store error {r.status_code}: {r.text[:300]}")
        return r.json()

    def place_order(self, reference: str, items: list[dict], shipping: dict) -> dict:
        return self._req("POST", "/orders", json={"reference": reference, "items": items, "shipping": shipping})

    def get_order(self, external_id: str) -> dict:
        return self._req("GET", f"/orders/{external_id}")


_override: Optional[Store] = None   # tests / custom providers


def set_store(store: Optional[Store]) -> None:
    global _override
    _override = store


def get_store() -> Store:
    return _override or RestStore(settings.store_api_base, settings.store_api_key)


# store status words → our statuses
STATUS_MAP = {
    "confirmed": "confirmed", "accepted": "confirmed", "processing": "confirmed", "placed": "confirmed",
    "dispatched": "dispatched", "shipped": "dispatched", "in_transit": "dispatched", "out_for_delivery": "dispatched",
    "delivered": "delivered",
    "cancelled": "cancelled", "canceled": "cancelled",
}
