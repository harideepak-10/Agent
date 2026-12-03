"""
Purchasing: turn findings into purchase requests, get them approved, send them to a
vendor (email / WhatsApp) or place them with an online store, then track to installation.

Request lifecycle
  pending_approval ──approve──▶ sent (vendor)        ──vendor quote within tolerance──▶ confirmed
                   │                                  ──quote above tolerance──▶ quote_review ──approve──▶ confirmed
                   ├──approve──▶ confirmed (online store order placed)
                   ├──approve, sending failed──▶ approved ──resend──▶ sent
                   └──reject──▶ rejected
  confirmed ──▶ dispatched ──▶ delivered ──▶ installed
  cancel: any time before dispatched
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..channels import ChannelError, send_email, send_whatsapp
from ..config import settings
from ..models import (
    Channel, Finding, FindingStatus, PRStatus, Property, PurchaseLine, PurchaseRequest, TrackingEvent, Vendor,
)
from ..stores import STATUS_MAP, StoreError, get_store

log = logging.getLogger(__name__)


class ProcurementError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def event(pr: PurchaseRequest, status: str, actor: str, note: Optional[str] = None) -> None:
    pr.events.append(TrackingEvent(status=status, actor=actor, note=note, at=_now()))


def vendor_link(pr: PurchaseRequest) -> str:
    return f"{settings.public_base_url}/vendor/r/{pr.vendor_token}"


# ---------------------------------------------------------------- creating requests

def _next_number(db: Session) -> str:
    year = _now().year
    n = db.scalar(select(func.count(PurchaseRequest.id)).where(PurchaseRequest.number.like(f"PR-{year}-%"))) or 0
    return f"PR-{year}-{n + 1:04d}"


def pick_vendor(db: Session, category: str, city: Optional[str]) -> Optional[Vendor]:
    vendors = db.scalars(select(Vendor).where(Vendor.active.is_(True)).order_by(Vendor.priority, Vendor.id)).all()
    city_l = (city or "").strip().lower()
    for v in vendors:
        cats = [c.lower() for c in (v.categories or [])]
        if "*" not in cats and category.lower() not in cats:
            continue
        cities = [c.lower() for c in (v.cities or [])]
        if cities and city_l not in cities:
            continue
        return v
    return None


def create_request(db: Session, prop: Property, vendor: Vendor, findings: list[Finding], requested_by: str,
                   needed_by: Optional[datetime] = None, notes: Optional[str] = None) -> PurchaseRequest:
    if not vendor.active:
        raise ProcurementError(f"Vendor {vendor.name} is inactive")
    bad = [f.id for f in findings if f.property_id != prop.id or f.status != FindingStatus.open]
    if bad:
        raise ProcurementError(f"Findings {bad} are not open findings of this property")
    pr = PurchaseRequest(
        number=_next_number(db), property=prop, vendor=vendor, channel=vendor.channel,
        status=PRStatus.pending_approval, currency=settings.currency, requested_by=requested_by,
        needed_by=needed_by, notes=notes,
    )
    for f in findings:
        pr.lines.append(PurchaseLine(
            finding_id=f.id, name=f.name, qty=f.shortfall_qty,
            unit=f.catalog_item.unit if f.catalog_item else "pcs",
            store_sku=f.catalog_item.store_sku if f.catalog_item else None,
            unit_price_estimate=f.unit_price_estimate,
        ))
        f.status = FindingStatus.requested
    pr.estimate_total = round(sum(l.qty * l.unit_price_estimate for l in pr.lines), 2)
    event(pr, PRStatus.pending_approval.value, requested_by,
          f"{len(pr.lines)} item(s) for {vendor.name}, estimated {pr.estimate_total:g} {pr.currency}")
    db.add(pr)
    db.flush()
    return pr


def auto_requests(db: Session, prop: Property, requested_by: str = "agent") -> tuple[list[PurchaseRequest], list[Finding]]:
    """Group the property's open findings by the best vendor for each category."""
    open_findings = db.scalars(select(Finding).where(Finding.property_id == prop.id,
                                                     Finding.status == FindingStatus.open)).all()
    groups: dict[int, list[Finding]] = defaultdict(list)
    vendors: dict[int, Vendor] = {}
    unassigned: list[Finding] = []
    for f in open_findings:
        v = pick_vendor(db, f.category, prop.city)
        if not v:
            unassigned.append(f)
            continue
        groups[v.id].append(f)
        vendors[v.id] = v
    created = [create_request(db, prop, vendors[vid], fs, requested_by) for vid, fs in groups.items()]
    return created, unassigned


