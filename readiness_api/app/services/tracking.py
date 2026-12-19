"""
Courier tracking through AfterShip (https://www.aftership.com). Amazon, Walmart, Flipkart and the other shops
don't let outside apps read a buyer's orders, but the courier tracking number on the order (Canada Post, UPS,
FedEx, Royal Mail, Delhivery, Amazon Shipping, …) can be tracked. Works for vendor shipments too.

Two levels:
- The order's own tracking number (older, still works): one number per order.
- Shipments: an order can arrive in several packages. Each shipment has its own tracking number and the items
  and quantities inside it. The order becomes "delivered" only when every package has arrived and together they
  cover everything ordered. When the package is opened, `receive()` records what was actually counted, so short
  or missing items are visible.

Refresh (button, automatically every TRACKING_REFRESH_MINUTES, or pushed by AfterShip to /webhooks/tracking)
moves shipments and the order to dispatched / delivered when the courier says so.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import AgentSetting, PRStatus, PurchaseLine, PurchaseRequest, Shipment, ShipmentLine
from .procurement import FLOW, ProcurementError, event, update_status

log = logging.getLogger(__name__)

MOVING = {"InTransit", "OutForDelivery", "AvailableForPickup", "AttemptFail"}
LABEL = {"Pending": "Waiting for the courier's first update", "InfoReceived": "Label created, not picked up yet",
         "InTransit": "In transit", "OutForDelivery": "Out for delivery", "AvailableForPickup": "Ready for pickup",
         "AttemptFail": "Delivery attempt failed", "Delivered": "Delivered", "Exception": "Problem with the delivery",
         "Expired": "No updates for a long time"}


class TrackingError(ProcurementError):
    pass


TRACKING_AGENT_KEY = "product_tracking"

def agent_enabled(db: Session) -> bool:
    """Read the persisted global tracking-agent switch; default preserves current behaviour."""
    setting = db.get(AgentSetting, TRACKING_AGENT_KEY)
    return setting.enabled if setting is not None else True

def set_agent_enabled(db: Session, enabled: bool) -> bool:
    setting = db.get(AgentSetting, TRACKING_AGENT_KEY)
    if setting is None:
        setting = AgentSetting(key=TRACKING_AGENT_KEY, enabled=bool(enabled))
        db.add(setting)
    else:
        setting.enabled = bool(enabled)
    db.flush()
    return bool(setting.enabled)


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
    return _fetch_ref(pr.tracking_id, pr.tracking_number, pr.number)


def _fetch_ref(tracking_id: str | None, tracking_number: str | None, title: str) -> dict:
    """Read a tracking from AfterShip, registering the number first if AfterShip doesn't know it yet."""
    with _client() as c:
        if tracking_id:
            return _data(c.get(f"/trackings/{tracking_id}"))
        r = c.post("/trackings", json={"tracking_number": tracking_number, "title": title})
        if r.status_code in (400, 409, 422) and "exist" in r.text.lower():
            found = _data(c.get("/trackings", params={"tracking_numbers": tracking_number}))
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
    _apply_request(pr, _fetch(pr))
    return pr


def _summary(t: dict) -> dict:
    """What a tracking says, in our words: the tag, a status line, the courier and the estimated date."""
    tag = t.get("tag") or "Pending"
    cps = t.get("checkpoints") or []
    last = cps[-1] if cps else {}
    where = ", ".join(x for x in [last.get("city") or last.get("location")] if x)
    text = LABEL.get(tag, tag) + (f": {last.get('message')}" if last.get("message") else "") + (f" ({where})" if where else "")
    return {"tag": tag, "text": text[:200], "courier": t.get("slug"), "eta": _eta(t), "id": t.get("id")}


def _apply_request(pr: PurchaseRequest, t: dict) -> PurchaseRequest:
    """Apply a tracking to the order's own tracking number."""
    sm = _summary(t)
    pr.tracking_id = sm["id"] or pr.tracking_id
    pr.tracking_checked_at = datetime.now(timezone.utc)
    tag, status_text, courier, eta = sm["tag"], sm["text"], sm["courier"], sm["eta"]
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
        event(pr, "tracking", "tracking", status_text)
    return pr


def refresh_all(db: Session) -> int:
    """Refresh every open order that has a tracking number or shipments. Used by the background job."""
    if not agent_enabled(db):
        return 0
    n = 0
    for pr in db.scalars(select(PurchaseRequest).where(
            PurchaseRequest.status.in_([PRStatus.confirmed, PRStatus.dispatched]))):
        if not pr.shipments and not pr.tracking_number:
            continue
        try:
            refresh_shipments(db, pr) if pr.shipments else refresh(pr)
            db.commit()
            n += 1
        except Exception as e:      # one bad number mustn't stop the rest
            db.rollback()
            log.warning("tracking %s: %s", pr.number, e)
    return n


