
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import anyone, staff
from ..models import CatalogItem, Finding, InspectionItem, QtyRule, StoredFile
from ..schemas import CatalogItemIn, CatalogItemOut, CatalogItemUpdate
from ..services.catalog_extract import extract_products

router = APIRouter(
    prefix="/catalog",
    tags=["Catalog"],
    dependencies=[Depends(anyone)],
)

MAX_ATTACHMENT_SIZE = 15 * 1024 * 1024

ALLOWED_EXTENSIONS = {
    "pdf", "xlsx", "csv", "docx", "jpg", "jpeg", "png"
}


# ---------------------------------------------------------------------------
# Existing catalog endpoints
# ---------------------------------------------------------------------------

@router.get("", response_model=list[CatalogItemOut])
def list_items(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
):
    stmt = select(CatalogItem).order_by(
        CatalogItem.category,
        CatalogItem.name,
    )

    if not include_inactive:
        stmt = stmt.where(CatalogItem.active.is_(True))

    return db.scalars(stmt).all()


@router.post(
    "",
    response_model=CatalogItemOut,
    status_code=201,
    dependencies=[Depends(staff)],
)
def create_item(
    body: CatalogItemIn,
    db: Session = Depends(get_db),
):
    item = CatalogItem(**body.model_dump())
    db.add(item)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            f"Catalog key {body.key} already exists",
        )

    return item


@router.patch(
    "/{item_id}",
    response_model=CatalogItemOut,
    dependencies=[Depends(staff)],
)
def update_item(
    item_id: int,
    body: CatalogItemUpdate,
    db: Session = Depends(get_db),
):
    item = db.get(CatalogItem, item_id)

    if not item:
        raise HTTPException(404, "Catalog item not found")

    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(item, key, value)

    db.commit()
    return item


@router.delete(
    "/{item_id}",
    status_code=204,
    dependencies=[Depends(staff)],
    summary="Delete an item (kept hidden for history if inspections or orders used it)",
)
def delete_item(
    item_id: int,
    db: Session = Depends(get_db),
):
    item = db.get(CatalogItem, item_id)

    if not item:
        raise HTTPException(404, "Catalog item not found")

    used = (
        db.scalar(
            select(Finding.id)
            .where(Finding.catalog_item_id == item_id)
            .limit(1)
        )
        or db.scalar(
            select(InspectionItem.id)
            .where(InspectionItem.catalog_item_id == item_id)
            .limit(1)
        )
    )

    if used:
        item.active = False
        item.key = f"{item.key}__deleted_{item.id}"
    else:
        db.delete(item)

    db.commit()


# ---------------------------------------------------------------------------
# Attachment helpers
# ---------------------------------------------------------------------------

def _attachment_extension(filename: str) -> str:
    if "." not in filename:
        return ""

    return filename.rsplit(".", 1)[-1].lower()


def _make_catalog_key(name: str, db: Session) -> str:
    key = re.sub(
        r"[^a-z0-9]+",
        "_",
        name.lower(),
    ).strip("_")[:48]

    if not key:
        key = "catalog_item"

    candidate = key
    counter = 2

    while db.scalar(
        select(CatalogItem.id)
        .where(CatalogItem.key == candidate)
        .limit(1)
    ):
        suffix = f"_{counter}"
        candidate = key[:64 - len(suffix)] + suffix
        counter += 1

    return candidate


# ---------------------------------------------------------------------------
# Upload attachment and extract products
# ---------------------------------------------------------------------------

@router.post(
    "/attachments/extract",
    dependencies=[Depends(staff)],
    summary="Upload a product document and extract catalog items for review",
)
async def extract_catalog_attachment(
    file: UploadFile,
    db: Session = Depends(get_db),
):
    filename = file.filename or "attachment"
    extension = _attachment_extension(filename)

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            400,
            "Unsupported file format. Upload PDF, XLSX, CSV, DOCX, JPG or PNG.",
        )

    try:
        data = await file.read(MAX_ATTACHMENT_SIZE + 1)

        if not data:
            raise HTTPException(400, "The uploaded file is empty.")

        if len(data) > MAX_ATTACHMENT_SIZE:
            raise HTTPException(
                413,
                "Attachment is too large. Maximum allowed size is 15 MB.",
            )

        attachment_key = f"catalog-attachments/{uuid.uuid4().hex}"

        stored_file = StoredFile(
            key=attachment_key,
            content_type=file.content_type or "application/octet-stream",
            size=len(data),
            data=data,
        )

        # Preserve the original attachment before extraction.
        db.add(stored_file)
        db.commit()

        try:
            # Pass the database session so the extraction service
            # performs the improved duplicate detection itself.
            products = extract_products(
                filename=filename,
                data=data,
                content_type=file.content_type or "application/octet-stream",
                db=db,
            )

        except ValueError as exc:
            raise HTTPException(422, str(exc))

        except RuntimeError as exc:
            raise HTTPException(503, str(exc))

        except Exception as exc:
            raise HTTPException(
                422,
                f"Could not extract products from this attachment: {str(exc)}",
            )

        return {
            "message": "Attachment processed successfully.",
            "attachment_key": attachment_key,
            "filename": filename,
            "attachment_url": f"/media/{attachment_key}",
            "total_products": len(products),
            "products": products,
        }

    finally:
        await file.close()


