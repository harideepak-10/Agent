"""
Notifications for the team: the bell in the web app, and an email for the important ones.

Purchase events become notifications in `on_event` (called from procurement.event). Things that happen
because time passed (reminders, re-inspections) come from services/reminders.py.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from ..config import settings
from ..models import Notification, PurchaseRequest, Role, User

log = logging.getLogger(__name__)

# Kinds worth an email as well as the bell.
EMAIL_KINDS = {"approval", "quote", "decide", "problem", "delivery", "reinspect"}


def add(db: Session, kind: str, title: str, body: Optional[str] = None, link: Optional[str] = None,
        property_id: Optional[int] = None, key: Optional[str] = None, audience: str = "staff") -> Optional[Notification]:
    """Add a notification. With a key, it is added only once (so reminders don't repeat)."""
    if key:
        if any(isinstance(o, Notification) and o.key == key for o in db.new):
            return None
        if db.scalar(select(Notification.id).where(Notification.key == key)) is not None:
            return None
    n = Notification(kind=kind, title=title[:300], body=body, link=link, property_id=property_id, key=key,
                     audience=audience, email_pending=kind in EMAIL_KINDS and email_on())
    db.add(n)
    return n


def email_on() -> bool:
    return settings.notify_team_by_email and bool(settings.smtp_host and settings.smtp_from)


def purchases_link(pr: PurchaseRequest) -> str:
    return f"/properties/{pr.property_id}?tab=purchases"


def on_event(pr: PurchaseRequest, status: str, actor: str, note: Optional[str]) -> None:
    """Turn a purchase event into a notification when the team didn't cause it themselves."""
    if actor.startswith("team:"):
        return
    db = object_session(pr)
    if db is None or pr.property is None:
        return
    vendor = pr.vendor.name if pr.vendor else "The vendor"
    place = pr.property.name
    msg = {
        "replied": ("quote", f"{vendor} sent prices for {pr.number}", note),
        "quote_review": ("quote", f"{vendor} accepted {pr.number}. Confirm the order", f"{place}. {note or ''}".strip()),
        "send_failed": ("problem", f"Couldn't send {pr.number} to {vendor}", note),
        "back_on_list": ("problem", f"Items for {place} are back on the list", note),
        "dispatched": ("delivery", f"{pr.number} is on the way to {place}", note),
        "delivered": ("delivery", f"{pr.number} was delivered to {place}. Install it", note),
        "needs_admin": ("quote", f"{pr.number} for {place} needs an admin to approve", note),
        "short_delivery": ("problem", f"{pr.number}: items were short on arrival at {place}", note),
        "shipment_exception": ("problem", f"A package for {pr.number} has a delivery problem", note),
    }.get(status)
    if status == "cancelled" and actor == "vendor":
        msg = ("problem", f"{vendor} can't supply {pr.number}", note)
    if not msg:
        return
    kind, title, body = msg
    add(db, kind, title, body, purchases_link(pr), pr.property_id)


def visible_to(user: User):
    """SQL filter: what this person may see."""
    if user.role in (Role.admin, Role.manager):
        return Notification.id.isnot(None)
    return Notification.audience == "all"


def send_pending_emails(db: Session) -> int:
    """Email waiting notifications to active admins and managers. Returns how many were sent."""
    pending = db.scalars(select(Notification).where(Notification.email_pending.is_(True))
                         .order_by(Notification.created_at).limit(50)).all()
    if not pending:
        return 0
    if not email_on():
        for n in pending:
            n.email_pending = False
        return 0
    from ..channels import ChannelError, send_email
    people = db.scalars(select(User).where(User.active.is_(True), User.role.in_([Role.admin, Role.manager]))).all()
    sent = 0
    for n in pending:
        n.email_pending = False
        link = f"\n\nOpen: {settings.app_url}{n.link}" if settings.app_url and n.link else ""
        for u in people:
            try:
                send_email(u.email, n.title, f"{n.title}\n\n{n.body or ''}{link}\n\n{settings.company_name}".replace("\n\n\n", "\n\n"))
                sent += 1
            except ChannelError as e:
                log.warning("team email failed for %s: %s", u.email, e)
    return sent
