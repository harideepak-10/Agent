
"""
Purchasing: turn findings into purchase requests, use selected marketplace prices
for online purchases, and track items to installation.

best_price:
1. Draft requests for available vendors.
2. Check online marketplace prices.
3. Let the team select a vendor or marketplace directly.
4. Create confirmed vendor orders or online purchase requests using the selected marketplace price.

first_accept:
1. Draft requests for available vendors.
2. Team approves the requests.
3. Vendors accept the items they can supply.
4. Team confirms or declines vendor acceptance.
5. Online items are bought from their product links.
6. confirmed -> dispatched -> delivered -> installed

Cancel: any time before dispatched.
Reject: before approval.
"""
from __future__ import annotations

import logging
import math
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..channels import ChannelError, send_email, send_whatsapp
from ..config import settings
from ..marketplaces import country_code, currency_for
from ..models import (
    ApprovalRecord,
    Channel,
    Finding,
    FindingStatus,
    PRStatus,
    Property,
    PurchaseLine,
    PurchaseRequest,
    TrackingEvent,
    Vendor,
)
from ..stores import STATUS_MAP, StoreError, get_store
from . import notify
from .online_purchase import allocate_quantities, split_finding_status

log = logging.getLogger(__name__)


class ProcurementError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


_SNAPSHOT_ON = {
    "confirmed": "confirmed",
    "delivered": "delivered",
    "installed": "installed",
}

_SYNC_ON = {"dispatched", "cancelled", "rejected"}


def automate(pr: PurchaseRequest, reason: Optional[str] = None) -> None:
    """Synchronize onboarding and order-record automation."""
    from sqlalchemy.orm import object_session

    db = object_session(pr)
    prop = pr.property if db is not None else None

    if db is None or prop is None:
        return

    try:
        db.flush()
    except Exception:
        log.exception("could not flush before automation for %s", pr.number)
        return

    from . import onboarding, order_doc

    onboarding.sync_property(db, prop)

    if reason:
        order_doc.record_event(db, prop, reason)


def event(
    pr: PurchaseRequest,
    status: str,
    actor: str,
    note: Optional[str] = None,
) -> None:
    pr.events.append(
        TrackingEvent(
            status=status,
            actor=actor,
            note=note,
            at=_now(),
        )
    )

    notify.on_event(pr, status, actor, note)

    if status in _SNAPSHOT_ON:
        automate(pr, _SNAPSHOT_ON[status])
    elif status in _SYNC_ON:
        automate(pr)


# ---------------------------------------------------------------- approval rules


def record(
    pr: PurchaseRequest,
    step: str,
    decision: str,
    by: str,
    reason: Optional[str] = None,
    amount: Optional[float] = None,
) -> None:
    """Add a line to the permanent approval history."""
    pr.approvals.append(
        ApprovalRecord(
            step=step,
            decision=decision,
            by=by,
            reason=reason,
            amount=amount,
            currency=pr.currency,
            at=_now(),
        )
    )


def needs_admin(total: Optional[float]) -> bool:
    return (
        settings.approval_admin_above > 0
        and (total or 0) > settings.approval_admin_above
    )


def currency_for_property(prop: Property) -> str:
    from .order_doc import region_code

    code = region_code(prop)

    if code == settings.market_country:
        return settings.currency

    return currency_for(code, settings.market_country)


def _admin_gate(
    pr: PurchaseRequest,
    role: Optional[str],
    total: Optional[float],
) -> bool:
    admin_level = bool(pr.requires_admin) or needs_admin(total)

    if admin_level and role is not None and role != "admin":
        raise ProcurementError(
            f"{pr.number} is {total or 0:g} {pr.currency}, "
            f"above the {settings.approval_admin_above:g} limit: "
            "an admin has to approve it"
        )

    return admin_level


def _check_gaps(db: Session, prs: list[PurchaseRequest]) -> None:
    if not prs:
        return

    try:
        from .order_doc import check_plan

        check_plan(db, prs[0])
    except Exception as exc:
        log.warning(
            "gap check failed for %s: %s",
            prs[0].number,
            exc,
        )


def vendor_link(pr: PurchaseRequest) -> str:
    return f"{settings.public_base_url}/vendor/r/{pr.vendor_token}"


# ---------------------------------------------------------------- creating requests


def _next_number(db: Session) -> str:
    """
    Generate the next available purchase request number.

    Uses the highest existing sequence number rather than counting rows.
    A PostgreSQL transaction-level advisory lock prevents concurrent
    requests from generating the same number.
    """
    year = _now().year
    prefix = f"PR-{year}-"

    # Serialize number generation across application instances on PostgreSQL.
    # The lock is held until the current transaction commits or rolls back.
    bind = db.get_bind()

    if bind.dialect.name == "postgresql":
        db.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtext(:lock_name)"
                ")"
            ),
            {"lock_name": f"purchase_request_number_{year}"},
        )

    existing_numbers = db.scalars(
        select(PurchaseRequest.number).where(
            PurchaseRequest.number.like(f"{prefix}%")
        )
    ).all()

    highest = 0

    for number in existing_numbers:
        try:
            sequence = int(number[len(prefix):])
            highest = max(highest, sequence)
        except (ValueError, TypeError):
            continue

    return f"{prefix}{highest + 1:04d}"


def pick_vendor(
    db: Session,
    category: str,
    city: Optional[str],
) -> Optional[Vendor]:
    vendors = db.scalars(
        select(Vendor)
        .where(Vendor.active.is_(True))
        .order_by(Vendor.priority, Vendor.id)
    ).all()

    city_l = (city or "").strip().lower()

    for vendor in vendors:
        categories = [
            category_name.lower()
            for category_name in (vendor.categories or [])
        ]

        if "*" not in categories and category.lower() not in categories:
            continue

        cities = [
            city_name.lower()
            for city_name in (vendor.cities or [])
        ]

        if cities and city_l not in cities:
            continue

        return vendor

    return None


def vendors_for(
    db: Session,
    prop: Property,
    categories: set[str],
    quoting_only: bool = False,
    include_all_cities: bool = False,
) -> list[Vendor]:
    """Return active category-matching vendors, optionally across all cities."""
    city = (prop.city or "").strip().lower()
    out = []

    vendors = db.scalars(
        select(Vendor)
        .where(Vendor.active.is_(True))
        .order_by(Vendor.priority, Vendor.id)
    )

    for vendor in vendors:
        if quoting_only and vendor.channel == Channel.online_store:
            continue

        cities = [
            city_name.lower()
            for city_name in (vendor.cities or [])
        ]

        # Best-price buying plans are comparison workflows: show every
        # category-matching vendor, including vendors registered in other
        # cities. First-accept workflows retain the property's city filter.
        if not include_all_cities and cities and city not in cities:
            continue

        # In best-price mode the user explicitly compares every active
        # registered supplier, including suppliers from other cities and
        # suppliers whose category labels do not exactly match the catalog's
        # category wording. The team makes the final per-item selection.
        # Keep category filtering for first_accept, where requests are sent
        # only to local suppliers that serve the item's category.
        if not include_all_cities:
            vendor_categories = [
                category.lower().strip()
                for category in (vendor.categories or ["*"])
            ]

            if "*" not in vendor_categories and not any(
                category.lower().strip() in vendor_categories
                for category in categories
            ):
                continue

        out.append(vendor)

    return out


