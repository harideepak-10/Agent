"""Shared dependencies: auth, lookups, serialisers."""
from __future__ import annotations

import hmac
import logging

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from .auth import decode_token
from .config import settings
from .db import get_db
from .models import Inspection, Property, PurchaseRequest, Role, User, Vendor
from .schemas import PurchaseRequestOut
from .services.procurement import vendor_link

log = logging.getLogger(__name__)
if settings.jwt_secret == "dev-only-change-me":
    log.warning("JWT_SECRET is not set — using an insecure development secret.")


def current_user(authorization: str | None = Header(default=None),
                 x_api_key: str | None = Header(default=None, alias="X-API-Key"),
                 db: Session = Depends(get_db)) -> User:
    """Logged-in user (Bearer token from /auth/login), or an integration using X-API-Key."""
    if authorization and authorization.lower().startswith("bearer "):
        uid = decode_token(authorization[7:].strip())
        user = db.get(User, uid) if uid else None
        if user and user.active:
            return user
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your session has expired. Please sign in again.")
    if x_api_key and settings.api_keys and any(hmac.compare_digest(x_api_key, k) for k in settings.api_keys):
        return User(id=0, name="API integration", email="api@local", password_hash="", role=Role.admin, active=True)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")


def require_roles(*roles: Role):
    def check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have permission to do this.")
        return user
    return check


staff = require_roles(Role.admin, Role.manager)            # approvals, vendors, catalog
anyone = current_user                                       # any signed-in user
admin_only = require_roles(Role.admin)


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
    from .services.procurement import group_members
    from sqlalchemy.orm import object_session
    db = object_session(pr)
    members = group_members(db, pr) if db is not None else [pr]
    data.update(vendor_name=pr.vendor.name, vendor_email=pr.vendor.email, vendor_whatsapp=pr.vendor.whatsapp,
                group_size=len(members), group_vendors=[m.vendor.name for m in members],
                vendor_link=vendor_link(pr), lines=pr.lines, events=pr.events)
    return PurchaseRequestOut.model_validate(data)
