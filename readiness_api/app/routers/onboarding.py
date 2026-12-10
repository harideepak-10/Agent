"""The 12-step checklist from signed agreement to live listing."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import anyone, get_property, staff
from ..models import Property, User
from ..schemas import OnboardingOut, OnboardingStartIn, OnboardingUpdateIn
from ..services import onboarding

router = APIRouter(tags=["Onboarding"], dependencies=[Depends(anyone)])


@router.get("/properties/{property_id}/onboarding", response_model=OnboardingOut,
            summary="The property's onboarding steps, what is overdue, and the next step to do")
def read(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    out = onboarding.progress(db, prop)
    db.commit()                                  # steps the app ticked off by itself are saved
    return out


@router.post("/properties/{property_id}/onboarding/start", response_model=OnboardingOut, status_code=201,
             summary="Give the property its 12 steps (safe to repeat: only missing steps are added)")
def start(body: OnboardingStartIn | None = None, prop: Property = Depends(get_property), db: Session = Depends(get_db),
          _: User = Depends(staff)):
    body = body or OnboardingStartIn()
    onboarding.create_steps(db, prop, body.start, body.owners)
    out = onboarding.progress(db, prop)
    db.commit()
    return out


@router.post("/onboarding/start-all", summary="Give every property that has no checklist one (for properties added "
             "before this was automatic). Due dates count from the day each was added",
             dependencies=[Depends(staff)])
def start_all(db: Session = Depends(get_db)):
    n = onboarding.backfill(db)
    db.commit()
    return {"started": n}


@router.patch("/properties/{property_id}/onboarding/{key}", response_model=OnboardingOut,
              summary="Change a step: status, owner, due date or notes. Go live needs every other step finished")
def update(key: str, body: OnboardingUpdateIn, prop: Property = Depends(get_property), db: Session = Depends(get_db),
           user: User = Depends(staff)):
    try:
        onboarding.update_step(db, prop, key, user.name, body.status, body.owner, body.due_date, body.notes)
    except onboarding.OnboardingError as e:
        raise HTTPException(409, str(e))
    out = onboarding.progress(db, prop)
    db.commit()
    return out


@router.get("/onboarding/overdue", summary="Every open step, on any property, that is past its due date",
            dependencies=[Depends(staff)])
def overdue(db: Session = Depends(get_db)):
    return [{"property_id": s.property_id, "property": s.property.name, "key": s.key, "title": s.title,
             "owner": s.owner, "due_date": s.due_date, "status": s.status} for s in onboarding.overdue_steps(db)]
             