# ---------------------------------------------------------------- approval & sending

def _message(pr: PurchaseRequest) -> tuple[str, str]:
    prop = pr.property
    lines = "\n".join(f"  - {l.name}: {l.qty:g} {l.unit}" for l in pr.lines)
    needed = f"\nNeeded by: {pr.needed_by:%d %b %Y}" if pr.needed_by else ""
    subject = f"Purchase request {pr.number} from {settings.company_name}"
    body = (
        f"Hello {pr.vendor.contact_name or pr.vendor.name},\n\n"
        f"{settings.company_name} would like to buy the following for a property in {prop.city or 'your area'}:\n\n"
        f"{lines}\n\nDeliver to: {prop.address or 'to be confirmed'}"
        f"{f' (site contact: {prop.site_contact_name}, {prop.site_contact_phone})' if prop.site_contact_phone else ''}"
        f"{needed}\n\n"
        f"Please send your prices and availability, and later the dispatch details, here:\n{vendor_link(pr)}\n\n"
        f"Thank you,\n{settings.company_name}"
    )
    return subject, body


def send_to_vendor(pr: PurchaseRequest) -> None:
    subject, body = _message(pr)
    errors, sent = [], []
    if pr.channel in (Channel.email, Channel.email_and_whatsapp):
        try:
            send_email(pr.vendor.email or "", subject, body)
            sent.append("email")
        except ChannelError as e:
            errors.append(str(e))
    if pr.channel in (Channel.whatsapp, Channel.email_and_whatsapp):
        try:
            send_whatsapp(pr.vendor.whatsapp or "", body,
                          [pr.vendor.contact_name or pr.vendor.name, pr.number, vendor_link(pr)])
            sent.append("whatsapp")
        except ChannelError as e:
            errors.append(str(e))
    if sent:
        pr.status = PRStatus.sent
        pr.sent_at = _now()
        event(pr, PRStatus.sent.value, "system",
              f"Sent by {' and '.join(sent)}" + (f". Not sent: {'; '.join(errors)}" if errors else ""))
    else:
        pr.status = PRStatus.approved
        event(pr, "send_failed", "system", "; ".join(errors) + f". Share this link with the vendor: {vendor_link(pr)}")


def place_online(pr: PurchaseRequest) -> None:
    prop = pr.property
    items = [{"sku": l.store_sku, "name": l.name, "qty": l.qty} for l in pr.lines]
    shipping = {"name": prop.site_contact_name or prop.owner_name or prop.name,
                "phone": prop.site_contact_phone or prop.owner_phone, "address": prop.address}
    try:
        res = get_store().place_order(pr.number, items, shipping)
    except StoreError as e:
        pr.status = PRStatus.approved
        event(pr, "send_failed", "system", str(e))
        return
    pr.external_order_id = str(res.get("id") or res.get("order_id") or "")
    if res.get("total") is not None:
        pr.quoted_total = float(res["total"])
    pr.status = PRStatus.confirmed
    pr.sent_at = _now()
    for l in pr.lines:
        if l.finding:
            l.finding.status = FindingStatus.ordered
    event(pr, PRStatus.confirmed.value, "store", f"Order placed online: {pr.external_order_id}")


