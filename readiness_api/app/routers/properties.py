
from __future__ import annotations

import logging
import secrets
from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..catalog import required_qty
from .. import media
from ..channels import ChannelError, send_email
from ..config import settings
from ..db import get_db
from ..deps import get_property, anyone, staff
from ..models import (
    CatalogItem,
    Finding,
    FindingStatus,
    Inspection,
    InspectionPhoto,
    Property,
    PropertyStage,
    PurchaseLine,
    PurchaseRequest,
)
from ..schemas import ChecklistLine, PropertyCreate, PropertyOut, PropertyUpdate, ReadinessOut
from ..services import reminders, stage
from .owner_portal import owner_link

log = logging.getLogger(__name__)
router = APIRouter(prefix="/properties", tags=["Properties"], dependencies=[Depends(anyone)])


def _with_covers(db: Session, props: list[Property]) -> list[PropertyOut]:
    """PropertyOut for each property. Cover: uploaded property photo, else newest inspection photo."""
    ids = [p.id for p in props]
    covers: dict[int, str] = {}

    if ids:
        rows = db.execute(
            select(Inspection.property_id, InspectionPhoto.path)
            .join(InspectionPhoto, InspectionPhoto.inspection_id == Inspection.id)
            .where(Inspection.property_id.in_(ids))
            .order_by(Inspection.inspected_at.desc(), InspectionPhoto.id.desc())
        )

        for pid, path in rows:
            covers.setdefault(pid, media.url(path))

    for p in props:
        if p.photo_path:
            covers[p.id] = media.url(p.photo_path)

    last = reminders.last_inspections(db, ids) if ids else {}
    out = []

    for p in props:
        at = reminders.as_utc(last[p.id][1]) if p.id in last else None

        out.append(
            PropertyOut.model_validate(p).model_copy(
                update={
                    "cover_url": covers.get(p.id),
                    "has_photo": bool(p.photo_path),
                    "last_inspected_at": at,
                    "next_inspection_due": reminders.next_inspection_due(p, at),
                    "reinspect_default_days": settings.reinspect_every_days,
                    "owner_link": owner_link(p) if p.owner_token else None,
                }
            )
        )

    return out


def _start_onboarding(db: Session, prop: Property) -> None:
    """Give a new property its onboarding checklist. A problem here never stops property creation."""
    from ..services import onboarding

    try:
        if onboarding.auto_start(db, prop):
            db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("could not start onboarding for %s", prop.code)


@router.post("", response_model=PropertyOut, status_code=201, dependencies=[Depends(staff)])
def create_property(body: PropertyCreate, db: Session = Depends(get_db)):
    prop = Property(**body.model_dump(exclude_none=True))
    db.add(prop)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"A property with code {body.code} already exists")

    _start_onboarding(db, prop)
    return _with_covers(db, [prop])[0]


@router.get("", response_model=list[PropertyOut])
def list_properties(
    stage_: Optional[PropertyStage] = Query(None, alias="stage"),
    city: Optional[str] = None,
    q: Optional[str] = Query(None, description="Search code or name"),
    limit: int = Query(50, le=200),
    offset: int = 0,
    db: Session = Depends(get_db),
):
    stmt = select(Property).order_by(Property.updated_at.desc())

    if stage_:
        stmt = stmt.where(Property.stage == stage_)

    if city:
        stmt = stmt.where(Property.city.ilike(city))

    if q:
        stmt = stmt.where(
            Property.code.ilike(f"%{q}%") | Property.name.ilike(f"%{q}%")
        )

    return _with_covers(db, db.scalars(stmt.limit(limit).offset(offset)).all())


@router.get("/{property_id}", response_model=PropertyOut)
def read_property(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return _with_covers(db, [prop])[0]


@router.patch("/{property_id}", response_model=PropertyOut, dependencies=[Depends(staff)])
def update_property(
    body: PropertyUpdate,
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db),
):
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(prop, k, v)

    db.commit()
    return _with_covers(db, [prop])[0]


