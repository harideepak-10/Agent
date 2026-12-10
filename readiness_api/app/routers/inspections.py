from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from .. import media
from ..db import get_db
from ..deps import get_inspection, get_property, pr_out, anyone, staff
from ..llm import get_llm
from ..models import CatalogItem, Condition, Inspection, InspectionItem, InspectionPhoto, Property, User
from ..schemas import (
    AnalysisOut, FindingOut, InspectionCreate, InspectionItemIn, InspectionItemOut, InspectionOut, PhotoOut,
)
from ..services import notify, onboarding, procurement, stage
from ..services.analysis import analyse

router = APIRouter(tags=["Inspections"], dependencies=[Depends(anyone)])



def _photo_out(p: InspectionPhoto) -> PhotoOut:
    return PhotoOut(id=p.id, item_id=p.item_id, caption=p.caption, url=media.url(p.path))


def _inspection_out(i: Inspection) -> InspectionOut:
    data = {k: getattr(i, k) for k in InspectionOut.model_fields if k != "photos"}
    data["photos"] = [_photo_out(p) for p in i.photos]
    return InspectionOut.model_validate(data)


def _build_item(db: Session, data: InspectionItemIn) -> InspectionItem:
    cat: Optional[CatalogItem] = None
    if data.catalog_item_id:
        cat = db.get(CatalogItem, data.catalog_item_id)
        if not cat:
            raise HTTPException(422, f"Catalog item {data.catalog_item_id} not found")
    elif not data.name:
        raise HTTPException(422, "Each item needs catalog_item_id or name")
    if data.not_applicable:
        if not cat:
            raise HTTPException(422, "'Not needed' only applies to checklist items")
        return InspectionItem(catalog_item_id=cat.id, name=cat.name, category=cat.category, present_qty=0,
                              damaged_qty=0, condition=Condition.good, not_applicable=True, notes=data.notes)
    if data.damaged_qty > data.present_qty:
        raise HTTPException(422, f"{data.name or cat.name}: damaged_qty can't be more than present_qty")
    condition = data.condition or (
        Condition.missing if data.present_qty == 0 else Condition.damaged if data.damaged_qty > 0 else Condition.good)
    return InspectionItem(
        catalog_item_id=cat.id if cat else None, name=cat.name if cat else data.name,
        category=cat.category if cat else (data.category or "General"),
        present_qty=data.present_qty, damaged_qty=data.damaged_qty, condition=condition,
        needed_qty=None if cat else data.needed_qty, notes=data.notes,
    )


def _run_analysis(db: Session, insp: Inspection) -> AnalysisOut:
    findings, summary, ai_used, ai_error = analyse(db, insp, get_llm())
    created = []
    if settings.auto_create_requests and findings:
        created, _ = procurement.auto_requests(db, insp.property, requested_by="agent")
    prop = insp.property
    if findings:
        notify.add(db, "approval" if created else "inspection",
                   f"Inspection of {prop.name}: {len(findings)} item{'s' if len(findings) != 1 else ''} needed",
                   (summary or "") + (" The purchase plan is waiting for approval." if created else ""),
                   f"/properties/{prop.id}?tab={'purchases' if created else 'findings'}", prop.id)
    stage.recompute(db, prop)
    onboarding.sync_property(db, prop)          # "Property inspection" is done; "Supplies" may have moved on
    db.commit()
    return AnalysisOut(inspection_id=insp.id, summary=summary, ai_used=ai_used, ai_error=ai_error,
                       findings=[FindingOut.model_validate(f) for f in findings])


@router.post("/properties/{property_id}/inspections", response_model=InspectionOut, status_code=201,
             summary="Record an inspection (set submit=true to analyse straight away)")