def create_request(
    db: Session,
    prop: Property,
    vendor: Vendor,
    findings: list[Finding],
    requested_by: str,
    needed_by: Optional[datetime] = None,
    notes: Optional[str] = None,
    group_id: Optional[str] = None,
    check_open: bool = True,
    buy_online: bool = False,
) -> PurchaseRequest:
    if not vendor.active and not buy_online and vendor.notes != ONLINE_MARK:
        raise ProcurementError(f"Vendor {vendor.name} is inactive")

    bad = [
        finding.id
        for finding in findings
        if (
            finding.property_id != prop.id
            or (
                check_open
                and finding.status != FindingStatus.open
            )
        )
    ]

    if bad:
        raise ProcurementError(
            f"Findings {bad} are not open findings of this property"
        )

    pr = PurchaseRequest(
        number=_next_number(db),
        property=prop,
        vendor=vendor,
        channel=vendor.channel,
        status=PRStatus.pending_approval,
        currency=currency_for_property(prop),
        requested_by=requested_by,
        needed_by=needed_by,
        notes=notes,
        group_id=group_id or uuid.uuid4().hex,
        buy_online=buy_online,
    )

    for finding in findings:
        pr.lines.append(
            PurchaseLine(
                finding_id=finding.id,
                name=finding.name,
                qty=finding.shortfall_qty,
                unit=(
                    finding.catalog_item.unit
                    if finding.catalog_item
                    else "pcs"
                ),
                store_sku=(
                    finding.catalog_item.store_sku
                    if finding.catalog_item
                    else None
                ),
                unit_price_estimate=finding.unit_price_estimate,
            )
        )

        finding.status = FindingStatus.requested

    pr.estimate_total = round(
        sum(
            line.qty * line.unit_price_estimate
            for line in pr.lines
        ),
        2,
    )

    pr.requires_admin = needs_admin(pr.estimate_total)

    event(
        pr,
        PRStatus.pending_approval.value,
        requested_by,
        f"{len(pr.lines)} item(s) "
        + (
            "to check online"
            if buy_online
            else f"for {vendor.name}"
        )
        + f", catalog price {pr.estimate_total:g} {pr.currency}",
    )

    if pr.requires_admin:
        event(
            pr,
            "needs_admin",
            "system",
            f"{pr.estimate_total:g} {pr.currency} is above "
            f"the {settings.approval_admin_above:g} limit: "
            "an admin has to approve it",
        )

    db.add(pr)
    db.flush()

    return pr


ONLINE_MARK = "system:online"


def online_vendor(db: Session) -> Vendor:
    """Hidden stand-in vendor for online purchases."""
    vendor = db.scalar(
        select(Vendor).where(Vendor.notes == ONLINE_MARK)
    )

    if not vendor:
        vendor = Vendor(
            name="Online stores",
            channel=Channel.online_store,
            active=False,
            categories=["*"],
            cities=[],
            priority=999,
            notes=ONLINE_MARK,
        )

        db.add(vendor)
        db.flush()

    return vendor


def _foreign_india_demo(prop: Property) -> bool:
    return settings.purchasing_market_override == "IN" and (
        country_code(prop.country, settings.market_country) != "IN" or currency_for_property(prop) != "INR"
    )


def _india_reference_draft(db: Session, prop: Property, lines: list[PurchaseLine], by: str,
                           needed_by=None) -> PurchaseRequest:
    """Create a fresh online-only India demo plan, with no copied foreign prices."""
    request = PurchaseRequest(
        number=_next_number(db), property=prop, vendor=online_vendor(db),
        channel=Channel.online_store, status=PRStatus.pending_approval,
        currency="INR", requested_by=by, needed_by=needed_by,
        group_id=uuid.uuid4().hex, buy_online=False, pricing="best_price",
        gap_report={"india_reference_prices": True}, estimate_total=0,
    )
    for line in lines:
        request.lines.append(PurchaseLine(
            finding=line.finding, name=line.name, qty=line.qty, unit=line.unit,
            store_sku=line.store_sku, unit_price_estimate=0,
        ))
        if line.finding:
            line.finding.status = FindingStatus.requested
    db.add(request)
    db.flush()
    event(request, PRStatus.pending_approval.value, f"team:{by}",
          "Fresh Indian marketplace prices required before confirmation.")
    return request


def recompare_india(db: Session, pr: PurchaseRequest, by: str) -> PurchaseRequest:
    """Replace only a not-yet-purchased foreign comparison after successful repricing."""
    from .compare import check_online

    if settings.purchasing_market_override != "IN" or pr.currency == "INR":
        raise ProcurementError("India repricing is only for older non-INR demo plans.")
    db.refresh(pr, with_for_update=True)
    active = [m for m in group_members(db, pr) if m.status not in CLOSED]
    if pr.buy_online and pr.status == PRStatus.approved:
        targets = [pr]
    elif pr.status == PRStatus.pending_approval and active and all(
        m.status == PRStatus.pending_approval and not m.buy_online and not m.sent_at for m in active
    ):
        targets = active
    else:
        raise ProcurementError("Only unpurchased approved online requests or unsent draft plans can be repriced.")
    if any(m.currency == "INR" or m.external_order_id or m.shipments or m.tracking_id or m.tracking_number
           for m in targets):
        raise ProcurementError("A recorded order or shipment cannot be repriced.")
    lines = {}
    for member in targets:
        for line in member.lines:
            if line.available is not False:
                key = line_key(line)
                if key in lines and lines[key].qty != line.qty:
                    raise ProcurementError("Draft quantities differ. Review the plan before repricing.")
                lines.setdefault(key, line)
    if not lines:
        raise ProcurementError("No unpurchased products to reprice.")
    if any(l.finding and l.finding.status not in (FindingStatus.requested, FindingStatus.open) for l in lines.values()):
        raise ProcurementError("A product is already ordered or resolved. Review the existing request before repricing.")
    target_ids = [m.id for m in targets]
    # Do not split already partially fulfilled findings into another group.
    finding_ids = {l.finding_id for l in lines.values() if l.finding_id is not None}
    extra = db.scalar(select(PurchaseLine.id).join(PurchaseRequest).where(
        PurchaseRequest.property_id == pr.property_id,
        PurchaseRequest.id.notin_(target_ids),
        PurchaseRequest.status.notin_(CLOSED),
        PurchaseLine.finding_id.in_(finding_ids),
        PurchaseLine.available.is_not(False),
    ).limit(1)) if finding_ids else None
    if extra is not None:
        raise ProcurementError("Some items overlap another active or purchased request. Review those orders before repricing.")
    draft = _india_reference_draft(db, pr.property, list(lines.values()), by, pr.needed_by)
    # If the search fails, the transaction rolls back and the old plan is untouched.
    check_online(db, draft)
    for member in targets:
        member.status = PRStatus.cancelled
        reason = f"Replaced by {draft.number} for fresh India pricing; no purchase recorded."
        record(member, "india_reprice", "cancelled", by, reason=reason)
        event(member, PRStatus.cancelled.value, f"team:{by}", reason)
    _check_gaps(db, [draft])
    return draft


def create_group(
    db: Session,
    prop: Property,
    vendors: list[Vendor],
    findings: list[Finding],
    requested_by: str,
) -> list[PurchaseRequest]:
    """Draft the same items at catalog prices for every vendor."""
    bad = [
        finding.id
        for finding in findings
        if (
            finding.property_id != prop.id
            or finding.status != FindingStatus.open
        )
    ]

    if bad:
        raise ProcurementError(
            f"Findings {bad} are not open findings of this property"
        )

    if _foreign_india_demo(prop):
        # A foreign catalog/vendor price has no exchange-rate provenance. Use
        # fresh India online prices only, without altering the catalog or address.
        lines = [PurchaseLine(finding=f, name=f.name, qty=f.shortfall_qty,
                    unit=f.catalog_item.unit if f.catalog_item else "pcs",
                    store_sku=f.catalog_item.store_sku if f.catalog_item else None,
                    unit_price_estimate=0) for f in findings]
        return [_india_reference_draft(db, prop, lines, requested_by)]

    group_id = uuid.uuid4().hex

    if not vendors:
        # Keep a no-local-vendor plan in the comparison workflow. It must not
        # be treated as an already-selected online order: the team still needs
        # to review marketplace prices and choose a source after approval.
        request = create_request(
            db,
            prop,
            online_vendor(db),
            findings,
            requested_by,
            group_id=group_id,
            check_open=False,
            buy_online=False,
        )
        request.pricing = "best_price"
        return [request]

    prs = [
        create_request(
            db,
            prop,
            vendor,
            findings,
            requested_by,
            group_id=group_id,
            check_open=False,
        )
        for vendor in vendors
    ]

    mode = (
        "best_price"
        if settings.pricing_mode == "best_price"
        else "first_accept"
    )

    for pr in prs:
        pr.pricing = mode

    if len(prs) > 1:
        for pr in prs:
            event(
                pr,
                "group",
                "system",
                f"Same items for {len(prs)} vendors: "
                + ", ".join(vendor.name for vendor in vendors),
            )

    return prs


create_comparison = create_group


def group_members(
    db: Session,
    pr: PurchaseRequest,
) -> list[PurchaseRequest]:
    if not pr.group_id:
        return [pr]

    return list(
        db.scalars(
            select(PurchaseRequest)
            .where(PurchaseRequest.group_id == pr.group_id)
            .order_by(PurchaseRequest.id)
        )
    )


