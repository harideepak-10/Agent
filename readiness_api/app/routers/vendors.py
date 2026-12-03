from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_vendor, anyone, staff
from ..models import Channel, Vendor
from ..schemas import VendorIn, VendorOut, VendorUpdate

router = APIRouter(prefix="/vendors", tags=["Vendors"], dependencies=[Depends(anyone)])


def _check_contact(channel: Channel, email, whatsapp) -> None:
    if channel in (Channel.email, Channel.email_and_whatsapp) and not email:
        raise HTTPException(422, "This channel needs an email address")
    if channel in (Channel.whatsapp, Channel.email_and_whatsapp) and not whatsapp:
        raise HTTPException(422, "This channel needs a WhatsApp number")


@router.post("", response_model=VendorOut, status_code=201, dependencies=[Depends(staff)])
def create_vendor(body: VendorIn, db: Session = Depends(get_db)):
    _check_contact(body.channel, body.email, body.whatsapp)
    v = Vendor(**body.model_dump())
    db.add(v)
    db.commit()
    return v


@router.get("", response_model=list[VendorOut])
def list_vendors(include_inactive: bool = False, db: Session = Depends(get_db)):
    stmt = select(Vendor).where((Vendor.notes.is_(None)) | (Vendor.notes != "system:online")) \
        .order_by(Vendor.priority, Vendor.name)
    if not include_inactive:
        stmt = stmt.where(Vendor.active.is_(True))
    return db.scalars(stmt).all()


@router.get("/{vendor_id}", response_model=VendorOut)
def read_vendor(v: Vendor = Depends(get_vendor)):
    return v


@router.patch("/{vendor_id}", response_model=VendorOut, dependencies=[Depends(staff)])
def update_vendor(body: VendorUpdate, v: Vendor = Depends(get_vendor), db: Session = Depends(get_db)):
    changes = body.model_dump(exclude_unset=True)
    _check_contact(changes.get("channel", v.channel), changes.get("email", v.email), changes.get("whatsapp", v.whatsapp))
    for k, val in changes.items():
        setattr(v, k, val)
    db.commit()
    return v


@router.delete("/{vendor_id}", status_code=204, summary="Deactivate (kept for history)", dependencies=[Depends(staff)])
def deactivate_vendor(v: Vendor = Depends(get_vendor), db: Session = Depends(get_db)):
    v.active = False
    db.commit()