# ---------------------------------------------------------------------------
# Confirm extracted products and save to catalog
# ---------------------------------------------------------------------------

@router.post(
    "/attachments/confirm",
    dependencies=[Depends(staff)],
    summary="Save user-confirmed extracted products into the catalog",
)
def confirm_catalog_attachment(
    body: dict = Body(...),
    db: Session = Depends(get_db),
):
    attachment_key = body.get("attachment_key")
    products = body.get("products")

    if not attachment_key or not isinstance(attachment_key, str):
        raise HTTPException(400, "Attachment key is required.")

    if not attachment_key.startswith("catalog-attachments/"):
        raise HTTPException(400, "Invalid attachment key.")

    if not db.get(StoredFile, attachment_key):
        raise HTTPException(404, "Original attachment was not found.")

    if not isinstance(products, list) or not products:
        raise HTTPException(400, "No products were submitted.")

    if len(products) > 500:
        raise HTTPException(400, "Maximum 500 products can be saved at once.")

    saved = []
    skipped = []

    try:
        for index, product in enumerate(products, start=1):
            if not isinstance(product, dict):
                skipped.append({
                    "row": index,
                    "reason": "Invalid product data",
                })
                continue

            if product.get("selected") is False:
                skipped.append({
                    "row": index,
                    "name": product.get("name"),
                    "reason": "Not selected",
                })
                continue

            name = str(product.get("name") or "").strip()

            if not name:
                skipped.append({
                    "row": index,
                    "reason": "Product name is required",
                })
                continue

            try:
                price = float(product.get("unit_price") or 0)
                quantity = float(product.get("quantity") or 1)
            except (TypeError, ValueError, OverflowError):
                skipped.append({
                    "row": index,
                    "name": name,
                    "reason": "Invalid price or quantity",
                })
                continue

            if price <= 0:
                skipped.append({
                    "row": index,
                    "name": name,
                    "reason": "A valid unit price is required",
                })
                continue

            if quantity <= 0:
                skipped.append({
                    "row": index,
                    "name": name,
                    "reason": "Quantity must be greater than zero",
                })
                continue

            sku = str(product.get("sku") or "").strip() or None

            # Recheck duplicates at confirmation time because the
            # catalog may have changed since extraction.
            existing = db.scalar(
                select(CatalogItem).where(
                    CatalogItem.active.is_(True),
                    CatalogItem.name.ilike(name),
                ).limit(1)
            )

            if not existing and sku:
                existing = db.scalar(
                    select(CatalogItem).where(
                        CatalogItem.active.is_(True),
                        CatalogItem.store_sku == sku,
                    ).limit(1)
                )

            if existing:
                skipped.append({
                    "row": index,
                    "name": name,
                    "reason": f"Already exists as {existing.name}",
                    "existing_item_id": existing.id,
                })
                continue

            brand = str(product.get("brand") or "").strip()
            model = str(product.get("model") or "").strip()

            search_name = " ".join(
                part for part in (brand, model) if part
            ) or None

            description = str(
                product.get("description") or ""
            ).strip() or None

            if product.get("notes"):
                extra = str(product["notes"]).strip()
                description = (
                    f"{description}\n{extra}"
                    if description
                    else extra
                )

            item = CatalogItem(
                key=_make_catalog_key(name, db),
                name=name[:200],
                category=str(product.get("category") or "General")[:64],
                unit=str(product.get("unit") or "pcs")[:20],
                qty_rule=QtyRule.fixed,
                qty=quantity,
                unit_price_estimate=price,
                store_sku=sku,
                search_name=search_name[:200] if search_name else None,
                store=(
                    str(product.get("store"))[:60]
                    if product.get("store")
                    else None
                ),
                product_url=(
                    str(product.get("product_url"))[:1000]
                    if product.get("product_url")
                    else None
                ),
                item_type=name.lower()[:80],
                description=description,
                active=True,
            )

            db.add(item)
            db.flush()

            saved.append({
                "id": item.id,
                "name": item.name,
                "key": item.key,
            })

        db.commit()

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "A catalog item already exists. Refresh the catalog and try again.",
        )

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Catalog import completed.",
        "saved_count": len(saved),
        "skipped_count": len(skipped),
        "saved": saved,
        "skipped": skipped,
    }
