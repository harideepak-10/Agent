"""
Purchasing: turn findings into purchase requests, buy each item at (or below) its catalog
price, and track it to installation. Nobody types prices: the catalog price is the price.

  Two pricing modes (PRICING_MODE): best_price (default) and first_accept.

  best_price:
  1. Draft: one request per vendor in the city, at catalog prices (online-only if there's no vendor).
  2. Approve: Amazon / Flipkart prices are checked and every vendor is asked for their price by a
     deadline (VENDOR_REPLY_HOURS). Vendors accept our price or enter a lower/own one.
  3. Decide: when everyone replied or the deadline passed, each item goes to the cheapest option at or
     below the catalog price (a vendor wins a tie with online). The team confirms the plan in one click:
     vendor orders are confirmed, online items go to "Buy online", unpicked vendors are told.

  first_accept:
  1. After an inspection the agent drafts one request per vendor serving the property's city
     (all at catalog prices), grouped together. With no vendor, an online-only draft is made.
  2. The team approves once. The agent then checks Amazon / Flipkart (AI web search). Items found
     online at the same or a lower price are moved to a "Buy online" request with product links;
     the rest go to every vendor at the catalog price.
  3. Vendors accept the items they can supply (giving their own price is optional; otherwise the
     catalog price). The first vendor to accept an item gets it; other vendors are told it's taken.
  4. The team confirms the vendor's acceptance (quote_review ──▶ confirmed), or declines it and the
     items go back to the other vendors.
  5. The team buys the online items from the links and marks them bought.
  6. confirmed ──▶ dispatched ──▶ delivered ──▶ installed

  cancel: any time before dispatched. reject: before approval.
"""
from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..channels import ChannelError, send_email, send_whatsapp
from ..config import settings
from ..marketplaces import currency_for
from ..models import (
    ApprovalRecord, Channel, Finding, FindingStatus, PRStatus, Property, PurchaseLine, PurchaseRequest, TrackingEvent,
    Vendor,
)
from ..stores import STATUS_MAP, StoreError, get_store
from . import notify

log = logging.getLogger(__name__)


class ProcurementError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


# Order events that save a snapshot of the property's order record (and email it), and the events after which
# the property's onboarding steps are brought up to date.
_SNAPSHOT_ON = {"confirmed": "confirmed", "delivered": "delivered", "installed": "installed"}
_SYNC_ON = {"dispatched", "cancelled", "rejected"}


def automate(pr: PurchaseRequest, reason: Optional[str] = None) -> None:
    """An order moved on. Let the property's onboarding checklist catch up and, when `reason` is given, save a
    dated snapshot of its order record and email it (ORDER_RECORD_EMAILS). Never raises: a problem here is
    logged and must not stop the order itself."""
    from sqlalchemy.orm import object_session
    db = object_session(pr)
    prop = pr.property if db is not None else None
    if db is None or prop is None:
        return
    try:
        db.flush()               # the checks below read the database, so the order's new state has to be in it
    except Exception:            # noqa: BLE001 — the caller will hit the same error itself, with a better message
        log.exception("could not flush before automation for %s", pr.number)
        return
    from . import onboarding, order_doc
    onboarding.sync_property(db, prop)
    if reason:
        order_doc.record_event(db, prop, reason)


def event(pr: PurchaseRequest, status: str, actor: str, note: Optional[str] = None) -> None:
    pr.events.append(TrackingEvent(status=status, actor=actor, note=note, at=_now()))
    notify.on_event(pr, status, actor, note)
    if status in _SNAPSHOT_ON:
        automate(pr, _SNAPSHOT_ON[status])
    elif status in _SYNC_ON:
        automate(pr)


# ---------------------------------------------------------------- approval rules

def record(pr: PurchaseRequest, step: str, decision: str, by: str, reason: Optional[str] = None,
           amount: Optional[float] = None) -> None:
    """Add a line to the order's permanent approval history."""
    pr.approvals.append(ApprovalRecord(step=step, decision=decision, by=by, reason=reason, amount=amount,
                                       currency=pr.currency, at=_now()))


def needs_admin(total: Optional[float]) -> bool:
    """True when a plan this big can only be approved by an admin (APPROVAL_ADMIN_ABOVE; 0 = never)."""
    return settings.approval_admin_above > 0 and (total or 0) > settings.approval_admin_above


def currency_for_property(prop: Property) -> str:
    """The currency of the property's country (the home currency unless the country is in SUPPORTED_COUNTRIES)."""
    from .order_doc import region_code
    code = region_code(prop)
    return settings.currency if code == settings.market_country else currency_for(code, settings.market_country)


