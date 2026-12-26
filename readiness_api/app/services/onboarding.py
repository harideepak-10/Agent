"""
From signed agreement to live listing: the 12 steps every property goes through, each with an owner, a due date
and a status, so nothing is forgotten.

- create_steps(): gives a property its 12 steps (safe to run again; it only adds what is missing).
- auto_start(): what happens when a property is added: the steps are created and "Agreement signed" is ticked.
- backfill(): the same for every property that has no checklist yet (properties added before this existed).
- progress(): the steps with overdue flags, a percentage and the next step to do.
- update_step(): change a step's status, owner, due date or notes. "Go live" can't be marked done while any
  earlier step is still open.
- sync_from_system(): steps the app can see for itself move on their own:
    Property inspection      in progress once a draft exists, done once an inspection is submitted
    Supplies and kit         in progress once an order is approved, done once the property is ready
    Setup day                in progress once something is delivered, done once every order is installed
  A step is never reopened, and one that someone set to blocked or finished is left alone.
- sync_property() / sync_all(): the same, run when an order changes and every night, so nobody has to open the tab.
- overdue_steps(): every open step past its due date plus ONBOARDING_OVERDUE_DAYS (used by the reminders).

When a step is finished, the team gets a notification saying what is next and who owns it.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Inspection, OnboardingStep, Property, PropertyStage, PRStatus, PurchaseRequest
from . import notify
from .procurement import ProcurementError

log = logging.getLogger(__name__)

# key, title, who usually owns it, days after the agreement is signed
STEPS: list[tuple[str, str, str, int]] = [
    ("agreement", "Agreement signed", "Owner relations", 0),
    ("admin_setup", "Admin setup: agreement filed, unit added to the portfolio tracker, lease sent to building "
                    "management (keys, fobs, parking, utilities, internet)", "Operations", 3),
    ("licence", "City short-term-rental licence and accounts (one licence and one email per unit)", "Operations", 14),
    ("inspection", "Property inspection: condition report, photos, measurements", "Inspector", 7),
    ("furniture", "Furniture sourced and ordered", "Procurement", 14),
    ("supplies", "Supplies and furnishing kit ordered and delivered", "Procurement", 18),
    ("setup_day", "Setup day: unpack, assemble, make beds, stage", "Operations", 21),
    ("photography", "Photography shot and photos shared", "Photographer", 24),
    ("listing_build", "Listing built in the PMS with photos uploaded", "Listings", 26),
    ("listing_optimization", "Listing optimization partner told the listing is ready", "Listings", 27),
    ("guest_experience", "Guest experience setup: guidebook, lockbox, building access", "Operations", 28),
    ("go_live", "Final check done and listing switched live", "Manager", 30),
]
KEYS = [k for k, *_ in STEPS]
STATUSES = ("todo", "in_progress", "blocked", "done", "skipped")
FINISHED = ("done", "skipped")

# Orders that are no longer in play, and orders that are approved and moving.
_DEAD = (PRStatus.rejected, PRStatus.cancelled)
_MOVING = (PRStatus.approved, PRStatus.sent, PRStatus.quote_review, PRStatus.confirmed, PRStatus.dispatched,
           PRStatus.delivered, PRStatus.installed)


class OnboardingError(ProcurementError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: Optional[datetime]) -> Optional[datetime]:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _short(step: OnboardingStep) -> str:
    return step.title.split(":")[0]


def create_steps(db: Session, prop: Property, start: Optional[datetime] = None,
                 owners: Optional[dict[str, str]] = None) -> list[OnboardingStep]:
    """Give the property its steps. Existing steps are kept as they are; only missing ones are added."""
    start = start or _now()
    have = {s.key for s in prop.onboarding_steps}
    for pos, (key, title, owner, days) in enumerate(STEPS):
        if key in have:
            continue
        prop.onboarding_steps.append(OnboardingStep(
            key=key, title=title, position=pos, owner=(owners or {}).get(key) or owner,
            due_date=start + timedelta(days=days), status="todo"))
    db.flush()
    return sorted(prop.onboarding_steps, key=lambda s: s.position)


def auto_start(db: Session, prop: Property, start: Optional[datetime] = None, force: bool = False) -> bool:
    """A property was just added: create its checklist and tick "Agreement signed" (it can't exist without one).
    Does nothing when AUTO_START_ONBOARDING is off (unless force) or the property already has a checklist."""
    if (not settings.auto_start_onboarding and not force) or prop.onboarding_steps:
        return False
    create_steps(db, prop, start)
    step = next((s for s in prop.onboarding_steps if s.key == "agreement"), None)
    if step is not None:
        step.status, step.completed_at, step.completed_by = "done", _now(), "system"
        step.notes = step.notes or "Property added to the app"
    db.flush()
    return True


def is_overdue(step: OnboardingStep, now: Optional[datetime] = None) -> bool:
    due = _utc(step.due_date)
    return bool(due and step.status not in FINISHED
                and (now or _now()) > due + timedelta(days=settings.onboarding_overdue_days))


def _announce_done(db: Session, prop: Property, step: OnboardingStep) -> None:
    """Tell the team a step is finished and what comes next. Sent once per step."""
    db.flush()
    nxt = next((s for s in sorted(prop.onboarding_steps, key=lambda s: s.position)
                if s.status not in FINISHED), None)
    if nxt is None:
        title, body = f"{prop.name}: every onboarding step is done", "The property is ready to go live."
    else:
        due = f", due {_utc(nxt.due_date):%d %b}" if nxt.due_date else ""
        who = f" Owner: {nxt.owner}." if nxt.owner else ""
        title, body = f"{prop.name}: {_short(step)} is done", f"Next up: {_short(nxt)}{due}.{who}"
    notify.add(db, "onboarding", title, body, f"/properties/{prop.id}?tab=onboarding", prop.id,
               key=f"onboarding-done:{step.id}")
    db.flush()


def sync_from_system(db: Session, prop: Property, announce: bool = True) -> list[tuple[str, str]]:
    """Move on the steps the app can see for itself. Returns what changed as (step key, new status).
    Never reopens a step; leaves finished and blocked steps alone. announce=False skips the "step done"
    notifications (used when catching up properties that were added long ago)."""
    steps = {s.key: s for s in prop.onboarding_steps}
    changed: list[tuple[str, str]] = []

    def start(key: str, note: str) -> None:
        s = steps.get(key)
        if s is not None and s.status == "todo":
            s.status, s.notes = "in_progress", s.notes or note
            changed.append((key, "in_progress"))

    def finish(key: str, note: str) -> None:
        s = steps.get(key)
        if s is not None and s.status not in FINISHED and s.status != "blocked":
            s.status, s.completed_at, s.completed_by, s.notes = "done", _now(), "system", s.notes or note
            changed.append((key, "done"))
            if announce:
                _announce_done(db, prop, s)

    # Inspection
    states = set(db.scalars(select(Inspection.status).where(Inspection.property_id == prop.id)))
    if states & {"submitted", "analyzed"}:
        finish("inspection", "Inspection submitted in the app")
    elif "draft" in states:
        start("inspection", "Inspection started in the app")

    # Orders
    live = [p for p in db.scalars(select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id))
            if p.status not in _DEAD]
    if any(p.status in _MOVING for p in live):
        start("supplies", "An order has been approved")
    if prop.stage == PropertyStage.ready:
        finish("supplies", "Property is ready: nothing outstanding")
    if any(p.status in (PRStatus.delivered, PRStatus.installed) for p in live):
        start("setup_day", "Goods have arrived")
    if live and all(p.status == PRStatus.installed for p in live):
        finish("setup_day", "Everything ordered has been installed")
    return changed


def sync_property(db: Session, prop: Property) -> list[tuple[str, str]]:
    """sync_from_system for a property that has a checklist, when ONBOARDING_AUTO_SYNC is on.
    Safe to call from anywhere: it never raises, so it can't break the thing that called it."""
    if not settings.onboarding_auto_sync or not prop.onboarding_steps:
        return []
    try:
        return sync_from_system(db, prop)
    except Exception:       # noqa: BLE001 — a checklist hiccup must never block an order
        log.exception("onboarding sync failed for property %s", prop.id)
        return []


def backfill(db: Session) -> int:
    """Give every property that has no checklist one: due dates count from the day it was added, "Agreement
    signed" is ticked, and the steps the app can see for itself are brought up to date without notifying
    anyone about history. Returns how many properties were started."""
    n = 0
    for prop in db.scalars(select(Property).order_by(Property.id)).all():
        if prop.onboarding_steps:
            continue
        if auto_start(db, prop, start=_utc(prop.created_at), force=True):
            sync_from_system(db, prop, announce=False)
            n += 1
    return n


def sync_all(db: Session) -> int:
    """Run the sync for every property whose checklist is still open. Returns how many steps changed."""
    n = 0
    # DISTINCT over the full Property ORM row makes PostgreSQL compare every
    # column, including JSON columns which have no equality operator. Select
    # only the integer foreign key, then load each property separately.
    property_ids = db.scalars(
        select(OnboardingStep.property_id)
        .where(OnboardingStep.status.notin_(FINISHED))
        .distinct()
    ).all()
    if not property_ids:
        return 0

    properties = db.scalars(
        select(Property).where(Property.id.in_(property_ids)).order_by(Property.id)
    ).all()
    for prop in properties:
        n += len(sync_property(db, prop))
    return n


def progress(db: Session, prop: Property) -> dict:
    sync_from_system(db, prop)
    now = _now()
    steps = sorted(prop.onboarding_steps, key=lambda s: s.position)
    rows = [{"key": s.key, "title": s.title, "position": s.position, "owner": s.owner, "status": s.status,
             "due_date": s.due_date, "completed_at": s.completed_at, "completed_by": s.completed_by,
             "notes": s.notes, "overdue": is_overdue(s, now)} for s in steps]
    done = sum(1 for s in steps if s.status in FINISHED)
    nxt = next((s for s in steps if s.status not in FINISHED), None)
    return {"property_id": prop.id, "started": bool(steps), "steps": rows, "done": done, "total": len(steps),
            "percent": round(100 * done / len(steps)) if steps else 0,
            "next_step": {"key": nxt.key, "title": nxt.title} if nxt else None,
            "overdue": [r["key"] for r in rows if r["overdue"]],
            "blocked": [r["key"] for r in rows if r["status"] == "blocked"],
            "live": bool(steps) and all(s.status in FINISHED for s in steps)}


def update_step(db: Session, prop: Property, key: str, actor: str, status: Optional[str] = None,
                owner: Optional[str] = None, due_date: Optional[datetime] = None,
                notes: Optional[str] = None) -> OnboardingStep:
    step = next((s for s in prop.onboarding_steps if s.key == key), None)
    if step is None:
        raise OnboardingError(f"No step '{key}' on this property. Start the checklist first.")
    just_finished = False
    if status is not None:
        if status not in STATUSES:
            raise OnboardingError(f"Status must be one of: {', '.join(STATUSES)}")
        if key == "go_live" and status == "done":
            open_ = [s.title.split(":")[0] for s in prop.onboarding_steps if s.key != key and s.status not in FINISHED]
            if open_:
                raise OnboardingError("Go live needs every other step finished first. Still open: " + "; ".join(open_))
        if status in FINISHED and step.status not in FINISHED:
            step.completed_at, step.completed_by = _now(), actor
            just_finished = True
        elif status not in FINISHED:
            step.completed_at = step.completed_by = None
        step.status = status
    if owner is not None:
        step.owner = owner.strip() or None
    if due_date is not None:
        step.due_date = due_date
    if notes is not None:
        step.notes = notes.strip() or None
    db.flush()
    if just_finished:
        _announce_done(db, prop, step)
    return step


def overdue_steps(db: Session) -> list[OnboardingStep]:
    now = _now()
    return [s for s in db.scalars(select(OnboardingStep).where(OnboardingStep.status.notin_(FINISHED))
                                  .order_by(OnboardingStep.property_id, OnboardingStep.position)) if is_overdue(s, now)]
                                  