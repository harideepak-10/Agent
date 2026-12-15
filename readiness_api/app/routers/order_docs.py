
"""Order document, store carts, catalog import and attachment extraction."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import anyone, get_property, staff
from ..models import OrderRecordSnapshot, Property, User
from ..schemas import OrderSnapshotDetailOut, OrderSnapshotOut
from ..services import order_doc, catalog_extract

router = APIRouter(tags=["Order document"])

MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024


@router.get(
    "/properties/{property_id}/order-document",
    dependencies=[Depends(anyone)],
    summary="Everything ordered for this unit, what's still not ordered, and decor to pick by hand"
)
def order_document(
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db)
):
    return order_doc.order_document(db, prop)


@router.get(
    "/properties/{property_id}/order-document.csv",
    dependencies=[Depends(anyone)],
    summary="The same record as a spreadsheet (CSV) with clickable product links"
)
def order_document_csv(
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db)
):
    return Response(
        order_doc.order_document_csv(db, prop),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="order-{prop.code}.csv"'
        }
    )


def _snapshot(
    db: Session,
    prop: Property,
    snapshot_id: int
) -> OrderRecordSnapshot:
    snap = db.get(OrderRecordSnapshot, snapshot_id)

    if snap is None or snap.property_id != prop.id:
        raise HTTPException(
            404,
            "No such saved copy for this property"
        )

    return snap


@router.get(
    "/properties/{property_id}/order-record/snapshots",
    response_model=list[OrderSnapshotOut],
    dependencies=[Depends(staff)],
    summary="Dated copies of the order record, newest first"
)
def snapshots(
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db)
):
    return order_doc.snapshots(db, prop)


@router.post(
    "/properties/{property_id}/order-record/snapshots",
    response_model=OrderSnapshotOut,
    status_code=201,
    summary="Save a copy of the order record now"
)
def save_snapshot(
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db),
    user: User = Depends(staff)
):
    snap = order_doc.snapshot(
        db,
        prop,
        "manual",
        actor=user.name,
        force=True
    )
    db.commit()
    return snap


@router.get(
    "/properties/{property_id}/order-record/snapshots/{snapshot_id}",
    response_model=OrderSnapshotDetailOut,
    dependencies=[Depends(staff)],
    summary="One saved copy, with the full record as it was"
)
def snapshot_detail(
    snapshot_id: int,
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db)
):
    return _snapshot(db, prop, snapshot_id)


@router.get(
    "/properties/{property_id}/order-record/snapshots/{snapshot_id}/csv",
    dependencies=[Depends(staff)],
    summary="One saved copy as a spreadsheet (CSV)"
)
def snapshot_csv(
    snapshot_id: int,
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db)
):
    snap = _snapshot(db, prop, snapshot_id)

    return Response(
        order_doc.snapshot_csv(prop, snap),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition":
                f'attachment; filename="{prop.code}-order-record-{snap.created_at:%Y-%m-%d}.csv"'
        }
    )


@router.get(
    "/properties/{property_id}/carts",
    dependencies=[Depends(staff)],
    summary="Items to buy grouped by store, with product links"
)
def carts(
    prop: Property = Depends(get_property),
    db: Session = Depends(get_db)
):
    return order_doc.carts(db, prop)


# ------------------------------------------------------------------
# Catalog attachment extraction
# ------------------------------------------------------------------

@router.post(
    "/catalog/extract",
    dependencies=[Depends(staff)],
    summary="Upload a catalog attachment and extract product details for review"
)
async def extract_catalog_attachment(
    file: UploadFile,
    db: Session = Depends(get_db)
):
    """
    Extract product information from an uploaded supplier document.

    Supported formats:
    CSV, XLSX, DOCX, PDF, JPG, JPEG and PNG.

    Extracted products are checked against the existing catalog.
    This endpoint does NOT save extracted products automatically.
    """

    filename = file.filename or "attachment"

    try:
        data = await file.read(MAX_ATTACHMENT_BYTES + 1)

        if not data:
            raise HTTPException(
                400,
                "The uploaded attachment is empty."
            )

        if len(data) > MAX_ATTACHMENT_BYTES:
            raise HTTPException(
                413,
                "Attachment is too large. Maximum allowed size is 15 MB."
            )

        products = catalog_extract.extract_products(
            filename=filename,
            data=data,
            content_type=file.content_type or "application/octet-stream",
            db=db
        )

        return {
            "success": True,
            "filename": filename,
            "total_products": len(products),
            "products": products,
            "message": (
                "Products extracted successfully. "
                "Review the extracted details and duplicate matches "
                "before adding products to the catalog."
            )
        }

    except HTTPException:
        raise

    except ValueError as exc:
        raise HTTPException(
            400,
            str(exc)
        ) from exc

    except RuntimeError as exc:
        raise HTTPException(
            503,
            str(exc)
        ) from exc

    except Exception as exc:
        raise HTTPException(
            500,
            "Catalog attachment extraction failed. "
            "Please check the file and AI provider configuration."
        ) from exc

    finally:
        await file.close()


# ------------------------------------------------------------------
# Existing CSV catalog import
# ------------------------------------------------------------------

@router.post(
    "/catalog/import",
    dependencies=[Depends(staff)],
    summary="Load the master supply list from a CSV"
)
async def import_catalog(
    file: UploadFile,
    replace: bool = False,
    db: Session = Depends(get_db)
):
    try:
        text = (await file.read()).decode("utf-8-sig")

    except UnicodeDecodeError as exc:
        raise HTTPException(
            400,
            "Save the sheet as CSV (UTF-8) and upload it again"
        ) from exc

    finally:
        await file.close()

    return order_doc.import_catalog(
        db,
        text,
        replace
    )
