from __future__ import annotations

import os
import uuid
from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..catalog import required_qty
from ..config import settings
from ..db import get_db
from ..deps import get_property, anyone, staff
from ..models import CatalogItem, Finding, FindingStatus, Inspection, InspectionPhoto, Property, PropertyStage, PurchaseRequest
from ..schemas import ChecklistLine, PropertyCreate, PropertyOut, PropertyUpdate, ReadinessOut
from ..services import stage
from .inspections import ALLOWED_PHOTO

router = APIRouter(prefix="/properties", tags=["Properties"], dependencies=[Depends(anyone)])


def _with_covers(db: Session, props: list[Property]) -> list[PropertyOut]:
    """PropertyOut for each property. Cover: the uploaded property photo, else its newest inspection photo (one query for all)."""
    ids = [p.id for p in props]
    covers: dict[int, str] = {}
    if ids:
        rows = db.execute(select(Inspection.property_id, InspectionPhoto.path)
                          .join(InspectionPhoto, InspectionPhoto.inspection_id == Inspection.id)
                          .where(Inspection.property_id.in_(ids))
                          .order_by(Inspection.inspected_at.desc(), InspectionPhoto.id.desc()))
        for pid, path in rows:
            covers.setdefault(pid, f"{settings.public_base_url}/media/{path}")
    for p in props:
        if p.photo_path:
            covers[p.id] = f"{settings.public_base_url}/media/{p.photo_path}"
    return [PropertyOut.model_validate(p).model_copy(update={"cover_url": covers.get(p.id), "has_photo": bool(p.photo_path)}) for p in props]


@router.post("", response_model=PropertyOut, status_code=201, dependencies=[Depends(staff)])
def create_property(body: PropertyCreate, db: Session = Depends(get_db)):
    prop = Property(**body.model_dump(exclude_none=True))
    db.add(prop)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"A property with code {body.code} already exists")
    return _with_covers(db, [prop])[0]


@router.get("", response_model=list[PropertyOut])
def list_properties(stage_: Optional[PropertyStage] = Query(None, alias="stage"), city: Optional[str] = None,
                    q: Optional[str] = Query(None, description="Search code or name"),
                    limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db)):
    stmt = select(Property).order_by(Property.updated_at.desc())
    if stage_:
        stmt = stmt.where(Property.stage == stage_)
    if city:
        stmt = stmt.where(Property.city.ilike(city))
    if q:
        stmt = stmt.where(Property.code.ilike(f"%{q}%") | Property.name.ilike(f"%{q}%"))
    return _with_covers(db, db.scalars(stmt.limit(limit).offset(offset)).all())


@router.get("/{property_id}", response_model=PropertyOut)
def read_property(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return _with_covers(db, [prop])[0]


@router.patch("/{property_id}", response_model=PropertyOut, dependencies=[Depends(staff)])
def update_property(body: PropertyUpdate, prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(prop, k, v)
    db.commit()
    return _with_covers(db, [prop])[0]


@router.delete("/{property_id}", status_code=204, dependencies=[Depends(staff)])
def delete_property(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    old = prop.photo_path
    db.delete(prop)
    db.commit()
    _remove_file(old)


def _remove_file(rel: Optional[str]) -> None:
    if rel:
        try:
            os.remove(os.path.join(settings.upload_dir, rel))
        except OSError:
            pass


@router.post("/{property_id}/photo", response_model=PropertyOut, dependencies=[Depends(staff)],
             summary="Set the property's cover photo (replaces any earlier one)")
async def upload_property_photo(file: UploadFile = File(...), prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    ext = ALLOWED_PHOTO.get(file.content_type or "")
    if not ext:
        raise HTTPException(415, "Photos must be JPEG, PNG, WEBP or HEIC")
    data = await file.read()
    if len(data) > settings.max_photo_mb * 1024 * 1024:
        raise HTTPException(413, f"Photo is larger than {settings.max_photo_mb} MB")
    rel = f"properties/{prop.id}/{uuid.uuid4().hex}{ext}"
    path = os.path.join(settings.upload_dir, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    old, prop.photo_path = prop.photo_path, rel
    db.commit()
    _remove_file(old)
    return _with_covers(db, [prop])[0]


@router.delete("/{property_id}/photo", response_model=PropertyOut, dependencies=[Depends(staff)],
               summary="Remove the cover photo (the newest inspection photo is used again)")
def delete_property_photo(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    old, prop.photo_path = prop.photo_path, None
    db.commit()
    _remove_file(old)
    return _with_covers(db, [prop])[0]


@router.get("/{property_id}/checklist", response_model=list[ChecklistLine],
            summary="What this property must have (from the catalog and its size)")
def property_checklist(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    out = []
    for item in db.scalars(select(CatalogItem).where(CatalogItem.active.is_(True)).order_by(CatalogItem.category, CatalogItem.name)):
        need = required_qty(item, prop)
        if need > 0:
            out.append(ChecklistLine(catalog_item_id=item.id, key=item.key, name=item.name, category=item.category,
                                     unit=item.unit, required_qty=need,
                                     not_needed=item.id in (prop.excluded_items or [])))
    return out


@router.get("/{property_id}/readiness", response_model=ReadinessOut, summary="Stage and progress at a glance")
def readiness(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    stage.recompute(db, prop)
    db.commit()
    findings = db.scalars(select(Finding).where(Finding.property_id == prop.id)).all()
    prs = db.scalars(select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id)).all()
    last = db.scalar(select(Inspection.id).where(Inspection.property_id == prop.id)
                     .order_by(Inspection.inspected_at.desc()).limit(1))
    outstanding = sum(f.shortfall_qty * f.unit_price_estimate for f in findings
                      if f.status in (FindingStatus.open, FindingStatus.requested))
    return ReadinessOut(
        property=_with_covers(db, [prop])[0], stage=prop.stage, last_inspection_id=last,
        open_findings=sum(1 for f in findings if f.status == FindingStatus.open),
        findings_by_status=dict(Counter(f.status.value for f in findings)),
        purchase_requests_by_status=dict(Counter(p.status.value for p in prs)),
        estimate_outstanding=round(outstanding, 2), currency=settings.currency,
    )
