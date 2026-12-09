"""
Numbers for the Reports page and vendor scorecards. Worked out from the orders, so nothing extra is stored.

An order counts as spent once it is confirmed (or later). Each line costs the vendor's price if they gave one,
else the catalog price; lines the vendor couldn't supply cost nothing.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import (
    Channel, Finding, Inspection, PRStatus, Property, PropertyStage, PurchaseLine, PurchaseRequest, Vendor,
)
from .procurement import ONLINE_MARK

COMMITTED = (PRStatus.confirmed, PRStatus.dispatched, PRStatus.delivered, PRStatus.installed)
WAITING = (PRStatus.pending_approval, PRStatus.approved, PRStatus.sent, PRStatus.quote_review)


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def _first(pr: PurchaseRequest, status: str, actor: Optional[str] = None) -> Optional[datetime]:
    return min((_utc(e.at) for e in pr.events if e.status == status and (actor is None or e.actor == actor)), default=None)


def ordered_at(pr: PurchaseRequest) -> datetime:
    return _first(pr, "confirmed") or _utc(pr.approved_at) or _utc(pr.created_at)


def _supplied(l: PurchaseLine) -> bool:
    return l.available is not False


def line_cost(l: PurchaseLine) -> float:
    if not _supplied(l):
        return 0.0
    price = l.unit_price_quoted if l.unit_price_quoted is not None else l.unit_price_estimate
    return round(l.qty * (price or 0), 2)


def line_catalog(l: PurchaseLine) -> float:
    return round(l.qty * (l.unit_price_estimate or 0), 2) if _supplied(l) else 0.0


def _is_online(pr: PurchaseRequest) -> bool:
    return pr.buy_online or pr.channel == Channel.online_store


def _requests(db: Session, statuses=None) -> list[PurchaseRequest]:
    q = select(PurchaseRequest).options(selectinload(PurchaseRequest.lines).selectinload(PurchaseLine.finding),
                                        selectinload(PurchaseRequest.events), selectinload(PurchaseRequest.property),
                                        selectinload(PurchaseRequest.vendor))
    if statuses:
        q = q.where(PurchaseRequest.status.in_(statuses))
    return list(db.scalars(q))


def _month_keys(months: int, now: datetime) -> list[str]:
    keys, y, m = [], now.year, now.month
    for _ in range(months):
        keys.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return keys[::-1]


def summary(db: Session, months: int = 12) -> dict:
    now = datetime.now(timezone.utc)
    prs = _requests(db)
    done = [p for p in prs if p.status in COMMITTED]

    by_month = dict.fromkeys(_month_keys(months, now), 0.0)
    by_property: dict[int, dict] = {}
    by_category: dict[str, float] = defaultdict(float)
    spent = catalog = online = 0.0
    for pr in done:
        cost = sum(line_cost(l) for l in pr.lines)
        spent += cost
        catalog += sum(line_catalog(l) for l in pr.lines)
        if _is_online(pr):
            online += cost
        key = f"{ordered_at(pr):%Y-%m}"
        if key in by_month:
            by_month[key] += cost
        row = by_property.setdefault(pr.property_id, {"property_id": pr.property_id, "name": pr.property.name,
                                                      "spent": 0.0, "orders": 0})
        row["spent"] += cost
        row["orders"] += 1
        for l in pr.lines:
            if _supplied(l):
                by_category[(l.finding.category if l.finding else None) or "General"] += line_cost(l)

    waiting = [p for p in prs if p.status in WAITING]
    stages = defaultdict(int)
    for s in db.scalars(select(Property.stage)):
        stages[s.value] += 1

    days = _days_to_ready(db, prs)
    currency = prs[0].currency if prs else "CAD"
    return {
        "currency": currency,
        "spent": round(spent, 2),
        "orders": len(done),
        "catalog_value": round(catalog, 2),
        "saved": round(catalog - spent, 2),           # below 0 = paid more than the catalog prices
        "online_spent": round(online, 2),
        "waiting_value": round(sum(p.estimate_total for p in waiting), 2),
        "waiting_orders": len({p.group_id or p.id for p in waiting}),
        "by_month": [{"month": k, "spent": round(v, 2)} for k, v in by_month.items()],
        "by_property": sorted(({**r, "spent": round(r["spent"], 2)} for r in by_property.values()),
                              key=lambda r: -r["spent"]),
        "by_category": sorted(({"category": k, "spent": round(v, 2)} for k, v in by_category.items()),
                              key=lambda r: -r["spent"]),
        "stages": {s.value: stages.get(s.value, 0) for s in PropertyStage},
        "days_to_ready": {"count": len(days), "median": round(median(days), 1) if days else None,
                          "fastest": round(min(days), 1) if days else None,
                          "slowest": round(max(days), 1) if days else None},
    }


def _days_to_ready(db: Session, prs: list[PurchaseRequest]) -> list[float]:
    """For each inspection whose needs were all bought and installed: days from the inspection to the last install."""
    installed_at: dict[int, list[datetime]] = defaultdict(list)     # inspection id -> install times
    for pr in prs:
        if pr.status != PRStatus.installed:
            continue
        at = _first(pr, "installed")
        for l in pr.lines:
            if at and l.finding and l.finding.inspection_id:
                installed_at[l.finding.inspection_id].append(at)
    if not installed_at:
        return []
    open_left = {iid for (iid,) in db.execute(
        select(Finding.inspection_id).where(Finding.inspection_id.in_(installed_at),
                                            Finding.status.in_(["open", "requested", "ordered", "delivered"])))}
    out = []
    for insp in db.scalars(select(Inspection).where(Inspection.id.in_(installed_at))):
        if insp.id in open_left:
            continue
        out.append(max((max(installed_at[insp.id]) - _utc(insp.inspected_at)).total_seconds() / 86400, 0))
    return out


def vendor_scores(db: Session) -> list[dict]:
    """How each vendor does: replies, speed, orders won, prices against the catalog, delivery time."""
    by_vendor: dict[int, list[PurchaseRequest]] = defaultdict(list)
    for pr in _requests(db):
        if not _is_online(pr):
            by_vendor[pr.vendor_id].append(pr)
    out = []
    for v in db.scalars(select(Vendor).where((Vendor.notes.is_(None)) | (Vendor.notes != ONLINE_MARK))):
        asked = [p for p in by_vendor.get(v.id, []) if p.sent_at]
        replied, reply_hours, won, declined, deliver_days = 0, [], [], 0, []
        quoted = catalog = spent = 0.0
        for pr in asked:
            first_reply = _first(pr, "replied", "vendor") or _first(pr, "accepted", "vendor") \
                or _first(pr, "cancelled", "vendor")
            if first_reply or any(l.available is not None for l in pr.lines):
                replied += 1
            if first_reply:
                reply_hours.append(max((first_reply - _utc(pr.sent_at)).total_seconds() / 3600, 0))
            if pr.status == PRStatus.cancelled and _first(pr, "cancelled", "vendor"):
                declined += 1
            if pr.status in COMMITTED:
                won.append(pr)
                spent += sum(line_cost(l) for l in pr.lines)
                for l in pr.lines:
                    if _supplied(l) and l.unit_price_estimate:
                        quoted += line_cost(l)
                        catalog += line_catalog(l)
                start, end = _first(pr, "confirmed"), _first(pr, "delivered")
                if start and end:
                    deliver_days.append(max((end - start).total_seconds() / 86400, 0))
        out.append({
            "vendor_id": v.id, "name": v.name, "active": v.active,
            "asked": len(asked), "replied": replied,
            "reply_rate": round(replied / len(asked), 3) if asked else None,
            "median_reply_hours": round(median(reply_hours), 1) if reply_hours else None,
            "won": len(won), "declined": declined,
            "spent": round(spent, 2),
            # How the vendor's prices compare with the catalog: -0.08 = 8% cheaper.
            "vs_catalog": round((quoted - catalog) / catalog, 3) if catalog else None,
            "median_delivery_days": round(median(deliver_days), 1) if deliver_days else None,
            "last_order": max((ordered_at(p) for p in won), default=None),
        })
    return sorted(out, key=lambda r: (-r["won"], -r["asked"], r["name"].lower()))


def purchases_csv(db: Session) -> str:
    """Every line of every confirmed order, for a spreadsheet."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Ordered", "Request", "Status", "Property", "Property code", "City", "Supplier", "Item", "Category",
                "Qty", "Unit", "Unit price", "Total", "Catalog price", "Currency"])
    for pr in sorted(_requests(db, COMMITTED), key=ordered_at):
        supplier = "Online" if _is_online(pr) else pr.vendor.name
        for l in pr.lines:
            if not _supplied(l):
                continue
            price = l.unit_price_quoted if l.unit_price_quoted is not None else l.unit_price_estimate
            w.writerow([f"{ordered_at(pr):%Y-%m-%d}", pr.number, pr.status.value, pr.property.name, pr.property.code,
                        pr.property.city or "", supplier, l.name, (l.finding.category if l.finding else "") or "General",
                        f"{l.qty:g}", l.unit, f"{price:g}", f"{line_cost(l):g}", f"{l.unit_price_estimate:g}", pr.currency])
    return buf.getvalue()
