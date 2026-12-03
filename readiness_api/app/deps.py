"""Shared dependencies: auth, lookups, serialisers."""
from __future__ import annotations

import hmac
import logging

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import Inspection, Property, PurchaseRequest, Vendor
from .schemas import PurchaseRequestOut
from .services.procurement import vendor_link

log = logging.getLogger(__name__)
if not settings.api_keys:
    log.warning("API_KEYS is empty — the API is open. Set API_KEYS before going live.")


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    if not settings.api_keys:
        return
    if not x_api_key or not any(hmac.compare_digest(x_api_key, k) for k in settings.api_keys):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid X-API-Key")


def get_property(property_id: int, db: Session = Depends(get_db)) -> Property:
    p = db.get(Property, property_id)
    if not p:
        raise HTTPException(404, f"Property {property_id} not found")
    return p


def get_inspection(inspection_id: int, db: Session = Depends(get_db)) -> Inspection:
    i = db.get(Inspection, inspection_id)
    if not i:
        raise HTTPException(404, f"Inspection {inspection_id} not found")
    return i


def get_vendor(vendor_id: int, db: Session = Depends(get_db)) -> Vendor:
    v = db.get(Vendor, vendor_id)
    if not v:
        raise HTTPException(404, f"Vendor {vendor_id} not found")
    return v


def get_pr(request_id: int, db: Session = Depends(get_db)) -> PurchaseRequest:
    pr = db.get(PurchaseRequest, request_id)
    if not pr:
        raise HTTPException(404, f"Purchase request {request_id} not found")
    return pr


def pr_out(pr: PurchaseRequest) -> PurchaseRequestOut:
    data = {c: getattr(pr, c) for c in PurchaseRequestOut.model_fields if hasattr(pr, c) and c not in ("lines", "events")}
    data.update(vendor_name=pr.vendor.name, vendor_link=vendor_link(pr), lines=pr.lines, events=pr.events)
    return PurchaseRequestOut.model_validate(data)