def approve(db: Session, pr: PurchaseRequest, approved_by: str) -> PurchaseRequest:
    if pr.status == PRStatus.quote_review:
        pr.status = PRStatus.confirmed
        pr.approved_by, pr.approved_at = approved_by, _now()
        _mark_findings(pr, FindingStatus.ordered)
        event(pr, PRStatus.confirmed.value, f"team:{approved_by}", f"Quote of {pr.quoted_total:g} {pr.currency} approved")
        return pr
    if pr.status != PRStatus.pending_approval:
        raise ProcurementError(f"{pr.number} is {pr.status.value}; only pending requests can be approved")
    pr.approved_by, pr.approved_at = approved_by, _now()
    event(pr, "approved", f"team:{approved_by}")
    dispatch_request(pr)
    return pr


def dispatch_request(pr: PurchaseRequest) -> None:
    if pr.channel == Channel.online_store:
        place_online(pr)
    else:
        send_to_vendor(pr)


def resend(pr: PurchaseRequest, actor: str) -> PurchaseRequest:
    if pr.status not in (PRStatus.approved, PRStatus.sent):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; nothing to resend")
    event(pr, "resend", actor)
    dispatch_request(pr)
    return pr


def reject(pr: PurchaseRequest, by: str, reason: Optional[str]) -> PurchaseRequest:
    if pr.status not in (PRStatus.pending_approval, PRStatus.quote_review):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; it can't be rejected now")
    pr.status = PRStatus.rejected
    _mark_findings(pr, FindingStatus.open)
    event(pr, PRStatus.rejected.value, f"team:{by}", reason)
    return pr


def cancel(pr: PurchaseRequest, by: str, reason: Optional[str]) -> PurchaseRequest:
    if pr.status in (PRStatus.dispatched, PRStatus.delivered, PRStatus.installed, PRStatus.cancelled, PRStatus.rejected):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; it can't be cancelled now")
    was_out = pr.status in (PRStatus.sent, PRStatus.quote_review, PRStatus.confirmed)
    pr.status = PRStatus.cancelled
    _mark_findings(pr, FindingStatus.open)
    event(pr, PRStatus.cancelled.value, by, reason)
    if was_out and pr.channel != Channel.online_store:
        try:
            send_email(pr.vendor.email or "", f"Cancelled: {pr.number}",
                       f"Please cancel purchase request {pr.number}. {reason or ''}\n\n{settings.company_name}")
        except ChannelError:
            pass
    return pr


# ---------------------------------------------------------------- vendor quote & status

def apply_quote(pr: PurchaseRequest, lines: list[dict], eta: Optional[str], note: Optional[str], actor: str) -> PurchaseRequest:
    if pr.status not in (PRStatus.sent, PRStatus.approved, PRStatus.quote_review):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; quotes are no longer accepted")
    by_id = {l.id: l for l in pr.lines}
    for q in lines:
        line = by_id.get(q["line_id"])
        if not line:
            raise ProcurementError(f"Line {q['line_id']} is not on {pr.number}")
        line.available = q.get("available", True)
        line.unit_price_quoted = q.get("unit_price")
        line.note = q.get("note")
        if line.available and line.unit_price_quoted is None:
            raise ProcurementError(f"Price missing for {line.name}")
        if line.available and line.unit_price_quoted <= 0:
            raise ProcurementError(f"Price for {line.name} must be above 0")
    missing = [l.name for l in pr.lines if l.available is None]
    if missing:
        raise ProcurementError(f"Quote needs every line; missing: {', '.join(missing)}")

    # Unavailable items go back to the pool so they can be sourced elsewhere.
    for l in pr.lines:
        if l.available is False and l.finding and l.finding.status in (FindingStatus.requested,):
            l.finding.status = FindingStatus.open
    pr.quoted_total = round(sum(l.qty * (l.unit_price_quoted or 0) for l in pr.lines if l.available), 2)
    pr.eta = eta or pr.eta
    pr.vendor_note = note
    unavailable = [l.name for l in pr.lines if l.available is False]
    event(pr, "quoted", actor, f"Quoted {pr.quoted_total:g} {pr.currency}"
          + (f"; unavailable: {', '.join(unavailable)}" if unavailable else "") + (f". {note}" if note else ""))

    available_estimate = sum(l.qty * l.unit_price_estimate for l in pr.lines if l.available)
    limit = available_estimate * (1 + settings.quote_tolerance_percent / 100)
    if not any(l.available for l in pr.lines):
        pr.status = PRStatus.cancelled
        event(pr, PRStatus.cancelled.value, "system", "Vendor has none of the items")
    elif available_estimate and pr.quoted_total > limit:
        pr.status = PRStatus.quote_review
        event(pr, PRStatus.quote_review.value, "system",
              f"Quote is above the approved estimate (+{settings.quote_tolerance_percent:g}% allowed). Needs approval.")
    else:
        pr.status = PRStatus.confirmed
        _mark_findings(pr, FindingStatus.ordered, only_available=True)
        event(pr, PRStatus.confirmed.value, "system", "Quote within the approved estimate, order confirmed")
    return pr


