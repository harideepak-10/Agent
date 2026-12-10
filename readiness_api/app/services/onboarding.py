"""
From signed agreement to live listing: the 12 steps every property goes through, each with an owner, a due date
and a status, so nothing is forgotten.

- create_steps(): gives a property its 12 steps (safe to run again; it only adds what is missing).
- progress(): the steps with overdue flags, a percentage and the next step to do.
- update_step(): change a step's status, owner, due date or notes. "Go live" can't be marked done while any
  earlier step is still open.
- sync_from_system(): steps the app can see for itself are ticked off: "Property inspection" once an
  inspection has been submitted, and "Supplies and furnishing kit" once the property is ready.
- overdue_steps(): every open step past its due date plus ONBOARDING_OVERDUE_DAYS (used by the reminders).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Inspection, OnboardingStep, Property, PropertyStage
from .procurement import ProcurementError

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


class OnboardingError(ProcurementError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: Optional[datetime]) -> Optional[datetime]:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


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


def is_overdue(step: OnboardingStep, now: Optional[datetime] = None) -> bool:
    due = _utc(step.due_date)
    return bool(due and step.status not in FINISHED
                and (now or _now()) > due + timedelta(days=settings.onboarding_overdue_days))


def sync_from_system(db: Session, prop: Property) -> None:
    """Tick off the steps the app can see for itself. Never reopens a step and never touches finished ones."""
    steps = {s.key: s for s in prop.onboarding_steps}

    def finish(key: str, note: str) -> None:
        s = steps.get(key)
        if s is not None and s.status not in FINISHED:
            s.status, s.completed_at, s.completed_by, s.notes = "done", _now(), "system", s.notes or note

    if db.scalar(select(Inspection.id).where(Inspection.property_id == prop.id,
                                             Inspection.status.in_(("submitted", "analyzed"))).limit(1)):
        finish("inspection", "Inspection submitted in the app")
    if prop.stage == PropertyStage.ready:
        finish("supplies", "Property is ready: nothing outstanding")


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
    if status is not None:
        if status not in STATUSES:
            raise OnboardingError(f"Status must be one of: {', '.join(STATUSES)}")
        if key == "go_live" and status == "done":
            open_ = [s.title.split(":")[0] for s in prop.onboarding_steps if s.key != key and s.status not in FINISHED]
            if open_:
                raise OnboardingError("Go live needs every other step finished first. Still open: " + "; ".join(open_))
        if status in FINISHED and step.status not in FINISHED:
            step.completed_at, step.completed_by = _now(), actor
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
    return step


def overdue_steps(db: Session) -> list[OnboardingStep]:
    now = _now()
    return [s for s in db.scalars(select(OnboardingStep).where(OnboardingStep.status.notin_(FINISHED))
                                  .order_by(OnboardingStep.property_id, OnboardingStep.position)) if is_overdue(s, now)]