def create_inspection(body: InspectionCreate, prop: Property = Depends(get_property), db: Session = Depends(get_db),
                      user: User = Depends(anyone)):
    insp = Inspection(property=prop, inspector_name=body.inspector_name or user.name, general_notes=body.general_notes)
    if body.inspected_at:
        insp.inspected_at = body.inspected_at
    seen = set()
    for it in body.items:
        if it.catalog_item_id:
            if it.catalog_item_id in seen:
                raise HTTPException(422, f"Catalog item {it.catalog_item_id} appears twice")
            seen.add(it.catalog_item_id)
        insp.items.append(_build_item(db, it))
    db.add(insp)
    db.flush()
    if body.submit:
        insp.status = "submitted"
        _run_analysis(db, insp)
    else:
        onboarding.sync_property(db, prop)      # a saved draft puts "Property inspection" in progress
        db.commit()
    db.refresh(insp)
    return _inspection_out(insp)


@router.get("/properties/{property_id}/inspections", response_model=list[InspectionOut])
def list_inspections(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    rows = db.scalars(select(Inspection).where(Inspection.property_id == prop.id).order_by(Inspection.inspected_at.desc()))
    return [_inspection_out(i) for i in rows]


@router.get("/inspections/{inspection_id}", response_model=InspectionOut)
def read_inspection(insp: Inspection = Depends(get_inspection)):
    return _inspection_out(insp)


@router.post("/inspections/{inspection_id}/items", response_model=InspectionItemOut, status_code=201)
def add_item(body: InspectionItemIn, insp: Inspection = Depends(get_inspection), db: Session = Depends(get_db)):
    if insp.status != "draft":
        raise HTTPException(409, "Inspection already submitted. Start a new inspection instead.")
    if body.catalog_item_id and any(i.catalog_item_id == body.catalog_item_id for i in insp.items):
        raise HTTPException(409, "That catalog item is already recorded. Update it instead.")
    item = _build_item(db, body)
    insp.items.append(item)
    db.commit()
    return item


@router.put("/inspections/{inspection_id}/items/{item_id}", response_model=InspectionItemOut)
def replace_item(item_id: int, body: InspectionItemIn, insp: Inspection = Depends(get_inspection),
                 db: Session = Depends(get_db)):
    if insp.status != "draft":
        raise HTTPException(409, "Inspection already submitted")
    item = next((i for i in insp.items if i.id == item_id), None)
    if not item:
        raise HTTPException(404, "Item not found on this inspection")
    new = _build_item(db, body)
    for attr in ("catalog_item_id", "name", "category", "present_qty", "damaged_qty", "condition", "needed_qty", "not_applicable", "notes"):
        setattr(item, attr, getattr(new, attr))
    db.commit()
    return item


@router.post("/inspections/{inspection_id}/photos", response_model=PhotoOut, status_code=201)
async def upload_photo(file: UploadFile = File(...), caption: Optional[str] = Form(None), item_id: Optional[int] = Form(None),
                       insp: Inspection = Depends(get_inspection), db: Session = Depends(get_db)):
    if item_id and not any(i.id == item_id for i in insp.items):
        raise HTTPException(404, "Item not found on this inspection")
    key = await media.save_upload(db, file, f"inspections/{insp.id}")
    photo = InspectionPhoto(inspection=insp, item_id=item_id, path=key, caption=caption)
    db.add(photo)
    db.commit()
    return _photo_out(photo)


@router.post("/inspections/{inspection_id}/submit", response_model=AnalysisOut,
             summary="Submit and let the AI work out what's missing")
def submit_inspection(insp: Inspection = Depends(get_inspection), db: Session = Depends(get_db)):
    if insp.status == "analyzed":
        raise HTTPException(409, "Already analysed. Use /reanalyse to run it again.")
    insp.status = "submitted"
    return _run_analysis(db, insp)


@router.post("/inspections/{inspection_id}/reanalyse", response_model=AnalysisOut,
             summary="Run the analysis again (e.g. after the catalog or property size changed)")
def reanalyse(insp: Inspection = Depends(get_inspection), db: Session = Depends(get_db)):
    if insp.status == "draft":
        raise HTTPException(409, "Submit the inspection first")
    return _run_analysis(db, insp)
    