def lock_group_members(db: Session, pr: PurchaseRequest) -> list[PurchaseRequest]:
    """Serialize confirmation and comparison writes across all sibling requests."""
    db.flush()
    where = PurchaseRequest.group_id == pr.group_id if pr.group_id else PurchaseRequest.id == pr.id
    return list(db.scalars(select(PurchaseRequest).where(where).order_by(PurchaseRequest.id)
                           .with_for_update().execution_options(populate_existing=True)))


CLOSED = (PRStatus.cancelled, PRStatus.rejected)


def auto_requests(
    db: Session,
    prop: Property,
    requested_by: str = "agent",
) -> tuple[list[PurchaseRequest], list[Finding]]:
    created, no_price = _draft_requests(
        db,
        prop,
        requested_by,
    )

    _check_gaps(db, created)

    return created, no_price


def _draft_requests(
    db: Session,
    prop: Property,
    requested_by: str = "agent",
) -> tuple[list[PurchaseRequest], list[Finding]]:
    open_findings = list(
        db.scalars(
            select(Finding).where(
                Finding.property_id == prop.id,
                Finding.status == FindingStatus.open,
            )
        )
    )

    if not open_findings:
        return [], []

    if _foreign_india_demo(prop):
        return create_group(db, prop, [], open_findings, requested_by), []

    no_price = [
        finding
        for finding in open_findings
        if (
            not finding.unit_price_estimate
            or finding.unit_price_estimate <= 0
        )
    ]

    usable = [
        finding
        for finding in open_findings
        if finding not in no_price
    ]

    if not usable:
        return [], no_price

    categories = {
        finding.category
        for finding in usable
    }

    vendors = vendors_for(
        db,
        prop,
        categories,
        quoting_only=True,
        include_all_cities=(settings.pricing_mode == "best_price"),
    )

    if not vendors:
        stores = [
            vendor
            for vendor in vendors_for(db, prop, categories)
            if vendor.channel == Channel.online_store
        ]

        if stores:
            return [
                create_request(
                    db,
                    prop,
                    stores[0],
                    usable,
                    requested_by,
                )
            ], no_price

    return create_group(
        db,
        prop,
        vendors,
        usable,
        requested_by,
    ), no_price


# ---------------------------------------------------------------- approval & sending


IST = timezone(timedelta(hours=5, minutes=30))


def is_best_price(pr: PurchaseRequest) -> bool:
    return (
        (pr.pricing or "first_accept") == "best_price"
        and not pr.buy_online
    )


def _by(pr: PurchaseRequest) -> str:
    return (
        f" by {pr.reply_by.astimezone(IST):%d %b, %I:%M %p}"
        if pr.reply_by
        else ""
    )


def _message(pr: PurchaseRequest) -> tuple[str, str]:
    prop = pr.property

    lines = "\n".join(
        f"  - {line.name}: {line.qty:g} {line.unit} "
        f"at {line.unit_price_estimate:g} each = "
        f"{line.qty * line.unit_price_estimate:g} {pr.currency}"
        for line in pr.lines
    )

    needed = (
        f"\nNeeded by: {pr.needed_by:%d %b %Y}"
        if pr.needed_by
        else ""
    )

    subject = (
        f"Purchase request {pr.number} from {settings.company_name}"
    )

    body = (
        f"Hello {pr.vendor.contact_name or pr.vendor.name},\n\n"
        f"{settings.company_name} would like to buy the following "
        f"for a property in {prop.city or 'your area'}:\n\n"
        f"{lines}\n\n"
        f"Total: {pr.estimate_total:g} {pr.currency}\n\n"
        f"Deliver to: {prop.address or 'to be confirmed'}"
        f"{f' (site contact: {prop.site_contact_name}, {prop.site_contact_phone})' if prop.site_contact_phone else ''}"
        f"{needed}\n\n"
        + (
            f"These are our target prices. Please open this link{_by(pr)} "
            "and accept them or enter your own price, and untick anything "
            "you can't supply. The best price gets the order; "
            f"we'll confirm with you:\n{vendor_link(pr)}\n\n"
            if is_best_price(pr)
            else
            "These are our fixed prices. Please open this link and accept "
            "the items you can supply (the first supplier to accept gets "
            "the order), and later add the dispatch details:\n"
            f"{vendor_link(pr)}\n\n"
        )
        + f"Thank you,\n{settings.company_name}"
    )

    return subject, body


def send_to_vendor(pr: PurchaseRequest) -> None:
    subject, body = _message(pr)

    errors = []
    sent = []

    if pr.channel in (
        Channel.email,
        Channel.email_and_whatsapp,
    ):
        try:
            send_email(pr.vendor.email or "", subject, body)
            sent.append("email")
        except ChannelError as exc:
            errors.append(str(exc))

    if pr.channel in (
        Channel.whatsapp,
        Channel.email_and_whatsapp,
    ):
        try:
            send_whatsapp(
                pr.vendor.whatsapp or "",
                body,
                [
                    pr.vendor.contact_name or pr.vendor.name,
                    pr.number,
                    vendor_link(pr),
                ],
            )
            sent.append("whatsapp")
        except ChannelError as exc:
            errors.append(str(exc))

    if sent:
        pr.status = PRStatus.sent
        pr.sent_at = _now()

        event(
            pr,
            PRStatus.sent.value,
            "system",
            f"Sent by {' and '.join(sent)}"
            + (
                f". Not sent: {'; '.join(errors)}"
                if errors
                else ""
            ),
        )
    else:
        pr.status = PRStatus.approved

        event(
            pr,
            "send_failed",
            "system",
            "; ".join(errors)
            + f". Share this link with the vendor: {vendor_link(pr)}",
        )


def place_online(pr: PurchaseRequest) -> None:
    prop = pr.property

    items = [
        {
            "sku": line.store_sku,
            "name": line.name,
            "qty": line.qty,
        }
        for line in pr.lines
    ]

    shipping = {
        "name": (
            prop.site_contact_name
            or prop.owner_name
            or prop.name
        ),
        "phone": (
            prop.site_contact_phone
            or prop.owner_phone
        ),
        "address": prop.address,
    }

    try:
        result = get_store().place_order(
            pr.number,
            items,
            shipping,
        )
    except StoreError as exc:
        pr.status = PRStatus.approved
        event(pr, "send_failed", "system", str(exc))
        return

    pr.external_order_id = str(
        result.get("id")
        or result.get("order_id")
        or ""
    )

    if result.get("total") is not None:
        pr.quoted_total = float(result["total"])

    pr.status = PRStatus.confirmed
    pr.sent_at = _now()

    for line in pr.lines:
        if line.finding:
            line.finding.status = FindingStatus.ordered

    event(
        pr,
        PRStatus.confirmed.value,
        "store",
        f"Order placed online: {pr.external_order_id}",
    )


def approve(
    db: Session,
    pr: PurchaseRequest,
    approved_by: str,
    role: Optional[str] = None,
) -> PurchaseRequest:
    result = _approve_plan(
        db,
        pr,
        approved_by,
        role,
    )

    automate(result, "plan_approved")

    return result


