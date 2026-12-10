"""Order document, store carts and master-list import."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import anyone, get_property, staff
from ..models import OrderRecordSnapshot, Property, User
from ..schemas import OrderSnapshotDetailOut, OrderSnapshotOut
from ..services import order_doc

router = APIRouter(tags=["Order document"])


@router.get("/properties/{property_id}/order-document", dependencies=[Depends(anyone)],
            summary="Everything ordered for this unit, what's still not ordered, and decor to pick by hand")
def order_document(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return order_doc.order_document(db, prop)


@router.get("/properties/{property_id}/order-document.csv", dependencies=[Depends(anyone)],
            summary="The same record as a spreadsheet (CSV) with clickable product links")
def order_document_csv(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return Response(order_doc.order_document_csv(db, prop), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="order-{prop.code}.csv"'})


def _snapshot(db: Session, prop: Property, snapshot_id: int) -> OrderRecordSnapshot:
    snap = db.get(OrderRecordSnapshot, snapshot_id)
    if snap is None or snap.property_id != prop.id:
        raise HTTPException(404, "No such saved copy for this property")
    return snap


@router.get("/properties/{property_id}/order-record/snapshots", response_model=list[OrderSnapshotOut],
            dependencies=[Depends(staff)],
            summary="Dated copies of the order record, saved automatically when a plan is approved, confirmed, "
                    "delivered or installed (newest first)")
def snapshots(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return order_doc.snapshots(db, prop)


@router.post("/properties/{property_id}/order-record/snapshots", response_model=OrderSnapshotOut, status_code=201,
             summary="Save a copy of the order record now")
def save_snapshot(prop: Property = Depends(get_property), db: Session = Depends(get_db), user: User = Depends(staff)):
    snap = order_doc.snapshot(db, prop, "manual", actor=user.name, force=True)
    db.commit()
    return snap


@router.get("/properties/{property_id}/order-record/snapshots/{snapshot_id}", response_model=OrderSnapshotDetailOut,
            dependencies=[Depends(staff)], summary="One saved copy, with the full record as it was")
def snapshot_detail(snapshot_id: int, prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return _snapshot(db, prop, snapshot_id)


@router.get("/properties/{property_id}/order-record/snapshots/{snapshot_id}/csv", dependencies=[Depends(staff)],
            summary="One saved copy as a spreadsheet (CSV)")
def snapshot_csv(snapshot_id: int, prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    snap = _snapshot(db, prop, snapshot_id)
    return Response(order_doc.snapshot_csv(prop, snap), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{prop.code}-order-record-{snap.created_at:%Y-%m-%d}.csv"'})


@router.get("/properties/{property_id}/carts", dependencies=[Depends(staff)],
            summary="Items to buy grouped by store, with product links (and an Amazon cart link when possible)")
def carts(prop: Property = Depends(get_property), db: Session = Depends(get_db)):
    return order_doc.carts(db, prop)


@router.post("/catalog/import", dependencies=[Depends(staff)],
             summary="Load the master supply list from a CSV (name, category, price, rule, qty, store, link, item_type, decor)")
async def import_catalog(file: UploadFile, replace: bool = False, db: Session = Depends(get_db)):
    try:
        text = (await file.read()).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "Save the sheet as CSV (UTF-8) and upload it again")
    return order_doc.import_catalog(db, text, replace)
    