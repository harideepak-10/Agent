"""Work out where a property is on its way to guest-ready."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import notify
from ..models import Finding, FindingStatus, Inspection, PRStatus, Property, PropertyStage, PurchaseRequest

PURCHASING = {PRStatus.pending_approval, PRStatus.approved, PRStatus.sent, PRStatus.quote_review}
IN_TRANSIT = {PRStatus.confirmed, PRStatus.dispatched}


def recompute(db: Session, prop: Property) -> PropertyStage:
    has_inspection = db.scalar(select(Inspection.id).where(
        Inspection.property_id == prop.id, Inspection.status == "analyzed").limit(1)) is not None
    findings = Counter(f.status for f in db.scalars(select(Finding).where(Finding.property_id == prop.id)))
    prs = Counter(p.status for p in db.scalars(select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id)))

    if not has_inspection:
        stage = PropertyStage.awaiting_inspection
    elif findings[FindingStatus.open]:
        stage = PropertyStage.gaps_found
    elif any(prs[s] for s in PURCHASING):
        stage = PropertyStage.purchasing
    elif any(prs[s] for s in IN_TRANSIT):
        stage = PropertyStage.in_transit
    elif prs[PRStatus.delivered] or findings[FindingStatus.delivered]:
        stage = PropertyStage.awaiting_install
    else:
        stage = PropertyStage.ready
    if stage == PropertyStage.ready and prop.stage not in (None, PropertyStage.ready) and has_inspection:
        notify.add(db, "ready", f"{prop.name} is guest-ready", "Everything on the list is in place.",
                   f"/properties/{prop.id}", prop.id, audience="all")
    prop.stage = stage
    return stage