@router.delete("/{property_id}", status_code=204, dependencies=[Depends(staff)])
def delete_property(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    # Detach purchase lines from findings before deleting the property.
    # This prevents the purchase_lines.finding_id foreign-key violation.
    finding_ids = select(Finding.id).where(Finding.property_id == prop.id)

    db.execute(
        update(PurchaseLine)
        .where(PurchaseLine.finding_id.in_(finding_ids))
        .values(finding_id=None)
    )

    keys = [prop.photo_path] + [
        ph.path for inspection in prop.inspections for ph in inspection.photos
    ]

    db.delete(prop)
    media.remove(db, keys)
    db.commit()


class OwnerLinkIn(BaseModel):
    send_email: bool = Field(
        False,
        description="Also email the link to the owner (needs owner email and SMTP)",
    )


@router.post(
    "/{property_id}/owner-link",
    dependencies=[Depends(staff)],
    summary="Make (or reuse) the owner's private progress link, and optionally email it",
)
def share_with_owner(
    body: OwnerLinkIn,
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db),
):
    if not prop.owner_token:
        prop.owner_token = secrets.token_urlsafe(24)

    db.commit()

    link, emailed, error = owner_link(prop), False, None

    if body.send_email:
        if not prop.owner_email:
            error = "Add the owner's email in Details first."
        else:
            try:
                send_email(
                    prop.owner_email,
                    f"Progress on {prop.name}",
                    f"Hello {prop.owner_name or ''},\n\n"
                    f"You can follow how {prop.name} is getting ready for guests "
                    f"here. The page updates as work moves along:\n{link}\n\n"
                    f"{settings.company_name}",
                )
                emailed = True
            except ChannelError as e:
                error = str(e)

    return {"link": link, "emailed": emailed, "error": error}


@router.delete(
    "/{property_id}/owner-link",
    status_code=204,
    dependencies=[Depends(staff)],
    summary="Turn off the owner's link (a new one can be made later)",
)
def stop_sharing(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    prop.owner_token = None
    db.commit()


@router.post(
    "/{property_id}/photo",
    response_model=PropertyOut,
    dependencies=[Depends(staff)],
    summary="Set the property's cover photo (replaces any earlier one)",
)
async def upload_property_photo(
    file: UploadFile = File(...),
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db),
):
    key = await media.save_upload(db, file, f"properties/{prop.id}")
    old, prop.photo_path = prop.photo_path, key

    media.remove(db, [old])
    db.commit()

    return _with_covers(db, [prop])[0]


@router.delete(
    "/{property_id}/photo",
    response_model=PropertyOut,
    dependencies=[Depends(staff)],
    summary="Remove the cover photo (the newest inspection photo is used again)",
)
def delete_property_photo(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    old, prop.photo_path = prop.photo_path, None

    media.remove(db, [old])
    db.commit()

    return _with_covers(db, [prop])[0]


@router.get(
    "/{property_id}/checklist",
    response_model=list[ChecklistLine],
    summary="What this property must have (from the catalog and its size)",
)
def property_checklist(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    out = []

    for item in db.scalars(
        select(CatalogItem)
        .where(CatalogItem.active.is_(True))
        .order_by(CatalogItem.category, CatalogItem.name)
    ):
        need = required_qty(item, prop)

        if need > 0:
            out.append(
                ChecklistLine(
                    catalog_item_id=item.id,
                    key=item.key,
                    name=item.name,
                    category=item.category,
                    unit=item.unit,
                    required_qty=need,
                    not_needed=item.id in (prop.excluded_items or []),
                )
            )

    return out


@router.get(
    "/{property_id}/readiness",
    response_model=ReadinessOut,
    summary="Stage and progress at a glance",
)
def readiness(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    stage.recompute(db, prop)
    db.commit()

    findings = db.scalars(
        select(Finding).where(Finding.property_id == prop.id)
    ).all()

    prs = db.scalars(
        select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id)
    ).all()

    last = db.scalar(
        select(Inspection.id)
        .where(Inspection.property_id == prop.id)
        .order_by(Inspection.inspected_at.desc())
        .limit(1)
    )

    outstanding = sum(
        f.shortfall_qty * f.unit_price_estimate
        for f in findings
        if f.status in (FindingStatus.open, FindingStatus.requested)
    )

    return ReadinessOut(
        property=_with_covers(db, [prop])[0],
        stage=prop.stage,
        last_inspection_id=last,
        open_findings=sum(1 for f in findings if f.status == FindingStatus.open),
        findings_by_status=dict(Counter(f.status.value for f in findings)),
        purchase_requests_by_status=dict(Counter(p.status.value for p in prs)),
        estimate_outstanding=round(outstanding, 2),
        currency=settings.currency,
    )