def _admin_gate(pr: PurchaseRequest, role: Optional[str], total: Optional[float]) -> bool:
    """Stop a manager approving a plan above the admin limit. Returns True when admin-level approval applies.
    role=None (internal callers) is not checked; the API always passes the signed-in user's role."""
    admin_level = bool(pr.requires_admin) or needs_admin(total)
    if admin_level and role is not None and role != "admin":
        raise ProcurementError(
            f"{pr.number} is {total or 0:g} {pr.currency}, above the {settings.approval_admin_above:g} limit: "
            "an admin has to approve it")
    return admin_level


def _check_gaps(db: Session, prs: list[PurchaseRequest]) -> None:
    """Run the gap check on a freshly drafted plan so the report is there when the team opens it."""
    if not prs:
        return
    try:
        from .order_doc import check_plan
        check_plan(db, prs[0])
    except Exception as e:             # a checker problem must never stop a plan being drafted
        log.warning("gap check failed for %s: %s", prs[0].number, e)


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


def vendors_for(db: Session, prop: Property, categories: set[str], quoting_only: bool = False) -> list[Vendor]:
    """Active vendors that serve the property's city (and the categories, if they limit them)."""
    city = (prop.city or "").strip().lower()
    out = []
    for v in db.scalars(select(Vendor).where(Vendor.active.is_(True)).order_by(Vendor.priority, Vendor.id)):
        if quoting_only and v.channel == Channel.online_store:
            continue
        cities = [c.lower() for c in (v.cities or [])]
        if cities and city not in cities:
            continue
        cats = [c.lower() for c in (v.categories or ["*"])]
        if "*" not in cats and not any(c.lower() in cats for c in categories):
            continue
        out.append(v)
    return out


