"""Owner side: a private, read-only page per property showing how far it is from guest-ready. No login needed.
The team creates (or turns off) the link on the property page."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import media
from ..config import settings
from ..db import get_db
from ..models import Finding, FindingStatus, Inspection, Property, PropertyStage, PurchaseRequest
from ..services import reminders, reports

router = APIRouter(prefix="/owner/p", tags=["Owner link"])
PAGE = (Path(__file__).resolve().parent.parent / "web" / "owner.html").read_text(encoding="utf-8")

STEPS = [
    (PropertyStage.awaiting_inspection, "Inspection", "We'll inspect the property and list anything it needs."),
    (PropertyStage.gaps_found, "List made", "The inspection found things to buy or replace."),
    (PropertyStage.purchasing, "Buying", "We're getting prices and ordering what's needed."),
    (PropertyStage.in_transit, "On the way", "Orders are placed and being delivered."),
    (PropertyStage.awaiting_install, "Installing", "Everything has arrived and is being set up."),
    (PropertyStage.ready, "Guest-ready", "Everything on the list is in place."),
]
NEED_LABEL = {FindingStatus.open: "To buy", FindingStatus.requested: "Getting prices",
              FindingStatus.ordered: "Ordered", FindingStatus.delivered: "Delivered, being set up"}


def owner_link(prop: Property) -> str:
    return f"{settings.public_base_url}/owner/p/{prop.owner_token}"


def _by_token(token: str, db: Session) -> Property:
    prop = db.scalar(select(Property).where(Property.owner_token == token)) if token else None
    if not prop:
        raise HTTPException(404, "This link is not valid")
    return prop


@router.get("/{token}", response_class=HTMLResponse, include_in_schema=False)
def owner_page(token: str, db: Session = Depends(get_db)):
    _by_token(token, db)
    return HTMLResponse(PAGE)


@router.get("/{token}/data")
def owner_data(token: str, db: Session = Depends(get_db)):
    prop = _by_token(token, db)
    inspections = db.scalars(select(Inspection).where(Inspection.property_id == prop.id, Inspection.status == "analyzed")
                             .order_by(Inspection.inspected_at.desc())).all()
    last = inspections[0] if inspections else None
    needs = db.scalars(select(Finding).where(Finding.property_id == prop.id,
                                             Finding.status.in_(list(NEED_LABEL))).order_by(Finding.category, Finding.name)).all()
    fixed = db.scalars(select(Finding).where(Finding.property_id == prop.id, Finding.status == FindingStatus.resolved)
                       .order_by(Finding.updated_at.desc()).limit(30)).all()
    orders = db.scalars(select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id,
                                                      PurchaseRequest.status.in_(reports.COMMITTED))).all()
    index = [s for s, *_ in STEPS].index(prop.stage)
    cover = media.url(prop.photo_path) if prop.photo_path else None
    photos = [media.url(ph.path) for ph in (last.photos if last else [])][:12]
    at = reminders.as_utc(last.inspected_at) if last else None
    return {
        "company": settings.company_name,
        "name": prop.name, "code": prop.code, "city": prop.city, "address": prop.address,
        "cover_url": cover or (photos[0] if photos else None),
        "stage": prop.stage.value, "step": index,
        "steps": [{"label": label, "about": about} for _, label, about in STEPS],
        "last_inspection": {"at": at.isoformat(), "summary": last.ai_summary} if last else None,
        "next_inspection_due": (lambda d: d.isoformat() if d else None)(reminders.next_inspection_due(prop, at)),
        "needs": [{"name": f.name, "qty": f.shortfall_qty, "category": f.category, "status": NEED_LABEL[f.status]}
                  for f in needs],
        "done": [{"name": f.name, "qty": f.shortfall_qty} for f in fixed],
        "spent": round(sum(reports.line_cost(l) for o in orders for l in o.lines), 2),
        "currency": orders[0].currency if orders else settings.currency,
        "photos": photos,
    }