def _approve_plan(
    db: Session,
    pr: PurchaseRequest,
    approved_by: str,
    role: Optional[str] = None,
) -> PurchaseRequest:
    """Existing approval flow retained for first_accept and legacy requests."""
    if pr.status == PRStatus.quote_review:
        if is_best_price(pr):
            return decide(
                db,
                pr,
                approved_by,
                {},
                role,
            )

        total = pr.quoted_total or pr.estimate_total
        level = _admin_gate(pr, role, total)

        record(
            pr,
            "admin" if level else "quote",
            "approved",
            approved_by,
            amount=total,
        )

        return confirm_order(pr, approved_by)

    if pr.status != PRStatus.pending_approval:
        raise ProcurementError(
            f"{pr.number} is {pr.status.value}; "
            "only pending requests can be approved"
        )

    level = _admin_gate(
        pr,
        role,
        pr.estimate_total,
    )

    try:
        from .order_doc import blocking_reason, check_plan

        blocked = blocking_reason(check_plan(db, pr))
    except Exception as exc:
        log.exception("gap check failed for %s", pr.number)
        raise ProcurementError(
            "The buying plan could not be checked against the property checklist. "
            "Approval was stopped; please retry or contact an administrator."
        ) from exc

    if blocked:
        raise ProcurementError(blocked)

    record(
        pr,
        "admin" if level else "plan",
        "approved",
        approved_by,
        amount=pr.estimate_total,
    )

    members = [
        member
        for member in group_members(db, pr)
        if member.status == PRStatus.pending_approval
    ]

    if any(is_best_price(member) for member in members):
        return _approve_best_price(
            db,
            pr,
            members,
            approved_by,
        )

    from .compare import online_matches

    matches, why = online_matches(db, members)

    vendor_members = [
        member
        for member in members
        if not member.buy_online
    ]

    online_member = next(
        (
            member
            for member in members
            if member.buy_online
        ),
        None,
    )

    if matches and not online_member:
        lead = vendor_members[0]

        online_member = PurchaseRequest(
            number=_next_number(db),
            property=lead.property,
            vendor=online_vendor(db),
            channel=Channel.online_store,
            status=PRStatus.pending_approval,
            currency=lead.currency,
            requested_by="agent",
            needed_by=lead.needed_by,
            group_id=lead.group_id,
            buy_online=True,
            requires_admin=lead.requires_admin,
        )

        for line in lead.lines:
            if line_key(line) in matches:
                online_member.lines.append(
                    PurchaseLine(
                        finding_id=line.finding_id,
                        name=line.name,
                        qty=line.qty,
                        unit=line.unit,
                        store_sku=line.store_sku,
                        unit_price_estimate=line.unit_price_estimate,
                    )
                )

        db.add(online_member)
        db.flush()

    for member in vendor_members:
        for line in [
            line
            for line in member.lines
            if line_key(line) in matches
        ]:
            member.lines.remove(line)

    if online_member:
        not_online = [
            line
            for line in online_member.lines
            if line_key(line) not in matches
        ]

        # If no local vendor is available, keep unmatched items in the
        # approved request. They can still be sourced manually and recorded
        # through the normal "Mark bought" action. Removing them here used
        # to reopen the findings and send the property back to "Needs buying".
        if vendor_members:
            for line in not_online:
                online_member.lines.remove(line)

        if not_online and not vendor_members:
            event(
                online_member,
                "not_online",
                "system",
                "No same-or-lower-price online match was found for: "
                + ", ".join(line.name for line in not_online)
                + ". These items remain in the approved request and can be "
                  "sourced manually at the team's discretion.",
            )

        for line in online_member.lines:
            op = matches.get(line_key(line))
            if op is None:
                continue

            line.unit_price_quoted = op.price
            line.buy_url = op.url
            line.buy_store = op.store
            line.available = True
            line.note = (op.title or "")[:300] or None

    for member in (
        members
        + (
            [online_member]
            if online_member and online_member not in members
            else []
        )
    ):
        member.approved_by = approved_by
        member.approved_at = _now()

        member.estimate_total = round(
            sum(
                line.qty * line.unit_price_estimate
                for line in member.lines
            ),
            2,
        )

        if not member.lines:
            member.status = PRStatus.cancelled

            event(
                member,
                PRStatus.cancelled.value,
                "system",
                (
                    "Every item is cheaper or the same price online"
                    if not member.buy_online
                    else "Nothing to buy online"
                ),
            )
            continue

        if member.buy_online:
            member.quoted_total = round(
                sum(
                    line.qty * (line.unit_price_quoted or 0)
                    for line in member.lines
                ),
                2,
            )

            member.status = PRStatus.approved

            event(
                member,
                "buy_online",
                f"team:{approved_by}",
                f"Same or lower price online "
                f"({member.quoted_total:g} vs catalog "
                f"{member.estimate_total:g} {member.currency}). "
                "Buy from the links, then mark it bought.",
            )
        else:
            event(
                member,
                "approved",
                f"team:{approved_by}",
                why,
            )

            dispatch_request(member)

    return pr


def confirm_order(
    pr: PurchaseRequest,
    by: str,
) -> PurchaseRequest:
    if pr.status != PRStatus.quote_review:
        raise ProcurementError(
            f"{pr.number} is {pr.status.value}; "
            "there's no vendor acceptance to confirm"
        )

    pr.status = PRStatus.confirmed
    pr.approved_by = by
    pr.approved_at = _now()

    _mark_findings(
        pr,
        FindingStatus.ordered,
        only_available=True,
    )

    event(
        pr,
        PRStatus.confirmed.value,
        f"team:{by}",
        f"Order confirmed, {pr.quoted_total:g} {pr.currency}",
    )

    from sqlalchemy.orm import object_session

    db = object_session(pr)

    for member in (
        group_members(db, pr)
        if db is not None
        else []
    ):
        if (
            member.id == pr.id
            or member.buy_online
            or member.status not in (
                PRStatus.sent,
                PRStatus.approved,
            )
        ):
            continue

        if member.lines and all(
            line.available is False
            for line in member.lines
        ):
            member.status = PRStatus.cancelled

            event(
                member,
                PRStatus.cancelled.value,
                "system",
                "Everything was supplied by other vendors",
            )

            try:
                send_email(
                    member.vendor.email or "",
                    f"{member.number}: already supplied",
                    f"Thank you. The items on {member.number} "
                    "have already been supplied by another vendor, "
                    f"so nothing is needed this time.\n\n{settings.company_name}",
                )
            except ChannelError:
                pass

    if pr.channel != Channel.online_store:
        items = "\n".join(
            f"  - {line.name}: {line.qty:g} {line.unit} "
            f"at {line.unit_price_quoted:g}"
            for line in pr.lines
            if line.available
        )

        try:
            send_email(
                pr.vendor.email or "",
                f"Order confirmed: {pr.number}",
                (
                    f"Hello {pr.vendor.contact_name or pr.vendor.name},\n\n"
                    f"We confirm order {pr.number}:\n\n"
                    f"{items}\n\n"
                    f"Total: {pr.quoted_total:g} {pr.currency}\n"
                    f"Deliver to: {pr.property.address or 'to be confirmed'}\n\n"
                    f"Please add the dispatch details here when you send it:\n"
                    f"{vendor_link(pr)}\n\n{settings.company_name}"
                ),
            )
        except ChannelError:
            pass

    return pr


def decline_acceptance(
    db: Session,
    pr: PurchaseRequest,
    by: str,
    reason: Optional[str],
) -> PurchaseRequest:
    keys = {
        line_key(line)
        for line in pr.lines
        if line.available
    }

    pr.status = PRStatus.rejected

    event(
        pr,
        PRStatus.rejected.value,
        f"team:{by}",
        reason or "Not confirmed",
    )

    freed = set()

    for member in group_members(db, pr):
        if (
            member.id == pr.id
            or member.buy_online
            or member.status not in (
                PRStatus.sent,
                PRStatus.approved,
            )
        ):
            continue

        for line in member.lines:
            if (
                line.available is False
                and line.note == "Supplied by another vendor"
                and line_key(line) in keys
            ):
                line.available = None
                line.note = None
                freed.add(line_key(line))

        if freed:
            event(
                member,
                "reopened",
                "system",
                "Items are available to accept again",
            )

    for line in pr.lines:
        if (
            line.finding
            and line_key(line) not in freed
            and line.finding.status in (
                FindingStatus.requested,
                FindingStatus.ordered,
            )
        ):
            line.finding.status = FindingStatus.open

    return pr


def _approve_best_price(
    db: Session,
    pr: PurchaseRequest,
    members: list[PurchaseRequest],
    by: str,
) -> PurchaseRequest:
    from .compare import ensure_online_checked

    note = ensure_online_checked(db, members)
    deadline = _now() + timedelta(
        hours=settings.vendor_reply_hours
    )

    for member in members:
        member.approved_by = by
        member.approved_at = _now()
        member.reply_by = deadline

        event(
            member,
            "approved",
            f"team:{by}",
            (note + ". " if note else "")
            + f"Asked for prices by "
            f"{deadline.astimezone(IST):%d %b, %I:%M %p}",
        )

        # The hidden online-store placeholder is only a container for the
        # approval/comparison lifecycle. Never place an order at this stage.
        if member.channel == Channel.online_store:
            member.status = PRStatus.approved
        else:
            dispatch_request(member)

    return pr


# ---------------------------------------------------------------- direct online purchasing


