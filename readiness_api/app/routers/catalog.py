
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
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
MAX_BATCH_SIZE = 50 * 1024 * 1024
MAX_ATTACHMENT_COUNT = 10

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
    summary="Upload one or more supplier documents and extract catalog items",
)
async def extract_catalog_attachment(
    files: list[UploadFile] = File(default=[]),
    file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
):
    # `file` remains accepted for compatibility with older clients.
    uploads = list(files or [])
    if file is not None:
        uploads.append(file)
    if not uploads:
        raise HTTPException(400, "Choose at least one attachment.")
    if len(uploads) > MAX_ATTACHMENT_COUNT:
        raise HTTPException(400, f"Upload no more than {MAX_ATTACHMENT_COUNT} files at once.")

    total_bytes = 0
    attachment_keys: list[str] = []
    extracted: list[dict] = []
    filenames: list[str] = []
    try:
        for uploaded in uploads:
            filename = uploaded.filename or "attachment"
            extension = _attachment_extension(filename)
            if extension not in ALLOWED_EXTENSIONS:
                raise HTTPException(400, f"Unsupported format for {filename}. Upload PDF, XLSX, CSV, DOCX, JPG or PNG.")
            data = await uploaded.read(MAX_ATTACHMENT_SIZE + 1)
            if not data:
                raise HTTPException(400, f"{filename} is empty.")
            if len(data) > MAX_ATTACHMENT_SIZE:
                raise HTTPException(413, f"{filename} exceeds the 15 MB per-file limit.")
            total_bytes += len(data)
            if total_bytes > MAX_BATCH_SIZE:
                raise HTTPException(413, "Combined upload size cannot exceed 50 MB.")

            attachment_key = f"catalog-attachments/{uuid.uuid4().hex}"
            db.add(StoredFile(
                key=attachment_key,
                content_type=uploaded.content_type or "application/octet-stream",
                size=len(data),
                data=data,
            ))
            db.commit()
            attachment_keys.append(attachment_key)
            filenames.append(filename)

            try:
                rows = extract_products(
                    filename=filename,
                    data=data,
                    content_type=uploaded.content_type or "application/octet-stream",
                    db=None,
                )
            except ValueError as exc:
                raise HTTPException(422, f"{filename}: {exc}") from exc
            except RuntimeError as exc:
                raise HTTPException(503, str(exc)) from exc
            except Exception as exc:
                raise HTTPException(422, f"Could not extract {filename}: {exc}") from exc
            for row in rows:
                row["source_filename"] = filename
                extracted.append(row)

        # Run duplicate detection once over the combined batch so repeated
        # products across separate files are caught as well.
        from ..services.catalog_extract import detect_duplicates, merge_duplicate_products
        # Compare rows from every uploaded document together. The AI only
        # groups duplicate row indexes; source values are merged deterministically.
        merged_products = merge_duplicate_products(extracted)
        products = detect_duplicates(merged_products, db)
        return {
            "message": "Attachments processed successfully.",
            "attachment_keys": attachment_keys,
            "attachment_key": attachment_keys[0],
            "filenames": filenames,
            "filename": filenames[0] if len(filenames) == 1 else f"{len(filenames)} files",
            "attachment_urls": [f"/media/{key}" for key in attachment_keys],
            "total_products": len(products),
            "total_files": len(filenames),
            "products": products,
        }
    finally:
        for uploaded in uploads:
            await uploaded.close()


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
    attachment_keys = body.get("attachment_keys")
    if attachment_keys is None:
        legacy_key = body.get("attachment_key")
        attachment_keys = [legacy_key] if isinstance(legacy_key, str) else []
    if not isinstance(attachment_keys, list) or not attachment_keys or len(attachment_keys) > MAX_ATTACHMENT_COUNT:
        raise HTTPException(400, "One or more attachment keys are required.")
    if any(not isinstance(key, str) or not key.startswith("catalog-attachments/") for key in attachment_keys):
        raise HTTPException(400, "Invalid attachment key.")
    if any(not db.get(StoredFile, key) for key in attachment_keys):
        raise HTTPException(404, "One or more original attachments were not found.")
    products = body.get("products")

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

            if price < 0:
                skipped.append({
                    "row": index,
                    "name": name,
                    "reason": "Price cannot be negative",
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

            # A repeated row in the same upload must never create or update
            # the same catalog record a second time.
            if product.get("duplicate_status") == "duplicate_in_upload":
                skipped.append({
                    "row": index,
                    "name": name,
                    "reason": "Repeated product in this upload; handled by its first occurrence.",
                })
                continue

            # Recheck matches at confirmation time. The catalog may have
            # changed since extraction, so never trust the preview alone.
            existing = None
            matched = product.get("matched_catalog_item") or {}
            matched_id = matched.get("id") if isinstance(matched, dict) else None
            if matched_id:
                existing = db.get(CatalogItem, matched_id)
                if existing is not None and not existing.active:
                    existing = None

            if not existing and sku:
                existing = db.scalar(
                    select(CatalogItem).where(
                        CatalogItem.active.is_(True),
                        CatalogItem.store_sku == sku,
                    ).limit(1)
                )

            if not existing:
                normalized = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
                for candidate in db.scalars(
                    select(CatalogItem).where(CatalogItem.active.is_(True))
                ).all():
                    candidate_names = (candidate.name, candidate.search_name)
                    if any(
                        re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip() == normalized
                        for value in candidate_names
                    ):
                        existing = candidate
                        break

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

            if existing is not None:
                # Existing products are updated in place. Keep their stable
                # catalog key and only replace fields present in the upload.
                if product.get("category"):
                    existing.category = str(product["category"])[:64]
                if product.get("unit"):
                    existing.unit = str(product["unit"])[:20]
                if quantity > 0:
                    existing.qty = quantity
                if price > 0:
                    existing.unit_price_estimate = price
                if sku:
                    existing.store_sku = sku
                if search_name:
                    existing.search_name = search_name[:200]
                if product.get("store"):
                    existing.store = str(product["store"])[:60]
                if product.get("product_url"):
                    existing.product_url = str(product["product_url"])[:1000]
                if description:
                    existing.description = description
                db.flush()
                saved.append({
                    "id": existing.id,
                    "name": existing.name,
                    "key": existing.key,
                    "action": "updated",
                })
                continue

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
                "action": "created",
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
        "created_count": sum(1 for row in saved if row.get("action") == "created"),
        "updated_count": sum(1 for row in saved if row.get("action") == "updated"),
        "skipped_count": len(skipped),
        "saved": saved,
        "skipped": skipped,
    }
