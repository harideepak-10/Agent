"""
Supplier adapters: how an approved order is placed and how its shipment is tracked.

  demo     – no real order. Simulates placed → shipped → out for delivery → delivered,
             so the full flow can be shown to clients. Clearly labelled as demo.
  webhook  – POSTs the approved order to SUPPLIER_WEBHOOK_URL (your supplier's API,
             or an n8n / Zapier / Make flow that places it). Tracking updates come
             back through POST /orders/{id}/tracking.
  manual   – your team places the order themselves and enters the tracking number.

Add a real supplier (Amazon Business, a local vendor API, …) by implementing Supplier.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Optional, Protocol

import httpx

from ..config import settings

STAGES = ("placed", "shipped", "out_for_delivery", "delivered")


class PlacedOrder(dict):
    """supplier_order_id, carrier, tracking_number, eta, note"""


class Supplier(Protocol):
    name: str
    def place(self, order: dict) -> PlacedOrder: ...
    def track(self, order: dict) -> Optional[dict]: ...   # {"status":..., "events":[...]} or None


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DemoSupplier:
    name = "demo"

    def place(self, order: dict) -> PlacedOrder:
        h = hashlib.sha1(order["id"].encode()).hexdigest()[:8].upper()
        return PlacedOrder(
            supplier_order_id=f"DEMO-{h}",
            carrier="Demo Courier",
            tracking_number=f"DC{int(h, 16) % 10**10:010d}",
            eta=None,
            note="Demo supplier — no real order was placed.",
        )

    def track(self, order: dict) -> Optional[dict]:
        placed_at = datetime.fromisoformat(order["placed_at"])
        step = max(settings.demo_shipping_step_seconds, 1e-6)
        elapsed = (_now() - placed_at).total_seconds()
        reached = min(len(STAGES) - 1, int(elapsed // step))
        events = []
        for i in range(reached + 1):
            at = placed_at.timestamp() + i * step
            events.append({
                "status": STAGES[i],
                "at": datetime.fromtimestamp(at, timezone.utc).isoformat(),
                "detail": {
                    "placed": "Order received by supplier",
                    "shipped": "Packed and handed to courier",
                    "out_for_delivery": "Out for delivery to the property",
                    "delivered": "Delivered at the property",
                }[STAGES[i]],
            })
        return {"status": STAGES[reached], "events": events}


class WebhookSupplier:
    name = "webhook"

    def place(self, order: dict) -> PlacedOrder:
        if not settings.supplier_webhook_url:
            raise RuntimeError("SUPPLIER_WEBHOOK_URL is not set")
        resp = httpx.post(settings.supplier_webhook_url, json=order, timeout=20)
        resp.raise_for_status()
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        return PlacedOrder(
            supplier_order_id=body.get("supplier_order_id") or body.get("id"),
            carrier=body.get("carrier"),
            tracking_number=body.get("tracking_number"),
            eta=body.get("eta"),
            note="Sent to supplier webhook.",
        )

    def track(self, order: dict) -> Optional[dict]:
        return None   # updates arrive via POST /orders/{id}/tracking


class ManualSupplier:
    name = "manual"

    def place(self, order: dict) -> PlacedOrder:
        return PlacedOrder(supplier_order_id=None, carrier=None, tracking_number=None, eta=None,
                           note="Place this order with your supplier, then add the tracking number.")

    def track(self, order: dict) -> Optional[dict]:
        return None


def get_supplier(name: Optional[str] = None) -> Supplier:
    name = (name or settings.supplier).lower()
    return {"demo": DemoSupplier, "webhook": WebhookSupplier, "manual": ManualSupplier}[name]()