def _online_request(
    db: Session,
    lead: PurchaseRequest,
    picks: list[tuple["PurchaseLine", object]],
    by: str,
) -> PurchaseRequest:
    """Create an online purchase request using selected marketplace prices."""
    online_pr = PurchaseRequest(
        number=_next_number(db),
        property=lead.property,
        vendor=online_vendor(db),
        channel=Channel.online_store,
        status=PRStatus.approved,
        currency=lead.currency,
        requested_by="agent",
        needed_by=lead.needed_by,
        group_id=lead.group_id,
        buy_online=True,
        approved_by=by,
        approved_at=_now(),
    )

    for line, marketplace in picks:
        if isinstance(marketplace, dict):
            store = marketplace.get("store") or "Online"
            url = marketplace.get("url")
            title = marketplace.get("title")
            raw_price = marketplace.get("price")
        else:
            store = marketplace.store
            url = marketplace.url
            title = marketplace.title
            raw_price = getattr(marketplace, "price", None)

        try:
            marketplace_price = float(raw_price)
        except (TypeError, ValueError):
            raise ProcurementError(
                f"{line.name}: selected marketplace has no valid price"
            )

        if marketplace_price <= 0:
            raise ProcurementError(
                f"{line.name}: selected marketplace has no valid price"
            )

        online_pr.lines.append(
            PurchaseLine(
                finding_id=line.finding_id,
                name=line.name,
                qty=line.qty,
                unit=line.unit,
                store_sku=line.store_sku,
                unit_price_estimate=line.unit_price_estimate,
                unit_price_quoted=marketplace_price,
                buy_url=url,
                buy_store=store,
                available=True,
                note=(title or "")[:300] or None,
            )
        )

    online_pr.estimate_total = round(
        sum(
            line.qty * line.unit_price_estimate
            for line in online_pr.lines
        ),
        2,
    )

    online_pr.quoted_total = round(
        sum(
            line.qty * line.unit_price_quoted
            for line in online_pr.lines
        ),
        2,
    )

    db.add(online_pr)
    db.flush()

    event(
        online_pr,
        "buy_online",
        f"team:{by}",
        f"Selected marketplace order at marketplace price: "
        f"{online_pr.quoted_total:g} {online_pr.currency}. "
        "Buy from the product links and mark it bought.",
    )

    return online_pr


# ---------------------------------------------------------------- buying decisions


def decide(
    db: Session,
    pr: PurchaseRequest,
    by: str,
    choices: Optional[dict] = None,
    role: Optional[str] = None,
    marketplace_urls: Optional[dict[str, str]] = None,
    marketplace_tokens: Optional[dict[str, str]] = None,
) -> PurchaseRequest:
    result = _decide_plan(
        db,
        pr,
        by,
        choices,
        role,
        marketplace_urls,
        marketplace_tokens,
    )

    automate(result, "confirmed")

    return result


def _decide_plan(
    db: Session,
    pr: PurchaseRequest,
    by: str,
    choices: Optional[dict] = None,
    role: Optional[str] = None,
    marketplace_urls: Optional[dict[str, str]] = None,
    marketplace_tokens: Optional[dict[str, str]] = None,
) -> PurchaseRequest:
    """
    Directly select a vendor or online marketplace for each item.

    choices:
      {item_key: vendor_request_id}
      {item_key: "online:Amazon"}
      {item_key: "online:Flipkart"}
      {item_key: "online"}  # legacy cheapest online selection
      {item_key: "none"}

    Vendor selections use the accepted/catalog price; online selections use the selected marketplace price.
    """
    from .compare import options, reviewed_marketplace_offer

    # Serialize confirmation for a whole plan, including repeated clicks on
    # different sibling requests. Re-read after acquiring the database locks.
    members = lock_group_members(db, pr)

    vendor_members = [
        member
        for member in members
        if not member.buy_online
    ]

    if not vendor_members:
        raise ProcurementError(
            "There are no vendor requests in this buying plan"
        )

    can_decide = any(
        member.status == PRStatus.pending_approval
        or (
            is_best_price(member)
            and member.status in (
                PRStatus.sent,
                PRStatus.approved,
                PRStatus.quote_review,
            )
        )
        for member in vendor_members
    )

    if not can_decide:
        raise ProcurementError(
            "This buying plan has already been decided"
        )

    # Validate the full plan against the property's checklist before any
    # supplier requests are confirmed or an online request is created.
    try:
        from .order_doc import blocking_reason, check_plan
        blocked = blocking_reason(check_plan(db, pr))
    except Exception as exc:
        log.exception("gap check failed for buying plan %s", pr.number)
        raise ProcurementError(
            "The buying plan could not be checked against the property checklist. "
            "No supplier or marketplace selection was confirmed; please retry."
        ) from exc
    if blocked:
        raise ProcurementError(blocked)

    total = max(
        [member.estimate_total or 0 for member in vendor_members]
        + [pr.estimate_total or 0]
    )

    level = _admin_gate(pr, role, total)

    opts = options(db, members)

    choices = {
        str(key): str(value)
        for key, value in (choices or {}).items()
    }

    selected: dict[str, str] = {}
    selected_listings: dict[str, dict] = {}

    if marketplace_tokens is not None and set(choices) != set(opts):
        raise ProcurementError("The buying plan's items changed. Reload the plan and review every item before confirming.")

    # Validate and resolve every selection once, then use that exact object for
    # the amount, approved line and cart. Never pick a replacement by store.
    for key, option in opts.items():
        choice = choices.get(key, option.get("recommended") or "none")
        vendor_ids = {str(vendor_id) for vendor_id in option.get("vendors", {})}
        online_options = option.get("online_all") or []
        if choice == "online":
            if marketplace_tokens is not None:
                raise ProcurementError(f"{option['name']}: choose a specific marketplace listing.")
            if online_options:
                choice = f"online:{online_options[0].get('store')}"

        if choice.startswith("online:"):
            store = choice.split(":", 1)[1]
            supplied_url = (marketplace_urls or {}).get(key)
            if marketplace_tokens is not None:
                listing = reviewed_marketplace_offer(pr, option, store, supplied_url, marketplace_tokens.get(key))
            else:
                # Legacy clients may send a URL without a token. Accept only
                # that exact stored listing, not the first result from a store.
                candidates = [item for item in online_options if item.get("store") == store]
                if not candidates:
                    raise ProcurementError(f"{option['name']}: the selected vendor or marketplace is unavailable. Choose another supplier or marketplace.")
                listing = next((item for item in candidates if marketplace_urls is None or item.get("url") == supplied_url), None)
                if listing is None:
                    raise ProcurementError(f"{option['name']}: the marketplace listing changed after your comparison. Refresh the buying plan and review the product before confirming.")

            url = listing.get("url") or ""
            if settings.purchasing_market_override == "IN":
                from .compare import _allowed_shop_url
                from .amazon_discovery import _amazon_url
                from ..marketplaces import profile
                if pr.currency != "INR" or not _allowed_shop_url(url, list(profile("IN").sites)):
                    raise ProcurementError("Search fresh India prices before confirming marketplace selections.")
                if store.casefold() == "amazon" and not _amazon_url(url, "amazon.in")[0]:
                    raise ProcurementError(f"{option['name']}: no direct Amazon.in product link. Search prices again or choose another store.")
            selected_listings[key] = listing
        elif choice not in {"none"} | vendor_ids:
            raise ProcurementError(
                f"{option['name']}: the selected vendor or marketplace is unavailable. "
                "Choose another supplier or marketplace."
            )
        selected[key] = choice

    if marketplace_tokens is not None and set(marketplace_tokens) != set(selected_listings):
        raise ProcurementError("Marketplace selections do not match the reviewed items. Reload the buying plan.")

    if (pr.gap_report or {}).get("india_reference_prices"):
        if not (pr.gap_report or {}).get("online_checked_at"):
            raise ProcurementError("Check Indian marketplace prices before confirming selections.")

    # Approval limits must cover the actual selected price, not just the
    # original catalog estimate or a newer unrelated marketplace result.
    selected_total = sum(
        opts[key]["qty"] * (selected_listings[key]["price"] if key in selected_listings
                             else opts[key]["vendors"].get(choice, 0))
        for key, choice in selected.items() if choice != "none"
    )
    selected_total = round(selected_total, 2)
    level = _admin_gate(pr, role, max(total, selected_total))
    total = selected_total

    deferred_items = [opts[key]["name"] for key, choice in selected.items() if choice == "none"]
    if settings.block_approval_on_gaps and deferred_items:
        names = ", ".join(deferred_items[:5])
        more = len(deferred_items) - 5
        raise ProcurementError(
            f"{len(deferred_items)} checklist item(s) would remain without an order: {names}"
            + (f" and {more} more" if more > 0 else "")
            + ". Choose a supplier or marketplace, or mark the items not needed for this property."
        )

    record(
        pr,
        "admin" if level else "purchase_decision",
        "approved",
        by,
        reason="Direct supplier and marketplace selection using the selected prices",
        amount=total,
    )

    # Get one representative line for each item.
    lines_by_key = {}

    for member in members:
        for line in member.lines:
            lines_by_key.setdefault(
                line_key(line),
                line,
            )

    vendor_wins: dict[int, list[PurchaseLine]] = defaultdict(list)
    online_wins: list[tuple[PurchaseLine, object]] = []

    for key, choice in selected.items():
        line = lines_by_key.get(key)

        if line is None:
            continue

        if choice == "none":
            if (
                line.finding
                and line.finding.status == FindingStatus.requested
            ):
                line.finding.status = FindingStatus.open

            continue

        if choice.startswith("online:"):
            online_wins.append((line, selected_listings[key]))
            continue

        vendor_id = int(choice)

        # Use the selected vendor's own line record so its submitted quote
        # is carried into the confirmed order (the representative line above
        # may belong to a different vendor request).
        winning_member = next(
            (member for member in vendor_members if member.id == vendor_id),
            None,
        )
        winning_line = next(
            (
                candidate
                for candidate in (winning_member.lines if winning_member else [])
                if line_key(candidate) == key
            ),
            None,
        )
        if winning_line is None:
            raise ProcurementError(
                f"{line.name}: selected vendor request has no matching item"
            )

        vendor_wins[vendor_id].append(winning_line)

    # Confirm orders for selected vendors.
    for member in vendor_members:
        won_lines = vendor_wins.get(member.id, [])

        if not won_lines:
            member.status = PRStatus.cancelled

            event(
                member,
                PRStatus.cancelled.value,
                f"team:{by}",
                "Another supplier or marketplace was selected",
            )

            _notify(
                member,
                f"{member.number}: items not selected; purchase request closed",
                f"Thank you. Another supplier was selected for "
                f"{member.number}, so this request is now closed.",
            )

            continue

        won_keys = {
            line_key(line)
            for line in won_lines
        }

        for line in member.lines:
            if line_key(line) not in won_keys:
                line.available = False
                line.note = "Another supplier was selected"
            else:
                line.available = True
                # Preserve the supplier's accepted quote. If no quote was
                # supplied for this line, the estimate remains the fallback.
                if line.unit_price_quoted is None:
                    line.unit_price_quoted = line.unit_price_estimate

        member.status = PRStatus.confirmed
        member.approved_by = by
        member.approved_at = _now()

        member.quoted_total = round(
            sum(
                line.qty * (
                    line.unit_price_quoted
                    if line.unit_price_quoted is not None
                    else line.unit_price_estimate
                )
                for line in won_lines
            ),
            2,
        )

        _mark_findings(
            member,
            FindingStatus.ordered,
            only_available=True,
        )

        event(
            member,
            PRStatus.confirmed.value,
            f"team:{by}",
            f"Vendor selected directly. Order confirmed at the accepted quote: "
            f"{member.quoted_total:g} {member.currency}",
        )

        # Send the selected vendor the confirmed order.
        if member.channel != Channel.online_store:
            items_text = "\n".join(
                f"  - {line.name}: {line.qty:g} {line.unit} "
                f"at {(line.unit_price_quoted if line.unit_price_quoted is not None else line.unit_price_estimate):g}"
                for line in won_lines
            )

            try:
                send_email(
                    member.vendor.email or "",
                    f"Order confirmed: {member.number}",
                    (
                        f"Hello {member.vendor.contact_name or member.vendor.name},\n\n"
                        f"We confirm order {member.number}:\n\n"
                        f"{items_text}\n\n"
                        f"Total: {member.quoted_total:g} {member.currency}\n"
                        f"Deliver to: {member.property.address or 'to be confirmed'}\n\n"
                        f"Please add the dispatch details here when you send it:\n"
                        f"{vendor_link(member)}\n\n"
                        f"{settings.company_name}"
                    ),
                )
            except ChannelError:
                log.warning(
                    "Could not send confirmed order email for %s",
                    member.number,
                )

    # Create online purchase request for the selected marketplaces.
    if online_wins:
        _online_request(
            db,
            vendor_members[0],
            online_wins,
            by,
        )

    # Refresh the saved checklist report after applying the selections. The
    # blocking decision was made before side effects above; this pass records
    # any remaining gaps when the setting permits deferring items.
    _check_gaps(db, [pr])

    return pr