FLOW = {
    PRStatus.sent: {PRStatus.confirmed},
    PRStatus.approved: {PRStatus.confirmed},
    PRStatus.confirmed: {PRStatus.dispatched, PRStatus.delivered},
    PRStatus.dispatched: {PRStatus.delivered},
    PRStatus.delivered: {PRStatus.installed},
}


def update_status(pr: PurchaseRequest, status: PRStatus, actor: str, carrier: Optional[str] = None,
                  tracking_number: Optional[str] = None, tracking_url: Optional[str] = None,
                  eta: Optional[str] = None, note: Optional[str] = None) -> PurchaseRequest:
    if status == pr.status:
        pass   # allow updating tracking details without a status change
    elif status not in FLOW.get(pr.status, set()):
        raise ProcurementError(f"Can't go from {pr.status.value} to {status.value}")
    for attr, val in (("carrier", carrier), ("tracking_number", tracking_number),
                      ("tracking_url", tracking_url), ("eta", eta)):
        if val:
            setattr(pr, attr, val)
    if status != pr.status:
        pr.status = status
        if status == PRStatus.confirmed:
            _mark_findings(pr, FindingStatus.ordered, only_available=True)
        elif status == PRStatus.delivered:
            _mark_findings(pr, FindingStatus.delivered, only_available=True)
        elif status == PRStatus.installed:
            _mark_findings(pr, FindingStatus.resolved, only_available=True)
    detail = ", ".join(x for x in [note, carrier, tracking_number] if x) or None
    event(pr, status.value, actor, detail)
    return pr


def refresh_from_store(pr: PurchaseRequest) -> PurchaseRequest:
    if pr.channel != Channel.online_store or not pr.external_order_id:
        raise ProcurementError("Only online-store orders can be refreshed")
    data = get_store().get_order(pr.external_order_id)
    apply_store_update(pr, data)
    return pr


def apply_store_update(pr: PurchaseRequest, data: dict) -> None:
    mapped = STATUS_MAP.get(str(data.get("status", "")).lower())
    if mapped == "cancelled":
        if pr.status not in (PRStatus.cancelled, PRStatus.installed):
            pr.status = PRStatus.cancelled
            _mark_findings(pr, FindingStatus.open)
            event(pr, PRStatus.cancelled.value, "store", data.get("note") or "Cancelled by store")
        return
    target = PRStatus(mapped) if mapped else pr.status
    if target != pr.status and target not in FLOW.get(pr.status, set()):
        return   # ignore going backwards / unknown jumps
    changed_tracking = any(data.get(k) and data.get(k) != getattr(pr, k)
                           for k in ("carrier", "tracking_number", "tracking_url", "eta"))
    if target == pr.status and not changed_tracking:
        return   # nothing new
    update_status(pr, target, "store", data.get("carrier"), data.get("tracking_number"),
                  data.get("tracking_url"), data.get("eta"), data.get("note"))


def _mark_findings(pr: PurchaseRequest, status: FindingStatus, only_available: bool = False) -> None:
    for l in pr.lines:
        if not l.finding:
            continue
        if only_available and l.available is False:
            continue
        l.finding.status = status
