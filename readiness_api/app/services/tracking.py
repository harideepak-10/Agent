"""
Courier tracking through AfterShip (https://www.aftership.com). Amazon and Flipkart don't let
outside apps read a buyer's orders, but the courier tracking number on the order (Ekart,
Delhivery, Blue Dart, Amazon Shipping, …) can be tracked. Works for vendor shipments too.

Refresh (button, or automatically every TRACKING_REFRESH_MINUTES) moves the order to
dispatched / delivered when the courier says so.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import PRStatus, PurchaseRequest
from .procurement import FLOW, ProcurementError, update_status

log = logging.getLogger(__name__)

MOVING = {"InTransit", "OutForDelivery", "AvailableForPickup", "AttemptFail"}
LABEL = {"Pending": "Waiting for the courier's first update", "InfoReceived": "Label created, not picked up yet",
         "InTransit": "In transit", "OutForDelivery": "Out for delivery", "AvailableForPickup": "Ready for pickup",
         "AttemptFail": "Delivery attempt failed", "Delivered": "Delivered", "Exception": "Problem with the delivery",
         "Expired": "No updates for a long time"}


class TrackingError(ProcurementError):
    pass


def _client() -> httpx.Client:
    if not settings.aftership_api_key:
        raise TrackingError("Tracking isn't set up: add AFTERSHIP_API_KEY in the API's environment settings.")
    return httpx.Client(base_url=settings.aftership_base, timeout=20,
                        headers={"as-api-key": settings.aftership_api_key, "Content-Type": "application/json"})


def _data(r: httpx.Response) -> dict:
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400:
        msg = (body.get("meta") or {}).get("message") or r.text[:200]
        raise TrackingError(f"Courier tracking: {msg}")
    d = body.get("data") or {}
    return d.get("tracking", d) if isinstance(d, dict) else {}


def _fetch(pr: PurchaseRequest) -> dict:
    with _client() as c:
        if pr.tracking_id:
            return _data(c.get(f"/trackings/{pr.tracking_id}"))
        r = c.post("/trackings", json={"tracking_number": pr.tracking_number, "title": pr.number})
        if r.status_code in (400, 409, 422) and "exist" in r.text.lower():
            found = _data(c.get("/trackings", params={"tracking_numbers": pr.tracking_number}))
            items = found.get("trackings") or []
            if not items:
                raise TrackingError("Courier tracking: number already registered but not found")
            return items[0]
        created = _data(r)
        if created.get("id"):        # read it back so the first refresh already shows the courier's status
            try:
                return _data(c.get(f"/trackings/{created['id']}"))
            except TrackingError:
                pass
        return created


def _eta(t: dict) -> str | None:
    for k in ("courier_estimated_delivery_date", "aftership_estimated_delivery_date"):
        v = t.get(k)
        if isinstance(v, dict):
            v = v.get("estimated_delivery_date") or v.get("estimated_delivery_date_max")
        if v:
            return str(v)[:10]
    v = t.get("expected_delivery")
    return str(v)[:10] if v else None


def refresh(pr: PurchaseRequest) -> PurchaseRequest:
    if not pr.tracking_number:
        raise TrackingError("Add the courier tracking number first (Update delivery).")
    if pr.status not in (PRStatus.confirmed, PRStatus.dispatched, PRStatus.delivered):
        raise TrackingError(f"{pr.number} is {pr.status.value}; nothing to track")
    t = _fetch(pr)
    pr.tracking_id = t.get("id") or pr.tracking_id
    pr.tracking_checked_at = datetime.now(timezone.utc)
    tag = t.get("tag") or "Pending"
    cps = t.get("checkpoints") or []
    last = cps[-1] if cps else {}
    where = ", ".join(x for x in [last.get("city") or last.get("location")] if x)
    status_text = LABEL.get(tag, tag) + (f": {last.get('message')}" if last.get("message") else "") + (f" ({where})" if where else "")
    status_text = status_text[:200]
    courier = t.get("slug")
    eta = _eta(t)
    changed = status_text != pr.tracking_status
    pr.tracking_status = status_text
    if courier and not pr.carrier:
        pr.carrier = courier
    if eta:
        pr.eta = eta
    target = PRStatus.delivered if tag == "Delivered" else PRStatus.dispatched if tag in MOVING else None
    if target and target != pr.status and target in FLOW.get(pr.status, set()):
        update_status(pr, target, "tracking", note=status_text)
    elif changed:
        from .procurement import event
        event(pr, "tracking", "tracking", status_text)
    return pr


def refresh_all(db: Session) -> int:
    """Refresh every open order that has a tracking number. Used by the background job."""
    n = 0
    for pr in db.scalars(select(PurchaseRequest).where(
            PurchaseRequest.status.in_([PRStatus.confirmed, PRStatus.dispatched]),
            PurchaseRequest.tracking_number.is_not(None))):
        try:
            refresh(pr)
            db.commit()
            n += 1
        except Exception as e:      # one bad number mustn't stop the rest
            db.rollback()
            log.warning("tracking %s: %s", pr.number, e)
    return n