def _notify(
    member: PurchaseRequest,
    subject: str,
    text: str,
) -> None:
    if member.channel == Channel.online_store:
        return

    try:
        send_email(
            member.vendor.email or "",
            subject,
            f"{text}\n\n{settings.company_name}",
        )
    except ChannelError:
        pass


# ---------------------------------------------------------------- online purchase completion


def dispatch_request(pr: PurchaseRequest) -> None:
    if pr.buy_online:
        return

    if pr.channel == Channel.online_store:
        place_online(pr)
    else:
        send_to_vendor(pr)


def _split_online_remainder(pr: PurchaseRequest, allocations, by: str) -> PurchaseRequest:
    """Keep the original request/line IDs for the actual order, clone only unbought units."""
    from sqlalchemy.orm import object_session

    db = object_session(pr)
    if db is None:
        raise ProcurementError("Cannot record a partial order without a database session.")
    if pr.shipments:
        raise ProcurementError("This request already has shipment records; review it before splitting.")
    pr.group_id = pr.group_id or f"pr-{pr.id}"
    remainder = PurchaseRequest(
        number=_next_number(db), property=pr.property, vendor=pr.vendor,
        channel=pr.channel, status=PRStatus.approved, currency=pr.currency,
        requested_by=pr.requested_by, approved_by=pr.approved_by,
        approved_at=pr.approved_at, needed_by=pr.needed_by, group_id=pr.group_id,
        buy_online=True, pricing=pr.pricing, requires_admin=pr.requires_admin,
        gap_report=pr.gap_report, notes=pr.notes,
    )
    for line, bought, pending in allocations:
        if pending > 0:
            remainder.lines.append(PurchaseLine(
                finding_id=line.finding_id, name=line.name, qty=pending, unit=line.unit,
                store_sku=line.store_sku, unit_price_estimate=line.unit_price_estimate,
                unit_price_quoted=line.unit_price_quoted, available=line.available,
                note=line.note, buy_url=line.buy_url, buy_store=line.buy_store, flags=line.flags,
            ))
        if bought > 0:
            line.qty = bought
        else:
            pr.lines.remove(line)
    for member in (pr, remainder):
        member.estimate_total = round(sum(line.qty * line.unit_price_estimate for line in member.lines), 2)
        member.quoted_total = round(sum(line.qty * (line.unit_price_quoted if line.unit_price_quoted is not None
                                                    else line.unit_price_estimate) for line in member.lines), 2)
    db.add(remainder)
    db.flush()
    event(remainder, "buy_online", f"team:{by}",
          f"Remaining approved quantities from {pr.number}; still to be purchased.")
    return remainder