# ------------------------------------------------------------------ shipments: one order, several packages

OPEN_ORDER = (PRStatus.confirmed, PRStatus.dispatched, PRStatus.delivered)


def _orderable(pr: PurchaseRequest) -> list[PurchaseLine]:
    return [l for l in pr.lines if l.available is not False]


def _shipped(line: PurchaseLine, exclude: Shipment | None = None) -> float:
    return sum(i.qty for sh in line.request.shipments if sh is not exclude for i in sh.items if i.line_id == line.id)


def add_shipment(db: Session, pr: PurchaseRequest, tracking_number: str | None, actor: str,
                 carrier: str | None = None, tracking_url: str | None = None, items: list[dict] | None = None,
                 note: str | None = None) -> Shipment:
    """Record one package. `items` is [{"line_id": n, "qty": x}]; left out, it holds everything not yet shipped."""
    if pr.status not in OPEN_ORDER:
        raise TrackingError(f"{pr.number} is {pr.status.value}; shipments can be added once it is confirmed")
    number = (tracking_number or "").strip() or None
    if number and any(sh.tracking_number == number for sh in pr.shipments):
        raise TrackingError(f"Tracking number {number} is already on {pr.number}")
    lines = {l.id: l for l in _orderable(pr)}
    if items is None:
        items = [{"line_id": l.id, "qty": l.qty - _shipped(l)} for l in lines.values() if l.qty - _shipped(l) > 1e-9]
    if not items:
        raise TrackingError("Everything on this order is already in a shipment")
    sh = Shipment(request=pr, carrier=(carrier or None), tracking_number=number, tracking_url=tracking_url or None,
                  status="dispatched", note=(note or None))
    seen = set()
    for it in items:
        line = lines.get(it.get("line_id"))
        qty = float(it.get("qty") or 0)
        if line is None:
            raise TrackingError(f"Item {it.get('line_id')} isn't on {pr.number}")
        if line.id in seen:
            raise TrackingError(f"{line.name} is listed twice in this package")
        seen.add(line.id)
        if qty <= 0:
            raise TrackingError(f"{line.name}: the quantity in a package must be above 0")
        if qty > line.qty - _shipped(line) + 1e-9:
            raise TrackingError(f"{line.name}: only {line.qty - _shipped(line):g} of {line.qty:g} left to ship")
        sh.items.append(ShipmentLine(line=line, qty=qty))
    pr.shipments.append(sh)
    if number and not pr.tracking_number:          # keep the order-level fields filled for older screens
        pr.tracking_number, pr.tracking_id = number, None
        pr.carrier = pr.carrier or sh.carrier
        pr.tracking_url = pr.tracking_url or sh.tracking_url
    event(pr, "shipment", actor, f"Package added: {', '.join(f'{i.qty:g} × {i.line.name}' for i in sh.items)}"
          + (f" ({number})" if number else ""))
    if pr.status == PRStatus.confirmed:
        update_status(pr, PRStatus.dispatched, actor, note="Package on its way")
    db.flush()
    return sh


def _apply_shipment(sh: Shipment, t: dict) -> bool:
    """Apply a tracking to one shipment. True when something changed."""
    sm = _summary(t)
    now = datetime.now(timezone.utc)
    sh.tracking_id = sm["id"] or sh.tracking_id
    sh.checked_at = now
    new = ("delivered" if sm["tag"] == "Delivered" else "dispatched" if sm["tag"] in MOVING
           else "exception" if sm["tag"] in ("Exception", "Expired") else sh.status)
    if new == "delivered" and sh.status != "delivered":
        sh.delivered_at = now
    changed = new != sh.status or sm["text"] != sh.tracking_status
    went_wrong = new == "exception" and sh.status != "exception"
    sh.status, sh.tracking_status = new, sm["text"]
    if sm["courier"] and not sh.carrier:
        sh.carrier = sm["courier"]
    if sm["eta"]:
        sh.eta = sm["eta"]
    if went_wrong:
        event(sh.request, "shipment_exception", "tracking", f"Package {sh.tracking_number or sh.id}: {sm['text']}")
    return changed


