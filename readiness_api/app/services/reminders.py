"""
Things the agent does because time passed. `run(db)` is called every REMINDER_CHECK_MINUTES while the API runs.

- A purchase plan has waited for approval too long: remind the team.
- A vendor hasn't replied: send the vendor one reminder.
- Best-price replies have closed: tell the team to pick the suppliers.
- Delivered but not installed for a few days: remind the team.
- A ready property is due for its next inspection: tell everyone.
- Onboarding steps the app can see for itself are brought up to date (a safety net), then any that are
  overdue are reported to the team.
- Email the team any important notifications that are waiting.

Each reminder has a key, so it is only ever sent once.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Inspection, PRStatus, Property, PropertyStage, PurchaseRequest
from . import notify, procurement

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """SQLite gives back times without a timezone; they are stored as UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def reinspect_days(prop: Property) -> int:
    return settings.reinspect_every_days if prop.reinspect_every_days is None else prop.reinspect_every_days


def next_inspection_due(prop: Property, last_inspected: Optional[datetime]) -> Optional[datetime]:
    """When a ready property should be inspected again. None if it isn't ready or re-inspections are off."""
    days = reinspect_days(prop)
    if prop.stage != PropertyStage.ready or not days or last_inspected is None:
        return None
    return as_utc(last_inspected) + timedelta(days=days)


def last_inspections(db: Session, property_ids: Optional[list[int]] = None) -> dict[int, tuple[int, datetime]]:
    """Newest analysed inspection per property: {property_id: (inspection_id, inspected_at)}."""
    newest = select(Inspection.property_id, func.max(Inspection.inspected_at).label("at")) \
        .where(Inspection.status == "analyzed").group_by(Inspection.property_id)
    if property_ids is not None:
        newest = newest.where(Inspection.property_id.in_(property_ids))
    newest = newest.subquery()
    rows = db.execute(select(Inspection.property_id, Inspection.id, Inspection.inspected_at)
                      .join(newest, (Inspection.property_id == newest.c.property_id)
                            & (Inspection.inspected_at == newest.c.at))).all()
    return {pid: (iid, at) for pid, iid, at in rows}


def run(db: Session) -> dict[str, int]:
    now = _now()
    done = {"approval": 0, "vendor": 0, "decide": 0, "install": 0, "reinspect": 0, "onboarding": 0, "onboarding_synced": 0, "emails": 0}
    open_prs = db.scalars(select(PurchaseRequest).where(PurchaseRequest.status.in_(
        [PRStatus.pending_approval, PRStatus.sent, PRStatus.quote_review, PRStatus.delivered]))).all()

    seen_groups: set[str] = set()
    for pr in open_prs:
        link, place = notify.purchases_link(pr), pr.property.name
        group = pr.group_id or pr.number

        if pr.status == PRStatus.pending_approval and group not in seen_groups:
            if as_utc(pr.created_at) <= now - timedelta(hours=settings.approval_reminder_hours):
                seen_groups.add(group)
                if notify.add(db, "approval", f"A purchase plan for {place} is still waiting for approval",
                              f"Waiting since {pr.created_at:%d %b}. Nothing is ordered until someone approves it.",
                              link, pr.property_id, key=f"approve-wait:{group}"):
                    done["approval"] += 1

        elif pr.status == PRStatus.sent and not pr.buy_online and pr.sent_at:
            if any(l.available is not None for l in pr.lines):
                continue      # the vendor has replied
            sent_at = as_utc(pr.sent_at)
            reply_by = as_utc(pr.reply_by)
            due = sent_at + (reply_by - sent_at) / 2 if reply_by else sent_at + timedelta(hours=settings.vendor_reminder_hours)
            if due <= now and (reply_by is None or now < reply_by) \
                    and not any(e.status == "reminder" for e in pr.events):
                procurement.remind_vendor(pr)
                done["vendor"] += 1

        if pr.status == PRStatus.delivered:
            delivered_at = max((as_utc(e.at) for e in pr.events if e.status == "delivered"), default=as_utc(pr.updated_at))
            if delivered_at <= now - timedelta(days=settings.install_reminder_days):
                if notify.add(db, "delivery", f"{pr.number} was delivered to {place} but isn't installed yet",
                              "Install the items and mark them installed so the property can be ready.",
                              link, pr.property_id, key=f"install:{pr.id}"):
                    done["install"] += 1

    # Best-price replies closed: someone has to pick the suppliers.
    for pr in open_prs:
        if pr.status not in (PRStatus.sent, PRStatus.quote_review) or not procurement.is_best_price(pr):
            continue
        reply_by = as_utc(pr.reply_by)
        if reply_by and reply_by <= now:
            if notify.add(db, "decide", f"Vendor replies for {pr.property.name} are in. Pick the suppliers",
                          "The reply time is over. Compare the prices and choose who supplies each item.",
                          notify.purchases_link(pr), pr.property_id, key=f"decide:{pr.group_id or pr.number}"):
                done["decide"] += 1

    # Ready properties due for their next inspection.
    last = last_inspections(db)
    for prop in db.scalars(select(Property).where(Property.stage == PropertyStage.ready)):
        if prop.id not in last:
            continue
        insp_id, at = last[prop.id]
        due = next_inspection_due(prop, at)
        if due and due <= now:
            if notify.add(db, "reinspect", f"{prop.name} is due for an inspection",
                          f"Last inspected {at:%d %b %Y}. Check it's still guest-ready.",
                          f"/properties/{prop.id}", prop.id, key=f"reinspect:{prop.id}:{insp_id}", audience="all"):
                done["reinspect"] += 1

    # Onboarding: first let steps the app can see for itself catch up (a safety net for anything the order events
    # missed), then report the ones past their due date.
    from . import onboarding
    done["onboarding_synced"] = onboarding.sync_all(db)
    db.flush()
    for step in onboarding.overdue_steps(db):
        if notify.add(db, "problem", f"{step.property.name}: \"{step.title.split(':')[0]}\" is overdue",
                      f"Due {step.due_date:%d %b}" + (f", owner: {step.owner}" if step.owner else "") + ".",
                      f"/properties/{step.property_id}", step.property_id, key=f"onboarding-overdue:{step.id}"):
            done["onboarding"] += 1

    db.flush()
    done["emails"] = notify.send_pending_emails(db)
    return done
    