def mark_bought(
    pr: PurchaseRequest,
    by: str,
    order_id: Optional[str],
    total: Optional[float],
    note: Optional[str],
    tracking_number: Optional[str] = None,
    line_quantities: Optional[dict[int, float]] = None,
) -> PurchaseRequest:
    """Record a real online order; leave unpurchased approved quantities pending."""
    from sqlalchemy.orm import object_session

    if not pr.buy_online or pr.status != PRStatus.approved:
        raise ProcurementError(f"{pr.number} isn't waiting to be bought online")
    if total is not None and (not math.isfinite(total) or total <= 0):
        raise ProcurementError("Amount paid must be above 0")
    order_id = (order_id or "").strip() or None
    if order_id and len(order_id) > 100:
        raise ProcurementError("Order number is too long.")
    remainder = None
    if line_quantities is not None:
        if not order_id:
            raise ProcurementError("Enter the order number from the completed marketplace checkout.")
        try:
            allocations = allocate_quantities(pr.lines, line_quantities)
        except ValueError as exc:
            raise ProcurementError(str(exc)) from exc
        db = object_session(pr)
        if db is not None and any(
            member.buy_online and member.id != pr.id and member.status not in CLOSED
            and member.external_order_id == order_id
            for member in group_members(db, pr)
        ):
            raise ProcurementError("This order number is already recorded in this buying plan.")
        if any(pending > 1e-9 for _, _, pending in allocations):
            remainder = _split_online_remainder(pr, allocations, by)
    if total is not None:
        pr.quoted_total = round(total, 2)
    elif pr.quoted_total is None:
        pr.quoted_total = round(sum(line.qty * (line.unit_price_quoted if line.unit_price_quoted is not None
                                                else line.unit_price_estimate) for line in pr.lines), 2)
    pr.external_order_id = order_id or pr.external_order_id
    if tracking_number:
        pr.tracking_number = tracking_number.strip()
        pr.tracking_id = None
    pr.status = PRStatus.confirmed
    pr.sent_at = _now()
    _mark_findings(pr, FindingStatus.ordered)
    event(
        pr, PRStatus.confirmed.value, f"team:{by}",
        "Bought online" + (f", order {order_id}" if order_id else "")
        + f", {pr.quoted_total:g} {pr.currency}"
        + (f". Remaining approved items: {remainder.number}" if remainder else "")
        + (f". {note}" if note else ""),
    )
    return pr


# ---------------------------------------------------------------- vendor communication


def remind_vendor(pr: PurchaseRequest) -> bool:
    subject, body = _message(pr)

    sent = []

    if (
        pr.channel in (Channel.email, Channel.email_and_whatsapp)
        and pr.vendor.email
    ):
        try:
            send_email(
                pr.vendor.email,
                f"Reminder: {subject}",
                "A reminder, in case you missed it.\n\n" + body,
            )
            sent.append("email")
        except ChannelError:
            pass

    if (
        pr.channel in (Channel.whatsapp, Channel.email_and_whatsapp)
        and pr.vendor.whatsapp
    ):
        try:
            send_whatsapp(
                pr.vendor.whatsapp,
                "Reminder: " + body,
                [
                    pr.vendor.contact_name or pr.vendor.name,
                    pr.number,
                    vendor_link(pr),
                ],
            )
            sent.append("whatsapp")
        except ChannelError:
            pass

    event(
        pr,
        "reminder",
        "agent",
        (
            f"Reminder sent by {' and '.join(sent)}"
            if sent
            else "Reminder could not be sent"
        ),
    )

    return bool(sent)


def resend(
    pr: PurchaseRequest,
    actor: str,
) -> PurchaseRequest:
    if pr.buy_online:
        raise ProcurementError(
            f"{pr.number} is bought online from the links; nothing to send"
        )

    if pr.status not in (
        PRStatus.approved,
        PRStatus.sent,
    ):
        raise ProcurementError(
            f"{pr.number} is {pr.status.value}; nothing to resend"
        )

    event(pr, "resend", actor)
    dispatch_request(pr)

    return pr


def reject(
    pr: PurchaseRequest,
    by: str,
    reason: Optional[str],
) -> PurchaseRequest:
    if pr.status not in (
        PRStatus.pending_approval,
        PRStatus.quote_review,
    ):
        raise ProcurementError(
            f"{pr.number} is {pr.status.value}; it can't be rejected now"
        )

    if settings.require_reject_reason and not (reason or "").strip():
        raise ProcurementError("Say why you're rejecting it")

    from sqlalchemy.orm import object_session

    db = object_session(pr)

    step = (
        "quote"
        if pr.status == PRStatus.quote_review
        else "plan"
    )

    record(
        pr,
        step,
        "rejected",
        by,
        reason,
        pr.quoted_total or pr.estimate_total,
    )

    pr.rejection_reason = (
        (reason or "").strip() or None
    )

    if (
        pr.status == PRStatus.quote_review
        and db is not None
    ):
        return decline_acceptance(
            db,
            pr,
            by,
            reason,
        )

    targets = (
        [
            member
            for member in group_members(db, pr)
            if member.status == PRStatus.pending_approval
        ]
        if db is not None and pr.status == PRStatus.pending_approval
        else [pr]
    )

    for member in targets:
        member.status = PRStatus.rejected
        member.rejection_reason = (
            (reason or "").strip() or None
        )

        event(
            member,
            PRStatus.rejected.value,
            f"team:{by}",
            reason,
        )

    for member in targets:
        _reopen_unless_covered(member)

    return pr


def cancel(
    pr: PurchaseRequest,
    by: str,
    reason: Optional[str],
) -> PurchaseRequest:
    if pr.status in (
        PRStatus.dispatched,
        PRStatus.delivered,
        PRStatus.installed,
        PRStatus.cancelled,
        PRStatus.rejected,
    ):
        raise ProcurementError(
            f"{pr.number} is {pr.status.value}; it can't be cancelled now"
        )

    was_out = pr.status in (
        PRStatus.sent,
        PRStatus.quote_review,
        PRStatus.confirmed,
    )

    pr.status = PRStatus.cancelled

    _reopen_unless_covered(pr)

    event(
        pr,
        PRStatus.cancelled.value,
        by,
        reason,
    )

    record(
        pr,
        "order",
        "cancelled",
        by.removeprefix("team:"),
        reason,
        pr.quoted_total or pr.estimate_total,
    )

    if (
        was_out
        and pr.channel != Channel.online_store
        and not pr.buy_online
    ):
        try:
            send_email(
                pr.vendor.email or "",
                f"Cancelled: {pr.number}",
                f"Please cancel purchase request {pr.number}. "
                f"{reason or ''}\n\n{settings.company_name}",
            )
        except ChannelError:
            pass

    return pr


# ---------------------------------------------------------------- vendor accepts at catalog price


def line_key(l: PurchaseLine) -> str:
    return (
        f"f{l.finding_id}"
        if l.finding_id
        else l.name.strip().lower()
    )