def create_request(db: Session, prop: Property, vendor: Vendor, findings: list[Finding], requested_by: str,
                   needed_by: Optional[datetime] = None, notes: Optional[str] = None,
                   group_id: Optional[str] = None, check_open: bool = True,
                   buy_online: bool = False) -> PurchaseRequest:
    if not vendor.active and not buy_online:
        raise ProcurementError(f"Vendor {vendor.name} is inactive")
    bad = [f.id for f in findings if f.property_id != prop.id or (check_open and f.status != FindingStatus.open)]
    if bad:
        raise ProcurementError(f"Findings {bad} are not open findings of this property")
    pr = PurchaseRequest(
        number=_next_number(db), property=prop, vendor=vendor, channel=vendor.channel,
        status=PRStatus.pending_approval, currency=currency_for_property(prop), requested_by=requested_by,
        needed_by=needed_by, notes=notes, group_id=group_id or uuid.uuid4().hex, buy_online=buy_online,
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
    pr.requires_admin = needs_admin(pr.estimate_total)
    event(pr, PRStatus.pending_approval.value, requested_by,
          f"{len(pr.lines)} item(s) " + ("to check online" if buy_online else f"for {vendor.name}")
          + f", catalog price {pr.estimate_total:g} {pr.currency}")
    if pr.requires_admin:
        event(pr, "needs_admin", "system",
              f"{pr.estimate_total:g} {pr.currency} is above the {settings.approval_admin_above:g} limit: an admin has to approve")
    db.add(pr)
    db.flush()
    return pr


ONLINE_MARK = "system:online"


def online_vendor(db: Session) -> Vendor:
    """The stand-in 'vendor' for online purchases. Hidden from the vendor list and never asked for quotes."""
    v = db.scalar(select(Vendor).where(Vendor.notes == ONLINE_MARK))
    if not v:
        v = Vendor(name="Online stores", channel=Channel.online_store, active=False,
                   categories=["*"], cities=[], priority=999, notes=ONLINE_MARK)
        db.add(v)
        db.flush()
    return v


def create_group(db: Session, prop: Property, vendors: list[Vendor], findings: list[Finding],
                 requested_by: str) -> list[PurchaseRequest]:
    """The same items, at catalog prices, drafted for every vendor (or online only when there's none)."""
    bad = [f.id for f in findings if f.property_id != prop.id or f.status != FindingStatus.open]
    if bad:
        raise ProcurementError(f"Findings {bad} are not open findings of this property")
    gid = uuid.uuid4().hex
    if not vendors:
        return [create_request(db, prop, online_vendor(db), findings, requested_by, group_id=gid,
                               check_open=False, buy_online=True)]
    prs = [create_request(db, prop, v, findings, requested_by, group_id=gid, check_open=False) for v in vendors]
    mode = "best_price" if settings.pricing_mode == "best_price" else "first_accept"
    for pr in prs:
        pr.pricing = mode
    if len(prs) > 1:
        for pr in prs:
            event(pr, "group", "system", f"Same items for {len(prs)} vendors: " + ", ".join(v.name for v in vendors))
    return prs


create_comparison = create_group   # older name


def group_members(db: Session, pr: PurchaseRequest) -> list[PurchaseRequest]:
    if not pr.group_id:
        return [pr]
    return list(db.scalars(select(PurchaseRequest).where(PurchaseRequest.group_id == pr.group_id)
                           .order_by(PurchaseRequest.id)))


CLOSED = (PRStatus.cancelled, PRStatus.rejected)


def auto_requests(db: Session, prop: Property, requested_by: str = "agent") -> tuple[list[PurchaseRequest], list[Finding]]:
    """Draft the buying plan, then check it against the checklist (missing, doubled, off-list items)."""
    created, no_price = _draft_requests(db, prop, requested_by)
    _check_gaps(db, created)
    return created, no_price


def _draft_requests(db: Session, prop: Property, requested_by: str = "agent") -> tuple[list[PurchaseRequest], list[Finding]]:
    """Draft the buying plan for the property's open findings: every vendor in the city gets the
    same list at catalog prices; online prices are checked when the team approves."""
    open_findings = list(db.scalars(select(Finding).where(Finding.property_id == prop.id,
                                                          Finding.status == FindingStatus.open)))
    if not open_findings:
        return [], []
    no_price = [f for f in open_findings if not f.unit_price_estimate or f.unit_price_estimate <= 0]
    usable = [f for f in open_findings if f not in no_price]
    if not usable:
        return [], no_price
    cats = {f.category for f in usable}
    vendors = vendors_for(db, prop, cats, quoting_only=True)
    if not vendors:
        # A store connected by API (STORE_API_BASE) takes the order directly.
        stores_ = [v for v in vendors_for(db, prop, cats) if v.channel == Channel.online_store]
        if stores_:
            return [create_request(db, prop, stores_[0], usable, requested_by)], no_price
    return create_group(db, prop, vendors, usable, requested_by), no_price


# ---------------------------------------------------------------- approval & sending

IST = timezone(timedelta(hours=5, minutes=30))


def is_best_price(pr: PurchaseRequest) -> bool:
    return (pr.pricing or "first_accept") == "best_price" and not pr.buy_online


def _by(pr: PurchaseRequest) -> str:
    return f" by {pr.reply_by.astimezone(IST):%d %b, %I:%M %p}" if pr.reply_by else ""


def _message(pr: PurchaseRequest) -> tuple[str, str]:
    prop = pr.property
    lines = "\n".join(f"  - {l.name}: {l.qty:g} {l.unit} at {l.unit_price_estimate:g} each = "
                      f"{l.qty * l.unit_price_estimate:g} {pr.currency}" for l in pr.lines)
    needed = f"\nNeeded by: {pr.needed_by:%d %b %Y}" if pr.needed_by else ""
    subject = f"Purchase request {pr.number} from {settings.company_name}"
    body = (
        f"Hello {pr.vendor.contact_name or pr.vendor.name},\n\n"
        f"{settings.company_name} would like to buy the following for a property in {prop.city or 'your area'}:\n\n"
        f"{lines}\n\nTotal: {pr.estimate_total:g} {pr.currency}\n\nDeliver to: {prop.address or 'to be confirmed'}"
        f"{f' (site contact: {prop.site_contact_name}, {prop.site_contact_phone})' if prop.site_contact_phone else ''}"
        f"{needed}\n\n"
        + (f"These are our target prices. Please open this link{_by(pr)} and accept them or enter your own price, "
           f"and untick anything you can't supply. The best price gets the order; we'll confirm with you:\n{vendor_link(pr)}\n\n"
           if is_best_price(pr) else
           f"These are our fixed prices. Please open this link and accept the items you can supply"
           f" (the first supplier to accept gets the order), and later add the dispatch details:\n{vendor_link(pr)}\n\n")
        + 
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


def approve(db: Session, pr: PurchaseRequest, approved_by: str, role: Optional[str] = None) -> PurchaseRequest:
    """Approve the buying plan (see _approve_plan), then save the order record and update the onboarding steps."""
    result = _approve_plan(db, pr, approved_by, role)
    automate(result, "plan_approved")
    return result


def _approve_plan(db: Session, pr: PurchaseRequest, approved_by: str, role: Optional[str] = None) -> PurchaseRequest:
    """Approve the buying plan: check online prices, buy online what's at or below the catalog
    price, and send the rest to every vendor at the catalog price.

    A plan above APPROVAL_ADMIN_ABOVE needs an admin (role="admin"). The gap check runs first; with
    BLOCK_APPROVAL_ON_GAPS on, missing checklist items stop the approval. Every approval is logged."""
    if pr.status == PRStatus.quote_review:      # vendor accepted: the team confirms the order
        if is_best_price(pr):
            return decide(db, pr, approved_by, {}, role)
        total = pr.quoted_total or pr.estimate_total
        level = _admin_gate(pr, role, total)
        record(pr, "admin" if level else "quote", "approved", approved_by, amount=total)
        return confirm_order(pr, approved_by)
    if pr.status != PRStatus.pending_approval:
        raise ProcurementError(f"{pr.number} is {pr.status.value}; only pending requests can be approved")
    level = _admin_gate(pr, role, pr.estimate_total)
    try:
        from .order_doc import blocking_reason, check_plan
        blocked = blocking_reason(check_plan(db, pr))
    except Exception as e:                      # a checker problem must never stop an approval
        log.warning("gap check failed for %s: %s", pr.number, e)
        blocked = None
    if blocked:
        raise ProcurementError(blocked)
    record(pr, "admin" if level else "plan", "approved", approved_by, amount=pr.estimate_total)
    members = [m for m in group_members(db, pr) if m.status == PRStatus.pending_approval]
    if any(is_best_price(m) for m in members):
        return _approve_best_price(db, pr, members, approved_by)
    from .compare import online_matches
    matches, why = online_matches(db, members)          # {key: OnlinePrice} at or below catalog price

    vendor_members = [m for m in members if not m.buy_online]
    online_member = next((m for m in members if m.buy_online), None)
    if matches and not online_member:
        lead = vendor_members[0]
        online_member = PurchaseRequest(
            number=_next_number(db), property=lead.property, vendor=online_vendor(db), channel=Channel.online_store,
            status=PRStatus.pending_approval, currency=lead.currency, requested_by="agent",
            needed_by=lead.needed_by, group_id=lead.group_id, buy_online=True, requires_admin=lead.requires_admin)
        for l in lead.lines:
            if line_key(l) in matches:
                online_member.lines.append(PurchaseLine(
                    finding_id=l.finding_id, name=l.name, qty=l.qty, unit=l.unit, store_sku=l.store_sku,
                    unit_price_estimate=l.unit_price_estimate))
        db.add(online_member)
        db.flush()

    # Online items leave the vendor lists; items not cheaper online leave the online list.
    for m in vendor_members:
        for l in [l for l in m.lines if line_key(l) in matches]:
            m.lines.remove(l)
    if online_member:
        not_online = [l for l in online_member.lines if line_key(l) not in matches]
        for l in not_online:
            online_member.lines.remove(l)
            if not vendor_members and l.finding:
                l.finding.status = FindingStatus.open
        if not_online and not vendor_members:
            event(online_member, "not_online", "system",
                  f"Not found online at or below the catalog price, and no vendor serves "
                  f"{online_member.property.city or 'this city'}: " + ", ".join(l.name for l in not_online))
        for l in online_member.lines:
            op = matches[line_key(l)]
            l.unit_price_quoted, l.buy_url, l.buy_store, l.available = op.price, op.url, op.store, True
            l.note = (op.title or "")[:300] or None

    for m in members + ([online_member] if online_member and online_member not in members else []):
        m.approved_by, m.approved_at = approved_by, _now()
        m.estimate_total = round(sum(l.qty * l.unit_price_estimate for l in m.lines), 2)
        if not m.lines:
            m.status = PRStatus.cancelled
            event(m, PRStatus.cancelled.value, "system",
                  "Every item is cheaper or the same price online" if not m.buy_online else "Nothing to buy online")
            continue
        if m.buy_online:
            m.quoted_total = round(sum(l.qty * (l.unit_price_quoted or 0) for l in m.lines), 2)
            m.status = PRStatus.approved
            event(m, "buy_online", f"team:{approved_by}",
                  f"Same or lower price online ({m.quoted_total:g} vs catalog {m.estimate_total:g} {m.currency}). "
                  "Buy from the links, then mark it bought.")
        else:
            event(m, "approved", f"team:{approved_by}", why)
            dispatch_request(m)
    return pr


def confirm_order(pr: PurchaseRequest, by: str) -> PurchaseRequest:
    if pr.status != PRStatus.quote_review:
        raise ProcurementError(f"{pr.number} is {pr.status.value}; there's no vendor acceptance to confirm")
    pr.status = PRStatus.confirmed
    pr.approved_by, pr.approved_at = by, _now()
    _mark_findings(pr, FindingStatus.ordered, only_available=True)
    event(pr, PRStatus.confirmed.value, f"team:{by}", f"Order confirmed, {pr.quoted_total:g} {pr.currency}")
    from sqlalchemy.orm import object_session
    db = object_session(pr)
    for m in (group_members(db, pr) if db is not None else []):
        if m.id == pr.id or m.buy_online or m.status not in (PRStatus.sent, PRStatus.approved):
            continue
        if m.lines and all(l.available is False for l in m.lines):
            m.status = PRStatus.cancelled
            event(m, PRStatus.cancelled.value, "system", "Everything was supplied by other vendors")
            try:
                send_email(m.vendor.email or "", f"{m.number}: already supplied",
                           f"Thank you. The items on {m.number} have already been supplied by another vendor, "
                           f"so nothing is needed this time.\n\n{settings.company_name}")
            except ChannelError:
                pass
    if pr.channel != Channel.online_store:
        items = "\n".join(f"  - {l.name}: {l.qty:g} {l.unit} at {l.unit_price_quoted:g}" for l in pr.lines if l.available)
        try:
            send_email(pr.vendor.email or "", f"Order confirmed: {pr.number}",
                       f"Hello {pr.vendor.contact_name or pr.vendor.name},\n\nWe confirm order {pr.number}:\n\n{items}\n\n"
                       f"Total: {pr.quoted_total:g} {pr.currency}\nDeliver to: {pr.property.address or 'to be confirmed'}\n\n"
                       f"Please add the dispatch details here when you send it:\n{vendor_link(pr)}\n\n{settings.company_name}")
        except ChannelError:
            pass
    return pr


def decline_acceptance(db: Session, pr: PurchaseRequest, by: str, reason: Optional[str]) -> PurchaseRequest:
    """The team doesn't take this vendor's acceptance: the items go back to the other vendors still asked."""
    keys = {line_key(l) for l in pr.lines if l.available}
    pr.status = PRStatus.rejected
    event(pr, PRStatus.rejected.value, f"team:{by}", reason or "Not confirmed")
    freed = set()
    for m in group_members(db, pr):
        if m.id == pr.id or m.buy_online or m.status not in (PRStatus.sent, PRStatus.approved):
            continue
        for l in m.lines:
            if l.available is False and l.note == "Supplied by another vendor" and line_key(l) in keys:
                l.available, l.note = None, None
                freed.add(line_key(l))
        if freed:
            event(m, "reopened", "system", "Items are available to accept again")
    for l in pr.lines:
        if l.finding and line_key(l) not in freed and l.finding.status in (FindingStatus.requested, FindingStatus.ordered):
            l.finding.status = FindingStatus.open
    return pr


def _approve_best_price(db: Session, pr: PurchaseRequest, members: list[PurchaseRequest], by: str) -> PurchaseRequest:
    from .compare import ensure_online_checked
    note = ensure_online_checked(db, members)
    deadline = _now() + timedelta(hours=settings.vendor_reply_hours)
    for m in members:
        m.approved_by, m.approved_at, m.reply_by = by, _now(), deadline
        event(m, "approved", f"team:{by}", (note + ". " if note else "")
              + f"Asked for prices by {deadline.astimezone(IST):%d %b, %I:%M %p}")
        dispatch_request(m)
    return pr


def _online_request(db: Session, lead: PurchaseRequest, picks: list[tuple["PurchaseLine", object]], by: str) -> PurchaseRequest:
    """A "Buy online" request for (line, OnlinePrice) picks."""
    o = PurchaseRequest(number=_next_number(db), property=lead.property, vendor=online_vendor(db),
                        channel=Channel.online_store, status=PRStatus.approved, currency=lead.currency,
                        requested_by="agent", needed_by=lead.needed_by, group_id=lead.group_id, buy_online=True,
                        approved_by=by, approved_at=_now())
    for l, op in picks:
        o.lines.append(PurchaseLine(finding_id=l.finding_id, name=l.name, qty=l.qty, unit=l.unit, store_sku=l.store_sku,
                                    unit_price_estimate=l.unit_price_estimate, unit_price_quoted=op.price,
                                    buy_url=op.url, buy_store=op.store, available=True,
                                    note=(op.title or "")[:300] or None))
    o.estimate_total = round(sum(l.qty * l.unit_price_estimate for l in o.lines), 2)
    o.quoted_total = round(sum(l.qty * l.unit_price_quoted for l in o.lines), 2)
    db.add(o)
    db.flush()
    event(o, "buy_online", f"team:{by}", f"Cheapest online ({o.quoted_total:g} vs catalog {o.estimate_total:g} "
          f"{o.currency}). Buy from the links, then mark it bought.")
    return o


def decide(db: Session, pr: PurchaseRequest, by: str, choices: Optional[dict] = None,
           role: Optional[str] = None) -> PurchaseRequest:
    """Confirm the best-price plan (see _decide_plan), then save the order record and update the onboarding steps."""
    result = _decide_plan(db, pr, by, choices, role)
    automate(result, "confirmed")
    return result


def _decide_plan(db: Session, pr: PurchaseRequest, by: str, choices: Optional[dict] = None,
                 role: Optional[str] = None) -> PurchaseRequest:
    """Best price: give each item to the chosen (default: recommended) supplier and close the rest.
    choices: {item_key: "online" | <request id> | "none"} to override the recommendation.
    Above APPROVAL_ADMIN_ABOVE only an admin can decide; the decision is logged."""
    from .compare import options
    members = group_members(db, pr)
    vendor_members = [m for m in members if not m.buy_online]
    if not any(m.status in (PRStatus.sent, PRStatus.approved, PRStatus.quote_review) for m in vendor_members) \
            or not any(is_best_price(m) for m in vendor_members):
        raise ProcurementError("This buying plan has already been decided")
    total = max([m.quoted_total or 0 for m in vendor_members] + [pr.estimate_total or 0])
    level = _admin_gate(pr, role, total)
    record(pr, "admin" if level else "quote", "approved", by, amount=total)
    opts = options(db, members)
    choices = {str(k): str(v) for k, v in (choices or {}).items()}
    pick: dict[str, str] = {}
    for key, o in opts.items():
        c = choices.get(key, o["recommended"] or "none")
        valid = {"none"} | ({"online"} if o["online"] else set()) | {str(i) for i in o["vendors"]}
        if c not in valid:
            raise ProcurementError(f"{o['name']}: that supplier didn't offer it")
        pick[key] = c

    # 1. vendors who never replied
    for m in vendor_members:
        if m.status in (PRStatus.sent, PRStatus.approved):
            m.status = PRStatus.cancelled
            event(m, PRStatus.cancelled.value, f"team:{by}", "No reply before the decision")
            _notify(m, f"{m.number}: closed", f"Thank you. We've now chosen suppliers for {m.number}, so this request is closed.")
    # 2. vendors who replied: confirm what they won
    for m in vendor_members:
        if m.status != PRStatus.quote_review:
            continue
        won = [l for l in m.lines if l.available and pick.get(line_key(l)) == str(m.id)]
        for l in m.lines:
            if l.available and l not in won:
                l.available, l.note = False, "Another supplier was chosen"
        if won:
            m.quoted_total = round(sum(l.qty * l.unit_price_quoted for l in won), 2)
            confirm_order(m, by)
        else:
            m.status = PRStatus.cancelled
            event(m, PRStatus.cancelled.value, f"team:{by}", "Another supplier was chosen")
            _notify(m, f"{m.number}: not selected", f"Thank you for your prices on {m.number}. Another supplier was "
                    "chosen this time.")
    # 3. online
    lines_by_key = {}
    for m in members:
        for l in m.lines:
            lines_by_key.setdefault(line_key(l), l)
    picks = [(lines_by_key[k], opts[k]["online"]["op"]) for k, c in pick.items() if c == "online"]
    if picks:
        _online_request(db, vendor_members[0] if vendor_members else pr, picks, by)
    # 4. nothing chosen: back on the list
    for k, c in pick.items():
        l = lines_by_key.get(k)
        if c == "none" and l is not None and l.finding and l.finding.status == FindingStatus.requested:
            l.finding.status = FindingStatus.open
    return pr


def _notify(m: PurchaseRequest, subject: str, text: str) -> None:
    if m.channel == Channel.online_store:
        return
    try:
        send_email(m.vendor.email or "", subject, f"{text}\n\n{settings.company_name}")
    except ChannelError:
        pass


def dispatch_request(pr: PurchaseRequest) -> None:
    if pr.buy_online:
        return
    if pr.channel == Channel.online_store:
        place_online(pr)
    else:
        send_to_vendor(pr)


def mark_bought(pr: PurchaseRequest, by: str, order_id: Optional[str], total: Optional[float],
                note: Optional[str], tracking_number: Optional[str] = None) -> PurchaseRequest:
    """The team bought the online items from the links."""
    if not pr.buy_online or pr.status != PRStatus.approved:
        raise ProcurementError(f"{pr.number} isn't waiting to be bought online")
    if total is not None:
        if total <= 0:
            raise ProcurementError("Amount paid must be above 0")
        pr.quoted_total = round(total, 2)
    pr.external_order_id = order_id or pr.external_order_id
    if tracking_number:
        pr.tracking_number, pr.tracking_id = tracking_number.strip(), None
    pr.status = PRStatus.confirmed
    pr.sent_at = _now()
    _mark_findings(pr, FindingStatus.ordered)
    event(pr, PRStatus.confirmed.value, f"team:{by}",
          "Bought online" + (f", order {order_id}" if order_id else "") + f", {pr.quoted_total:g} {pr.currency}"
          + (f". {note}" if note else ""))
    return pr


def remind_vendor(pr: PurchaseRequest) -> bool:
    """Send the vendor the same request again, marked as a reminder. True if it went out."""
    subject, body = _message(pr)
    sent = []
    if pr.channel in (Channel.email, Channel.email_and_whatsapp) and pr.vendor.email:
        try:
            send_email(pr.vendor.email, f"Reminder: {subject}", "A reminder, in case you missed it.\n\n" + body)
            sent.append("email")
        except ChannelError:
            pass
    if pr.channel in (Channel.whatsapp, Channel.email_and_whatsapp) and pr.vendor.whatsapp:
        try:
            send_whatsapp(pr.vendor.whatsapp, "Reminder: " + body,
                          [pr.vendor.contact_name or pr.vendor.name, pr.number, vendor_link(pr)])
            sent.append("whatsapp")
        except ChannelError:
            pass
    event(pr, "reminder", "agent", f"Reminder sent by {' and '.join(sent)}" if sent else "Reminder could not be sent")
    return bool(sent)


def resend(pr: PurchaseRequest, actor: str) -> PurchaseRequest:
    if pr.buy_online:
        raise ProcurementError(f"{pr.number} is bought online from the links; nothing to send")
    if pr.status not in (PRStatus.approved, PRStatus.sent):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; nothing to resend")
    event(pr, "resend", actor)
    dispatch_request(pr)
    return pr


def reject(pr: PurchaseRequest, by: str, reason: Optional[str]) -> PurchaseRequest:
    """Rejecting a draft rejects the whole plan (every vendor's copy)."""
    if pr.status not in (PRStatus.pending_approval, PRStatus.quote_review):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; it can't be rejected now")
    if settings.require_reject_reason and not (reason or "").strip():
        raise ProcurementError("Say why you're rejecting it")
    from sqlalchemy.orm import object_session
    db = object_session(pr)
    step = "quote" if pr.status == PRStatus.quote_review else "plan"
    record(pr, step, "rejected", by, reason, pr.quoted_total or pr.estimate_total)
    pr.rejection_reason = (reason or "").strip() or None
    if pr.status == PRStatus.quote_review and db is not None:
        return decline_acceptance(db, pr, by, reason)
    targets = [m for m in group_members(db, pr) if m.status == PRStatus.pending_approval] \
        if db is not None and pr.status == PRStatus.pending_approval else [pr]
    for m in targets:
        m.status = PRStatus.rejected
        m.rejection_reason = (reason or "").strip() or None
        event(m, PRStatus.rejected.value, f"team:{by}", reason)
    for m in targets:
        _reopen_unless_covered(m)
    return pr


def cancel(pr: PurchaseRequest, by: str, reason: Optional[str]) -> PurchaseRequest:
    if pr.status in (PRStatus.dispatched, PRStatus.delivered, PRStatus.installed, PRStatus.cancelled, PRStatus.rejected):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; it can't be cancelled now")
    was_out = pr.status in (PRStatus.sent, PRStatus.quote_review, PRStatus.confirmed)
    pr.status = PRStatus.cancelled
    _reopen_unless_covered(pr)
    event(pr, PRStatus.cancelled.value, by, reason)
    record(pr, "order", "cancelled", by.removeprefix("team:"), reason, pr.quoted_total or pr.estimate_total)
    if was_out and pr.channel != Channel.online_store and not pr.buy_online:
        try:
            send_email(pr.vendor.email or "", f"Cancelled: {pr.number}",
                       f"Please cancel purchase request {pr.number}. {reason or ''}\n\n{settings.company_name}")
        except ChannelError:
            pass
    return pr


# ---------------------------------------------------------------- vendor accepts at catalog price

def line_key(l: PurchaseLine) -> str:
    return f"f{l.finding_id}" if l.finding_id else l.name.strip().lower()


def accept(pr: PurchaseRequest, line_ids: list[int], eta: Optional[str], note: Optional[str], actor: str,
           prices: Optional[dict] = None) -> PurchaseRequest:
    """The vendor accepts the items they can supply (at their own price if given, else the catalog
    price); the rest are declined. First to accept wins: the same items are taken off the other
    vendors' lists. The team then confirms the order."""
    prices = {int(k): float(v) for k, v in (prices or {}).items() if v is not None}
    if any(v <= 0 for v in prices.values()):
        raise ProcurementError("Prices must be above 0")
    if pr.buy_online or pr.status not in (PRStatus.sent, PRStatus.approved):
        raise ProcurementError(f"{pr.number} is {pr.status.value}; it can't be accepted now")
    open_lines = [l for l in pr.lines if l.available is None]
    if not open_lines:
        raise ProcurementError("Every item on this request has already been taken by another supplier")
    want = set(line_ids)
    unknown = want - {l.id for l in pr.lines}
    if unknown:
        raise ProcurementError(f"Lines {sorted(unknown)} are not on {pr.number}")
    taken_now = want - {l.id for l in open_lines}
    if taken_now:
        names = [l.name for l in pr.lines if l.id in taken_now]
        raise ProcurementError(f"Already supplied by another vendor: {', '.join(names)}. Reload the page.")
    for l in open_lines:
        if l.id in want:
            l.available, l.unit_price_quoted = True, prices.get(l.id, l.unit_price_estimate)
        else:
            l.available, l.note = False, "Can't supply"
    accepted = [l for l in pr.lines if l.available]
    pr.quoted_total = round(sum(l.qty * l.unit_price_quoted for l in accepted), 2)
    pr.eta = eta or pr.eta
    pr.vendor_note = note
    declined = [l.name for l in open_lines if l.id not in want]

    from sqlalchemy.orm import object_session
    db = object_session(pr)
    if is_best_price(pr):
        if accepted:
            pr.status = PRStatus.quote_review
            own = [l.name for l in accepted if l.unit_price_quoted != l.unit_price_estimate]
            event(pr, "replied", actor, f"Prices for {len(accepted)} item(s), {pr.quoted_total:g} {pr.currency}"
                  + (f" (own price for {', '.join(own)})" if own else " at our prices")
                  + (f"; can't supply: {', '.join(declined)}" if declined else "") + (f". {note}" if note else ""))
        else:
            pr.status = PRStatus.cancelled
            event(pr, PRStatus.cancelled.value, actor, "Can't supply any of the items" + (f". {note}" if note else ""))
        return pr
    others = [m for m in group_members(db, pr) if m.id != pr.id] if db is not None else []
    if accepted:
        pr.status = PRStatus.quote_review
        own = [l.name for l in accepted if l.unit_price_quoted != l.unit_price_estimate]
        above = sum(l.qty * l.unit_price_estimate for l in accepted)
        event(pr, "accepted", actor, f"Accepted {len(accepted)} item(s) for {pr.quoted_total:g} {pr.currency}"
              + (f" (own price for {', '.join(own)})" if own else " at catalog price")
              + (f"; can't supply: {', '.join(declined)}" if declined else "") + (f". {note}" if note else ""))
        event(pr, PRStatus.quote_review.value, "system", "Waiting for the team to confirm the order"
              + (f". {pr.quoted_total - above:+g} {pr.currency} vs catalog price" if own else ""))
        keys = {line_key(l) for l in accepted}
        for m in others:
            if m.buy_online or m.status not in (PRStatus.sent, PRStatus.approved):
                continue
            hit = [l for l in m.lines if l.available is None and line_key(l) in keys]
            for l in hit:
                l.available, l.note = False, f"Supplied by another vendor"
            if hit:
                event(m, "taken", "system", f"Taken by another vendor: {', '.join(l.name for l in hit)}")
    else:
        pr.status = PRStatus.cancelled
        event(pr, PRStatus.cancelled.value, actor, "Can't supply any of the items" + (f". {note}" if note else ""))

    # Items nobody else can still accept go back on the list.
    still_open = {line_key(l) for m in others if m.status in (PRStatus.sent, PRStatus.approved) and not m.buy_online
                  for l in m.lines if l.available is None}
    reopened = []
    for l in pr.lines:
        if l.available is False and l.note == "Can't supply" and l.finding and line_key(l) not in still_open \
                and l.finding.status == FindingStatus.requested:
            l.finding.status = FindingStatus.open
            reopened.append(l.name)
    if reopened:
        event(pr, "back_on_list", "system", f"No other vendor left to supply: {', '.join(reopened)}. Back on the list.")
    return pr


def apply_quote(pr: PurchaseRequest, lines: list[dict], eta: Optional[str], note: Optional[str], actor: str) -> PurchaseRequest:
    """Older quote format: available lines are accepted at the catalog price (any price sent is ignored)."""
    return accept(pr, [q["line_id"] for q in lines if q.get("available", True)], eta, note, actor)


# Confirming happens through accept() (vendors) or mark_bought() (online), never by a plain status change.
FLOW = {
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
    if tracking_number and tracking_number != pr.tracking_number:
        pr.tracking_id, pr.tracking_status = None, None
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


def _reopen_unless_covered(pr: PurchaseRequest) -> None:
    """Put this request's items back on the list, unless another vendor in the comparison still has them."""
    from sqlalchemy.orm import object_session
    db = object_session(pr)
    others = [m for m in group_members(db, pr) if m.id != pr.id and m.status not in CLOSED] if db else []
    covered = {l.finding_id for m in others for l in m.lines if l.available is not False}
    for l in pr.lines:
        if l.finding and l.finding_id not in covered and l.finding.status in (FindingStatus.requested, FindingStatus.ordered):
            l.finding.status = FindingStatus.open


def _mark_findings(pr: PurchaseRequest, status: FindingStatus, only_available: bool = False) -> None:
    for l in pr.lines:
        if not l.finding:
            continue
        if only_available and l.available is False:
            continue
        l.finding.status = status
        