from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_property, anyone, staff
from ..models import Finding, FindingReason, FindingStatus, Property
from ..schemas import FindingCreate, FindingOut, FindingUpdate
from ..services import stage

router = APIRouter(tags=["Findings"], dependencies=[Depends(anyone)])


@router.get("/properties/{property_id}/findings", response_model=list[FindingOut],
            summary="What the property needs (from inspections, AI and manual entries)")
def list_findings(status: Optional[FindingStatus] = None, include_dismissed: bool = False,
                  prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    stmt = select(Finding).where(Finding.property_id == prop.id).order_by(Finding.category, Finding.name)
    if status:
        stmt = stmt.where(Finding.status == status)
    elif not include_dismissed:
        stmt = stmt.where(Finding.status != FindingStatus.dismissed)
    return db.scalars(stmt).all()


@router.post("/properties/{property_id}/findings", response_model=FindingOut, status_code=201,
             summary="Add something to buy by hand", dependencies=[Depends(staff)])
def add_finding(body: FindingCreate, prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    f = Finding(property_id=prop.id, name=body.name, category=body.category, catalog_item_id=body.catalog_item_id,
                required_qty=body.shortfall_qty, usable_qty=0, shortfall_qty=body.shortfall_qty,
                reason=FindingReason.missing, source="manual", detail=body.detail,
                unit_price_estimate=body.unit_price_estimate)
    db.add(f)
    db.flush()
    stage.recompute(db, prop)
    db.commit()
    return f


@router.patch("/findings/{finding_id}", response_model=FindingOut, dependencies=[Depends(staff)])
def update_finding(finding_id: int, body: FindingUpdate, db: Session = Depends(get_db)):
    f = db.get(Finding, finding_id)
    if not f:
        raise HTTPException(404, "Finding not found")
    changes = body.model_dump(exclude_unset=True)
    if "status" in changes and changes["status"] not in (FindingStatus.dismissed, FindingStatus.open):
        raise HTTPException(422, "Findings can only be set to dismissed or open here; purchasing updates the rest")
    if f.status not in (FindingStatus.open, FindingStatus.dismissed) and changes:
        raise HTTPException(409, f"Finding is {f.status.value}; change it through its purchase request")
    for k, v in changes.items():
        setattr(f, k, v)
    stage.recompute(db, f.property)
    db.commit()
    return f