def accept(
    pr: PurchaseRequest,
    line_ids: list[int],
    eta: Optional[str],
    note: Optional[str],
    actor: str,
    prices: Optional[dict] = None,
) -> PurchaseRequest:
    """Vendor accepts available items at their own price or catalog price."""
    prices = {
        int(key): float(value)
        for key, value in (prices or {}).items()
        if value is not None
    }

    if any(value <= 0 for value in prices.values()):
        raise ProcurementError(
            "Prices must be above 0"
        )

    if (
        pr.buy_online
        or pr.status not in (
            PRStatus.sent,
            PRStatus.approved,
        )
    ):
        raise ProcurementError(
            f"{pr.number} is {pr.status.value}; it can't be accepted now"
        )

    open_lines = [
        line
        for line in pr.lines
        if line.available is None
    ]

    if not open_lines:
        raise ProcurementError(
            "Every item on this request has already been taken by another supplier"
        )

    want = set(line_ids)

    unknown = want - {
        line.id
        for line in pr.lines
    }

    if unknown:
        raise ProcurementError(
            f"Lines {sorted(unknown)} are not on {pr.number}"
        )

    taken_now = want - {
        line.id
        for line in open_lines
    }

    if taken_now:
        names = [
            line.name
            for line in pr.lines
            if line.id in taken_now
        ]

        raise ProcurementError(
            f"Already supplied by another vendor: "
            f"{', '.join(names)}. Reload the page."
        )

    for line in open_lines:
        if line.id in want:
            line.available = True
            line.unit_price_quoted = prices.get(
                line.id,
                line.unit_price_estimate,
            )
        else:
            line.available = False
            line.note = "Can't supply"

    accepted = [
        line
        for line in pr.lines
        if line.available
    ]

    pr.quoted_total = round(
        sum(
            line.qty * line.unit_price_quoted
            for line in accepted
        ),
        2,
    )

    pr.eta = eta or pr.eta
    pr.vendor_note = note

    declined = [
        line.name
        for line in open_lines
        if line.id not in want
    ]

    from sqlalchemy.orm import object_session

    db = object_session(pr)

    if is_best_price(pr):
        if accepted:
            pr.status = PRStatus.quote_review

            own = [
                line.name
                for line in accepted
                if (
                    line.unit_price_quoted
                    != line.unit_price_estimate
                )
            ]

            event(
                pr,
                "replied",
                actor,
                f"Prices for {len(accepted)} item(s), "
                f"{pr.quoted_total:g} {pr.currency}"
                + (
                    f" (own price for {', '.join(own)})"
                    if own
                    else " at our prices"
                )
                + (
                    f"; can't supply: {', '.join(declined)}"
                    if declined
                    else ""
                )
                + (f". {note}" if note else ""),
            )
        else:
            pr.status = PRStatus.cancelled

            event(
                pr,
                PRStatus.cancelled.value,
                actor,
                "Can't supply any of the items"
                + (f". {note}" if note else ""),
            )

        return pr

    others = (
        [
            member
            for member in group_members(db, pr)
            if member.id != pr.id
        ]
        if db is not None
        else []
    )

    if accepted:
        pr.status = PRStatus.quote_review

        own = [
            line.name
            for line in accepted
            if (
                line.unit_price_quoted
                != line.unit_price_estimate
            )
        ]

        above = sum(
            line.qty * line.unit_price_estimate
            for line in accepted
        )

        event(
            pr,
            "accepted",
            actor,
            f"Accepted {len(accepted)} item(s) for "
            f"{pr.quoted_total:g} {pr.currency}"
            + (
                f" (own price for {', '.join(own)})"
                if own
                else " at catalog price"
            )
            + (
                f"; can't supply: {', '.join(declined)}"
                if declined
                else ""
            )
            + (f". {note}" if note else ""),
        )

        event(
            pr,
            PRStatus.quote_review.value,
            "system",
            "Waiting for the team to confirm the order"
            + (
                f". {pr.quoted_total - above:+g} {pr.currency} vs catalog price"
                if own
                else ""
            ),
        )

        keys = {
            line_key(line)
            for line in accepted
        }

        for member in others:
            if (
                member.buy_online
                or member.status not in (
                    PRStatus.sent,
                    PRStatus.approved,
                )
            ):
                continue

            hit = [
                line
                for line in member.lines
                if (
                    line.available is None
                    and line_key(line) in keys
                )
            ]

            for line in hit:
                line.available = False
                line.note = "Supplied by another vendor"

            if hit:
                event(
                    member,
                    "taken",
                    "system",
                    "Taken by another vendor: "
                    + ", ".join(line.name for line in hit),
                )

    else:
        pr.status = PRStatus.cancelled

        event(
            pr,
            PRStatus.cancelled.value,
            actor,
            "Can't supply any of the items"
            + (f". {note}" if note else ""),
        )

    still_open = {
        line_key(line)
        for member in others
        if (
            member.status in (
                PRStatus.sent,
                PRStatus.approved,
            )
            and not member.buy_online
        )
        for line in member.lines
        if line.available is None
    }

    reopened = []

    for line in pr.lines:
        if (
            line.available is False
            and line.note == "Can't supply"
            and line.finding
            and line_key(line) not in still_open
            and line.finding.status == FindingStatus.requested
        ):
            line.finding.status = FindingStatus.open
            reopened.append(line.name)

    if reopened:
        event(
            pr,
            "back_on_list",
            "system",
            "No other vendor left to supply: "
            + ", ".join(reopened)
            + ". Back on the list.",
        )

    return pr


def apply_quote(
    pr: PurchaseRequest,
    lines: list[dict],
    eta: Optional[str],
    note: Optional[str],
    actor: str,
) -> PurchaseRequest:
    """Older quote format: accepted lines use catalog prices."""
    return accept(
        pr,
        [
            quote["line_id"]
            for quote in lines
            if quote.get("available", True)
        ],
        eta,
        note,
        actor,
    )


# ---------------------------------------------------------------- tracking


FLOW = {
    PRStatus.confirmed: {
        PRStatus.dispatched,
    },
    PRStatus.dispatched: {
        PRStatus.delivered,
    },
    PRStatus.delivered: {
        PRStatus.installed,
    },
}


def update_status(
    pr: PurchaseRequest,
    status: PRStatus,
    actor: str,
    carrier: Optional[str] = None,
    tracking_number: Optional[str] = None,
    tracking_url: Optional[str] = None,
    eta: Optional[str] = None,
    note: Optional[str] = None,
) -> PurchaseRequest:
    if status == pr.status:
        pass
    elif status not in FLOW.get(pr.status, set()):
        raise ProcurementError(
            f"Can't go from {pr.status.value} to {status.value}"
        )

    if (
        tracking_number
        and tracking_number != pr.tracking_number
    ):
        pr.tracking_id = None
        pr.tracking_status = None

    for attr, value in (
        ("carrier", carrier),
        ("tracking_number", tracking_number),
        ("tracking_url", tracking_url),
        ("eta", eta),
    ):
        if value:
            setattr(pr, attr, value)

    if status != pr.status:
        pr.status = status

        if status == PRStatus.confirmed:
            _mark_findings(
                pr,
                FindingStatus.ordered,
                only_available=True,
            )
        elif status == PRStatus.delivered:
            _mark_findings(
                pr,
                FindingStatus.delivered,
                only_available=True,
            )
        elif status == PRStatus.installed:
            _mark_findings(
                pr,
                FindingStatus.resolved,
                only_available=True,
            )

    detail = ", ".join(
        value
        for value in [note, carrier, tracking_number]
        if value
    ) or None

    event(
        pr,
        status.value,
        actor,
        detail,
    )

    return pr


def refresh_from_store(pr: PurchaseRequest) -> PurchaseRequest:
    if (
        pr.channel != Channel.online_store
        or not pr.external_order_id
    ):
        raise ProcurementError(
            "Only online-store orders can be refreshed"
        )

    data = get_store().get_order(pr.external_order_id)

    apply_store_update(pr, data)

    return pr


def apply_store_update(
    pr: PurchaseRequest,
    data: dict,
) -> None:
    mapped = STATUS_MAP.get(
        str(data.get("status", "")).lower()
    )

    if mapped == "cancelled":
        if pr.status not in (
            PRStatus.cancelled,
            PRStatus.installed,
        ):
            pr.status = PRStatus.cancelled

            _mark_findings(
                pr,
                FindingStatus.open,
            )

            event(
                pr,
                PRStatus.cancelled.value,
                "store",
                data.get("note") or "Cancelled by store",
            )

        return

    target = PRStatus(mapped) if mapped else pr.status

    if (
        target != pr.status
        and target not in FLOW.get(pr.status, set())
    ):
        return

    changed_tracking = any(
        data.get(key)
        and data.get(key) != getattr(pr, key)
        for key in (
            "carrier",
            "tracking_number",
            "tracking_url",
            "eta",
        )
    )

    if target == pr.status and not changed_tracking:
        return

    update_status(
        pr,
        target,
        "store",
        data.get("carrier"),
        data.get("tracking_number"),
        data.get("tracking_url"),
        data.get("eta"),
        data.get("note"),
    )


# ---------------------------------------------------------------- finding helpers


def _reopen_unless_covered(pr: PurchaseRequest) -> None:
    from sqlalchemy.orm import object_session

    db = object_session(pr)

    others = (
        [
            member
            for member in group_members(db, pr)
            if (
                member.id != pr.id
                and member.status not in CLOSED
            )
        ]
        if db
        else []
    )

    covered = {
        line.finding_id
        for member in others
        for line in member.lines
        if line.available is not False
    }

    for line in pr.lines:
        if (
            line.finding
            and line.finding_id not in covered
            and line.finding.status in (
                FindingStatus.requested,
                FindingStatus.ordered,
            )
        ):
            line.finding.status = FindingStatus.open


def _mark_findings(
    pr: PurchaseRequest,
    status: FindingStatus,
    only_available: bool = False,
) -> None:
    for line in pr.lines:
        if not line.finding:
            continue

        if only_available and line.available is False:
            continue

        # A partial online order shares a finding with its remaining approved
        # request. Never mark the entire item delivered/installed prematurely.
        if pr.buy_online and pr.group_id and line.finding_id:
            from sqlalchemy.orm import object_session
            db = object_session(pr)
            if db is not None:
                parts = [
                    (member.status.value, other.qty)
                    for member in group_members(db, pr) if member.buy_online
                    for other in member.lines
                    if other.finding_id == line.finding_id and other.available is not False
                ]
                if len(parts) > 1:
                    line.finding.status = FindingStatus(split_finding_status(parts))
                    continue
        line.finding.status = status
