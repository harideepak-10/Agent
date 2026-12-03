from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import anyone, staff
from ..models import CatalogItem
from ..schemas import CatalogItemIn, CatalogItemOut, CatalogItemUpdate

router = APIRouter(prefix="/catalog", tags=["Catalog"], dependencies=[Depends(anyone)])


@router.get("", response_model=list[CatalogItemOut])
def list_items(include_inactive: bool = False, db: Session = Depends(get_db)):
    stmt = select(CatalogItem).order_by(CatalogItem.category, CatalogItem.name)
    if not include_inactive:
        stmt = stmt.where(CatalogItem.active.is_(True))
    return db.scalars(stmt).all()


@router.post("", response_model=CatalogItemOut, status_code=201, dependencies=[Depends(staff)])
def create_item(body: CatalogItemIn, db: Session = Depends(get_db)):
    item = CatalogItem(**body.model_dump())
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"Catalog key {body.key} already exists")
    return item


@router.patch("/{item_id}", response_model=CatalogItemOut, dependencies=[Depends(staff)])
def update_item(item_id: int, body: CatalogItemUpdate, db: Session = Depends(get_db)):
    item = db.get(CatalogItem, item_id)
    if not item:
        raise HTTPException(404, "Catalog item not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(item, k, v)
    db.commit()
    return item


@router.delete("/{item_id}", status_code=204, dependencies=[Depends(staff)],
               summary="Delete an item (kept hidden for history if inspections or orders used it)")
def delete_item(item_id: int, db: Session = Depends(get_db)):
    from ..models import Finding, InspectionItem
    item = db.get(CatalogItem, item_id)
    if not item:
        raise HTTPException(404, "Catalog item not found")
    used = db.scalar(select(Finding.id).where(Finding.catalog_item_id == item_id).limit(1)) or \
        db.scalar(select(InspectionItem.id).where(InspectionItem.catalog_item_id == item_id).limit(1))
    if used:
        item.active = False
        item.key = f"{item.key}__deleted_{item.id}"   # frees the key for a new item
    else:
        db.delete(item)
    db.commit()
