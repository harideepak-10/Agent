"""Vendor side: each purchase request has a private link (token). The vendor accepts the items
they can supply at our catalog price, then reports dispatch and delivery. No login needed."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import PRStatus, PurchaseRequest
from ..schemas import AcceptIn
from ..services import procurement, stage
from ..services.procurement import ProcurementError

router = APIRouter(prefix="/vendor/r", tags=["Vendor link"])
PAGE = (Path(__file__).resolve().parent.parent / "web" / "vendor.html").read_text(encoding="utf-8")
CLOSED = (PRStatus.installed, PRStatus.cancelled, PRStatus.rejected, PRStatus.pending_approval)


class VendorStatusIn(BaseModel):
    status: PRStatus
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    eta: Optional[str] = None
    note: Optional[str] = None


def _by_token(token: str, db: Session) -> PurchaseRequest:
    pr = db.scalar(select(PurchaseRequest).where(PurchaseRequest.vendor_token == token))
    if not pr or pr.status == PRStatus.pending_approval or pr.buy_online:
        raise HTTPException(404, "This link is not valid")
    return pr


def _view(pr: PurchaseRequest) -> dict:
    p = pr.property
    return {
        "company": settings.company_name,
        "number": pr.number, "status": pr.status.value, "currency": pr.currency,
        "vendor": pr.vendor.name,
        "deliver_to": p.address, "city": p.city,
        "site_contact": {"name": p.site_contact_name, "phone": p.site_contact_phone},
        "needed_by": pr.needed_by.isoformat() if pr.needed_by else None,
        "lines": [{"id": l.id, "name": l.name, "qty": l.qty, "unit": l.unit, "unit_price": l.unit_price_estimate, "your_price": l.unit_price_quoted,
                   "available": l.available, "note": l.note} for l in pr.lines],
        "total": pr.estimate_total,
        "open_total": round(sum(l.qty * l.unit_price_estimate for l in pr.lines if l.available is None), 2),
        "quoted_total": pr.quoted_total, "eta": pr.eta, "carrier": pr.carrier,
        "tracking_number": pr.tracking_number, "tracking_url": pr.tracking_url,
        "best_price": procurement.is_best_price(pr),
        "reply_by": pr.reply_by.isoformat() if pr.reply_by else None,
        "can_accept": pr.status in (PRStatus.sent, PRStatus.approved) and any(l.available is None for l in pr.lines),
        "next_statuses": [s.value for s in (PRStatus.dispatched, PRStatus.delivered)
                          if s in procurement.FLOW.get(pr.status, set())],
        "closed": pr.status in CLOSED,
    }


@router.get("/{token}", response_class=HTMLResponse, include_in_schema=False)
def vendor_page(token: str, db: Session = Depends(get_db)):
    _by_token(token, db)
    return HTMLResponse(PAGE)


@router.get("/{token}/data")
def vendor_data(token: str, db: Session = Depends(get_db)):
    return _view(_by_token(token, db))


@router.post("/{token}/accept")
def vendor_accept(token: str, body: AcceptIn, db: Session = Depends(get_db)):
    pr = _by_token(token, db)
    try:
        procurement.accept(pr, body.line_ids, body.eta, body.note, "vendor", body.prices)
    except ProcurementError as e:
        raise HTTPException(409, str(e))
    stage.recompute(db, pr.property)
    db.commit()
    return _view(pr)


@router.post("/{token}/status")
def vendor_status(token: str, body: VendorStatusIn, db: Session = Depends(get_db)):
    pr = _by_token(token, db)
    if body.status not in (PRStatus.dispatched, PRStatus.delivered):
        raise HTTPException(422, "Vendors can set dispatched or delivered")
    try:
        procurement.update_status(pr, body.status, "vendor", body.carrier, body.tracking_number,
                                  body.tracking_url, body.eta, body.note)
    except ProcurementError as e:
        raise HTTPException(409, str(e))
    stage.recompute(db, pr.property)
    db.commit()
    return _view(pr)
