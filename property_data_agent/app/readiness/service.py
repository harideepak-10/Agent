"""
Readiness agent: finds what a property is missing, orders it, tracks delivery,
and confirms installation before the property can be listed.

Property stages (first unfinished step is the current stage):
  collecting_details → needs_order → awaiting_approval → in_transit
  → awaiting_install → ready_to_list → listed
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from ..agent import PropertyDataCollectionAgent
from ..config import settings
from ..models import SessionStatus
from ..store import SessionStore
from .checklist import CATALOG, INSTALL_UPDATES, ITEM_BY_KEY
from .suppliers import get_supplier

OPEN_SHIPPING = ("approved", "placed", "shipped", "out_for_delivery")
ACTIVE = ("awaiting_approval",) + OPEN_SHIPPING + ("delivered",)

STAGE_LABELS = {
    "collecting_details": "Collecting details",
    "needs_order": "Supplies needed",
    "awaiting_approval": "Order awaiting approval",
    "in_transit": "Supplies on the way",
    "awaiting_install": "Delivered — install pending",
    "ready_to_list": "Ready to list",
    "listed": "Listed",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ReadinessService:
    def __init__(self, store: SessionStore, agent: PropertyDataCollectionAgent):
        self.store = store
        self.agent = agent

    # ------------------------------------------------------------ assessment

    def _flat(self, session_id: str) -> dict:
        s = self.agent._get(session_id)
        return {k: v.value for k, v in s.data.items() if not k.startswith("_")}

    def _on_order(self, orders: list[dict]) -> dict[str, dict[str, int]]:
        """item_key -> {status: qty} for orders that are still in progress."""
        out: dict[str, dict[str, int]] = {}
        for o in orders:
            if o["status"] not in ACTIVE:
                continue
            for line in o["lines"]:
                bucket = out.setdefault(line["item_key"], {})
                bucket[o["status"]] = bucket.get(o["status"], 0) + line["qty"]
        return out

    def assess(self, session_id: str) -> list[dict]:
        data = self._flat(session_id)
        on_order = self._on_order(self.store.list_orders(session_id))
        items = []
        for it in CATALOG:
            need, have = it.need(data), it.have(data)
            ordered = on_order.get(it.key, {})
            ordered_qty = sum(ordered.values())
            if need is None or have is None:
                status, missing = "waiting_for_owner", None
            else:
                missing = max(0, need - have)
                if missing == 0:
                    status = "ok"
                elif ordered_qty >= missing:
                    # most behind status wins, so the card reflects what's still pending
                    for st in ("awaiting_approval", "approved", "placed", "shipped", "out_for_delivery", "delivered"):
                        if st in ordered:
                            status = st
                            break
                else:
                    status = "missing"
            if need == 0 and status == "ok":
                status = "not_needed"
            items.append({
                "key": it.key, "name": it.name, "category": it.category, "why": it.why,
                "need": need, "have": have, "missing": missing, "on_order": ordered_qty,
                "unit_price": it.unit_price, "status": status,
            })
        return items

    # ------------------------------------------------------------ orders

    def create_order(self, session_id: str, created_by: str = "agent") -> dict:
        lines = []
        for item in self.assess(session_id):
            if item["status"] != "missing":
                continue
            qty = item["missing"] - item["on_order"]
            if qty <= 0:
                continue
            spec = ITEM_BY_KEY[item["key"]]
            lines.append({"item_key": spec.key, "name": spec.name, "sku": spec.sku, "qty": qty,
                          "unit_price": spec.unit_price, "line_total": qty * spec.unit_price})
        if not lines:
            raise ValueError("Nothing to order — every known item is in place or already ordered.")

        session = self.agent._get(session_id)
        flat = self._flat(session_id)
        address = ", ".join(str(flat[k]) for k in ("street", "unit", "city", "state", "postal_code", "country")
                            if flat.get(k))
        order = {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "property_id": session.property_id,
            "deliver_to": address or None,
            "contact": flat.get("owner_phone"),
            "lines": lines,
            "total": sum(l["line_total"] for l in lines),
            "currency": settings.currency,
            "supplier": settings.supplier,
            "status": "awaiting_approval",
            "created_by": created_by,
            "events": [{"status": "awaiting_approval", "at": _now(), "detail": f"Order drafted by {created_by}"}],
            "placed_at": None,
            "carrier": None, "tracking_number": None, "supplier_order_id": None, "note": None,
        }
        self.store.save_order(order)
        if settings.auto_approve_limit > 0 and order["total"] <= settings.auto_approve_limit:
            order = self.approve(order["id"], approved_by="auto (under limit)")
        return order

    def auto_draft(self, session_id: str) -> Optional[dict]:
        """Called after the owner answers: draft an order if something is missing."""
        if not settings.auto_create_orders:
            return None
        if any(o["status"] == "awaiting_approval" for o in self.store.list_orders(session_id)):
            return None   # one pending draft at a time; the team can add more later
        try:
            return self.create_order(session_id, created_by="agent")
        except ValueError:
            return None

    def _get_order(self, order_id: str) -> dict:
        o = self.store.get_order(order_id)
        if not o:
            raise KeyError(f"Order {order_id} not found")
        return o

    def _event(self, o: dict, status: str, detail: str) -> None:
        o["status"] = status
        o["events"].append({"status": status, "at": _now(), "detail": detail})

    def approve(self, order_id: str, approved_by: str = "team") -> dict:
        o = self._get_order(order_id)
        if o["status"] != "awaiting_approval":
            raise ValueError(f"Order is {o['status']}, not awaiting approval")
        supplier = get_supplier(o["supplier"])
        placed = supplier.place(o)
        o.update({k: placed.get(k) for k in ("supplier_order_id", "carrier", "tracking_number", "note")})
        o["approved_by"] = approved_by
        if supplier.name == "manual":
            self._event(o, "approved", f"Approved by {approved_by} — place it with your supplier")
        else:
            o["placed_at"] = _now()
            self._event(o, "placed", f"Approved by {approved_by} and sent to supplier")
        return self.store.save_order(o)

    def cancel(self, order_id: str) -> dict:
        o = self._get_order(order_id)
        if o["status"] not in ("awaiting_approval", "approved"):
            raise ValueError("Only orders that haven't been placed can be cancelled here")
        self._event(o, "cancelled", "Cancelled")
        return self.store.save_order(o)

    def refresh(self, order_id: str) -> dict:
        o = self._get_order(order_id)
        if o["status"] not in ("placed", "shipped", "out_for_delivery"):
            return o
        result = get_supplier(o["supplier"]).track(o)
        if result and result["status"] != o["status"]:
            known = {(e["status"]) for e in o["events"]}
            for e in result["events"]:
                if e["status"] not in known:
                    o["events"].append(e)
            o["status"] = result["status"]
            self.store.save_order(o)
        return o

    def update_tracking(self, order_id: str, status: Optional[str] = None, carrier: Optional[str] = None,
                        tracking_number: Optional[str] = None, detail: Optional[str] = None) -> dict:
        """For manual / webhook suppliers: the team or the supplier reports progress."""
        o = self._get_order(order_id)
        if o["status"] in ("cancelled", "installed"):
            raise ValueError(f"Order is already {o['status']}")
        if carrier:
            o["carrier"] = carrier
        if tracking_number:
            o["tracking_number"] = tracking_number
        if status:
            if status not in ("placed", "shipped", "out_for_delivery", "delivered"):
                raise ValueError("status must be placed, shipped, out_for_delivery or delivered")
            if not o.get("placed_at"):
                o["placed_at"] = _now()
            self._event(o, status, detail or status.replace("_", " ").capitalize())
        return self.store.save_order(o)

    def mark_installed(self, order_id: str) -> dict:
        o = self._get_order(order_id)
        if o["status"] != "delivered":
            raise ValueError("Mark the order delivered before confirming it's installed")
        data = self._flat(o["session_id"])
        updates: dict = {}
        for line in o["lines"]:
            fn = INSTALL_UPDATES.get(line["item_key"])
            if fn:
                updates.update(fn({**data, **updates}, line["qty"]))
        if updates:
            self.agent.ops_update(o["session_id"], updates, overwrite=True)
        self._event(o, "installed", "Items set up at the property")
        return self.store.save_order(o)

    def orders(self, session_id: str, refresh: bool = True) -> list[dict]:
        orders = self.store.list_orders(session_id)
        if refresh:
            orders = [self.refresh(o["id"]) for o in orders]
        return orders

    # ------------------------------------------------------------ overall stage

    def overview(self, session_id: str) -> dict:
        orders = self.orders(session_id)
        items = self.assess(session_id)
        status = self.agent.status(session_id)
        session = self.agent._get(session_id)

        details_done = status.status != SessionStatus.COLLECTING
        statuses = {o["status"] for o in orders}
        steps = [
            ("collecting_details", "Owner details", details_done),
            ("needs_order", "Order missing items",
             not any(i["status"] in ("missing", "waiting_for_owner") for i in items)),
            ("awaiting_approval", "Approve order", "awaiting_approval" not in statuses),
            ("in_transit", "Delivery", not (statuses & set(OPEN_SHIPPING))),
            ("awaiting_install", "Install at property", "delivered" not in statuses),
        ]
        current = next((key for key, _, done in steps if not done), None)
        if current is None:
            current = "listed" if session.status == SessionStatus.APPROVED else "ready_to_list"

        open_value = sum(o["total"] for o in orders if o["status"] in ACTIVE)
        return {
            "session_id": session_id,
            "property_id": session.property_id,
            "stage": current,
            "stage_label": STAGE_LABELS[current],
            "steps": [{"key": k, "label": label, "done": done} for k, label, done in steps],
            "details_percent": status.percent_complete,
            "items": items,
            "orders": orders,
            "open_order_value": open_value,
            "currency": settings.currency,
            "supplier": settings.supplier,
        }
