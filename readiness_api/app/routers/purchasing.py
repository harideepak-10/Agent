from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import get_pr, get_property, get_vendor, pr_out, anyone, staff
from ..models import Finding, PRStatus, Property, PurchaseRequest, User, Vendor
from ..schemas import (
    AcceptIn, ApproveIn, AutoPurchaseOut, BoughtIn, DecideIn, FindingOut, PurchaseRequestCreate, PurchaseRequestOut, QuoteIn, RejectIn,
    StatusUpdateIn, StoreWebhookIn,
)
from ..services import procurement, stage
from ..services.procurement import ProcurementError
from ..stores import StoreError

router = APIRouter(tags=["Purchasing"], dependencies=[Depends(anyone)])
webhooks = APIRouter(tags=["Webhooks"])


def _done(db: Session, pr: PurchaseRequest) -> PurchaseRequestOut:
    stage.recompute(db, pr.property)
    db.commit()
    db.refresh(pr)
    return pr_out(pr)


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ProcurementError as e:
        raise HTTPException(409, str(e))
    except StoreError as e:
        raise HTTPException(502, str(e))


@router.get("/purchase-requests", response_model=list[PurchaseRequestOut])
def list_requests(status: Optional[PRStatus] = None, property_id: Optional[int] = None,
                  vendor_id: Optional[int] = None, db: Session = Depends(get_db)):
    stmt = select(PurchaseRequest).order_by(PurchaseRequest.created_at.desc())
    if status:
        stmt = stmt.where(PurchaseRequest.status == status)
    if property_id:
        stmt = stmt.where(PurchaseRequest.property_id == property_id)
    if vendor_id:
        stmt = stmt.where(PurchaseRequest.vendor_id == vendor_id)
    return [pr_out(p) for p in db.scalars(stmt.limit(200))]


@router.post("/properties/{property_id}/purchase-requests", response_model=PurchaseRequestOut, status_code=201,
             summary="Create a request for chosen findings and vendor")
def create_request(body: PurchaseRequestCreate, prop: Property = Depends(get_property), db: Session = Depends(get_db),
                   user: User = Depends(staff)):
    vendor = db.get(Vendor, body.vendor_id)
    if not vendor:
        raise HTTPException(404, "Vendor not found")
    findings = db.scalars(select(Finding).where(Finding.id.in_(body.finding_ids))).all()
    if len(findings) != len(set(body.finding_ids)):
        raise HTTPException(404, "Some findings were not found")
    pr = _guard(procurement.create_request, db, prop, vendor, findings, body.requested_by or user.name,
                body.needed_by, body.notes)
    return _done(db, pr)


@router.post("/properties/{property_id}/purchase-requests/auto", response_model=AutoPurchaseOut, status_code=201,
             summary="Draft the buying plan: every vendor in the city gets the open items at catalog prices")
def auto_requests(prop: Property = Depends(get_property), db: Session = Depends(get_db), _: User = Depends(staff)):
    created, unassigned = procurement.auto_requests(db, prop, requested_by="agent")
    stage.recompute(db, prop)
    db.commit()
    return AutoPurchaseOut(created=[pr_out(p) for p in created],
                           unassigned_findings=[FindingOut.model_validate(f) for f in unassigned])


@router.get("/purchase-requests/{request_id}", response_model=PurchaseRequestOut)
def read_request(pr: PurchaseRequest = Depends(get_pr)):
    return pr_out(pr)


@router.post("/purchase-requests/{request_id}/approve", response_model=PurchaseRequestOut,
             summary="Approve the plan: checks Amazon/Flipkart, buys online what's the same or cheaper, sends the rest to vendors at catalog price")
def approve(body: ApproveIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
            user: User = Depends(staff)):
    _guard(procurement.approve, db, pr, body.approved_by or user.name)
    return _done(db, pr)


@router.get("/purchase-requests/{request_id}/plan",
            summary="Buying plan: each item's catalog price, online price, and who is supplying it")
