"""Order document, store carts and master-list import."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import anyone, get_property, staff
from ..models import Property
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