def coverage(pr: PurchaseRequest) -> dict:
    """For every item: ordered, in packages, counted on arrival. Shows what is still outstanding or short."""
    rows = []
    for l in _orderable(pr):
        parts = [(sh, i) for sh in pr.shipments for i in sh.items if i.line_id == l.id]
        shipped = sum(i.qty for _, i in parts)
        counted = sum(i.received_qty or 0 for _, i in parts if i.received_qty is not None)
        arrived = sum(i.qty for sh, i in parts if sh.status == "delivered")
        short = sum(max(i.qty - i.received_qty, 0) for _, i in parts if i.received_qty is not None)
        state = ("not_shipped" if shipped <= 0 else "short" if short > 1e-9
                 else "delivered" if arrived >= l.qty - 1e-9 else "partly_shipped" if shipped < l.qty - 1e-9 else "shipped")
        rows.append({"line_id": l.id, "item": l.name, "ordered": l.qty, "shipped": shipped, "delivered": arrived,
                     "counted": counted, "short": short, "outstanding": max(l.qty - arrived, 0), "state": state})
    return {"lines": rows, "complete": bool(rows) and all(r["state"] == "delivered" for r in rows),
            "short_items": [r["item"] for r in rows if r["state"] == "short"]}


def sync_request(pr: PurchaseRequest) -> None:
    """Move the order along from its packages: dispatched when one is on its way, delivered when all have arrived
    and together they cover everything ordered."""
    if not pr.shipments or pr.status not in (PRStatus.confirmed, PRStatus.dispatched):
        return
    target = None
    if coverage(pr)["complete"] and all(sh.status == "delivered" for sh in pr.shipments):
        target = PRStatus.delivered
    elif any(sh.status in ("dispatched", "delivered") for sh in pr.shipments):
        target = PRStatus.dispatched
    if target and target != pr.status and target in FLOW.get(pr.status, set()):
        update_status(pr, target, "tracking", note=("All packages delivered" if target == PRStatus.delivered
                                                    else "Package on its way"))


def refresh_shipments(db: Session, pr: PurchaseRequest) -> PurchaseRequest:
    """Ask the courier about every package that hasn't arrived, then update the order."""
    todo = [sh for sh in pr.shipments if sh.tracking_number and sh.status != "delivered"]
    if not pr.shipments:
        raise TrackingError("No shipments on this order yet.")
    errors = []
    for sh in todo:
        try:
            _apply_shipment(sh, _fetch_ref(sh.tracking_id, sh.tracking_number, f"{pr.number}-{sh.id}"))
        except TrackingError as e:
            errors.append(str(e))
    sync_request(pr)
    if errors and len(errors) == len(todo):
        raise TrackingError(errors[0])
    return pr


def receive(db: Session, sh: Shipment, counts: list[dict], actor: str) -> dict:
    """Record what was counted when the package was opened: [{"line_id": n, "received_qty": x, "note": "..."}].
    Anything below what was in the package is reported as short."""
    by_line = {i.line_id: i for i in sh.items}
    for c in counts:
        item = by_line.get(c.get("line_id"))
        if item is None:
            raise TrackingError(f"Item {c.get('line_id')} isn't in this package")
        qty = float(c.get("received_qty", -1))
        if qty < 0:
            raise TrackingError(f"{item.line.name}: the counted quantity can't be below 0")
        if qty > item.qty + 1e-9:
            raise TrackingError(f"{item.line.name}: {qty:g} counted but only {item.qty:g} were in the package")
        item.received_qty, item.note = qty, (c.get("note") or None)
    if any(i.received_qty is None for i in sh.items):
        raise TrackingError("Count every item in the package")
    now = datetime.now(timezone.utc)
    if sh.status != "delivered":
        sh.status, sh.delivered_at = "delivered", now
    short = [f"{i.line.name} ({i.received_qty:g} of {i.qty:g})" for i in sh.items if i.received_qty < i.qty - 1e-9]
    pr = sh.request
    event(pr, "short_delivery" if short else "package_received", f"team:{actor}",
          ("Short: " + ", ".join(short)) if short else "Package received, all items counted")
    sync_request(pr)
    return {"short": short, **coverage(pr)}


def handle_update(db: Session, payload: dict) -> list[PurchaseRequest]:
    """Apply a courier webhook only while the tracking agent is enabled."""
    if not agent_enabled(db):
        return []
    t = payload.get("msg") or (payload.get("data") or {}).get("tracking") or payload.get("tracking") or {}
    number, tid = t.get("tracking_number"), t.get("id")
    if not (number or tid):
        return []
    touched: list[PurchaseRequest] = []
    shipments = db.scalars(select(Shipment).where(
        (Shipment.tracking_id == tid) if tid else (Shipment.tracking_number == number))).all()
    if not shipments and tid and number:
        shipments = db.scalars(select(Shipment).where(Shipment.tracking_number == number)).all()
    for sh in shipments:
        _apply_shipment(sh, t)
        sync_request(sh.request)
        touched.append(sh.request)
    if not shipments:
        for pr in db.scalars(select(PurchaseRequest).where(
                (PurchaseRequest.tracking_id == tid) if tid else (PurchaseRequest.tracking_number == number))):
            if pr.status in OPEN_ORDER:
                _apply_request(pr, t)
                touched.append(pr)
    return touched