def buying_plan(pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db)):
    from ..services.compare import plan
    return plan(db, pr)


@router.get("/purchase-requests/{request_id}/comparison", include_in_schema=False)
def comparison(pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db)):
    from ..services.compare import plan
    return plan(db, pr)


@router.post("/purchase-requests/{request_id}/online-prices",
             summary="Check Amazon / Flipkart (ONLINE_PRICE_SITES) now, before approving (approval checks anyway)")
def online_prices(pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db), _: User = Depends(staff)):
    from ..services.compare import check_online
    out = _guard(check_online, db, pr)
    db.commit()
    return out


@router.post("/purchase-requests/{request_id}/decide", response_model=PurchaseRequestOut,
             summary="Best price: give each item to the cheapest supplier (or your choice) and close the other vendors")
def decide(body: DecideIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
           user: User = Depends(staff)):
    _guard(procurement.decide, db, pr, user.name, body.choices)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/track", response_model=PurchaseRequestOut,
             summary="Refresh courier tracking (AfterShip) for this order's tracking number")
def track(pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db), _: User = Depends(staff)):
    from ..services.tracking import refresh
    _guard(refresh, pr)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/bought", response_model=PurchaseRequestOut,
             summary="Online items: you bought them from the links (order number and amount paid are optional)")
def bought(body: BoughtIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
           user: User = Depends(staff)):
    _guard(procurement.mark_bought, pr, user.name, body.order_id, body.amount_paid, body.note, body.tracking_number)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/reject", response_model=PurchaseRequestOut)
def reject(body: RejectIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
           user: User = Depends(staff)):
    _guard(procurement.reject, pr, body.rejected_by or user.name, body.reason)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/cancel", response_model=PurchaseRequestOut)
def cancel(body: RejectIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
           user: User = Depends(staff)):
    _guard(procurement.cancel, pr, f"team:{body.rejected_by or user.name}", body.reason)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/resend", response_model=PurchaseRequestOut,
             summary="Send again (e.g. after fixing email / WhatsApp settings)")
def resend(body: ApproveIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
           user: User = Depends(staff)):
    _guard(procurement.resend, pr, f"team:{body.approved_by or user.name}")
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/accept", response_model=PurchaseRequestOut,
             summary="Record the vendor's reply yourself (e.g. by phone): items they accept, optional prices. You confirm it next")
def team_accept(body: AcceptIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
                user: User = Depends(staff)):
    _guard(procurement.accept, pr, body.line_ids, body.eta, body.note, f"team:{user.name}", body.prices)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/status", response_model=PurchaseRequestOut,
             summary="Update delivery progress: confirmed → dispatched → delivered → installed")
def update_status(body: StatusUpdateIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db),
                  user: User = Depends(staff)):
    _guard(procurement.update_status, pr, body.status, f"team:{body.actor or user.name}", body.carrier, body.tracking_number,
           body.tracking_url, body.eta, body.note)
    return _done(db, pr)


@router.post("/purchase-requests/{request_id}/refresh", response_model=PurchaseRequestOut,
             summary="Online-store orders: fetch the latest status from the store")
def refresh(pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db), _: User = Depends(staff)):
    _guard(procurement.refresh_from_store, pr)
    return _done(db, pr)


@webhooks.post("/webhooks/store", response_model=PurchaseRequestOut,
               summary="Online store pushes order updates here (header X-Webhook-Secret)")
def store_webhook(body: StoreWebhookIn, x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
                  db: Session = Depends(get_db)):
    if not settings.store_webhook_secret or not x_webhook_secret or \
            not hmac.compare_digest(x_webhook_secret, settings.store_webhook_secret):
        raise HTTPException(401, "Invalid webhook secret")
    pr = db.scalar(select(PurchaseRequest).where(PurchaseRequest.external_order_id == body.external_order_id))
    if not pr:
        raise HTTPException(404, "No purchase request with that store order id")
    procurement.apply_store_update(pr, body.model_dump())
    return _done(db, pr)
