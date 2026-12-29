
"""Extract structured product information from catalog attachments."""
from __future__ import annotations

import base64
import csv
import difflib
import io
import math
import re
import json
from typing import Any

from sqlalchemy.orm import Session

from ..config import settings
from ..llm import get_llm, _parse_json
from ..models import CatalogItem


MAX_TEXT_CHARS = 80_000
MAX_PRODUCTS = 500

SUPPORTED_EXTENSIONS = {
    "csv", "xlsx", "docx", "pdf", "jpg", "jpeg", "png"
}

SYSTEM = """
You extract catalog supply items from property setup documents, supplier lists,
room-by-room checklists, tables, spreadsheets, and scanned PDFs.

A document may be a checklist rather than a price list. Treat each physical
supply/item listed under a room or area as a catalog product, even when no
price or quantity is shown. Use the room/area as category. Examples include
body wash, shampoo, towels, kitchen utensils, kettle, toaster, bedding,
garbage bags, broom, mop, dust pan, vacuum, and air freshener.

Do NOT extract cleaning instructions or service tasks as products. Ignore
phrases such as "surface dust", "wipe/clean", "organise", "check and wipe",
"make the bed", "vacuum and mop" when they describe an action rather than an
item. Extract the actual physical items named in those instructions only.

Return ONLY valid JSON in this structure:
{
  "products": [
    {
      "name": "Product name",
      "description": null,
      "category": null,
      "brand": null,
      "model": null,
      "sku": null,
      "quantity": null,
      "unit": null,
      "unit_price": null,
      "currency": null,
      "store": null,
      "product_url": null,
      "confidence": 0.0,
      "notes": null
    }
  ]
}

Rules:
- Extract every physical supply/product explicitly listed in the document,
  including items in checklist-style layouts and table cells.
- Use the nearest room/area heading as category when available.
- A list item with no quantity has quantity null; the application will use a
  default catalog quantity of 1 for review.
- Never invent missing product details.
- Use null when information is unavailable.
- Extract unit price, not line total.
- Ignore tax, subtotal, shipping and payment rows.
- Preserve original product names and specifications.
- Confidence must be between 0 and 1.
- Do not create products from headings or summary rows.
"""


def _extension(filename: str) -> str:
    return filename.lower().rsplit(".", 1)[-1] if "." in filename else ""


def _string(value: Any, limit: int = 2000) -> str | None:
    if value is None:
        return None

    value = str(value).strip()
    return value[:limit] or None


def _number(value: Any) -> float | None:
    """Convert a value into a finite, non-negative number."""
    if value is None or value == "":
        return None

    try:
        if isinstance(value, str):
            value = value.strip().replace(",", "")

        number = float(value)

        if not math.isfinite(number) or number < 0:
            return None

        return number

    except (TypeError, ValueError, OverflowError):
        return None


def _confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.5

    if not math.isfinite(confidence):
        return 0.5

    return max(0.0, min(confidence, 1.0))


def _clean_rows(rows: Any) -> list[dict]:
    if not isinstance(rows, list):
        raise ValueError(
            "AI extraction did not return a valid products list."
        )

    products = []

    for row in rows[:MAX_PRODUCTS]:
        if not isinstance(row, dict):
            continue

        name = _string(row.get("name"), 200)

        if not name:
            continue

        currency = _string(row.get("currency"), 3)

        products.append({
            "name": name,
            "description": _string(row.get("description"), 4000),
            "category": _string(row.get("category"), 64) or "General",
            "brand": _string(row.get("brand"), 200),
            "model": _string(row.get("model"), 200),
            "sku": _string(row.get("sku"), 100),
            "quantity": _number(row.get("quantity")),
            "unit": _string(row.get("unit"), 20) or "pcs",
            "unit_price": _number(row.get("unit_price")),
            "currency": currency.upper() if currency else None,
            "store": _string(row.get("store"), 60),
            "product_url": _string(row.get("product_url"), 1000),
            "confidence": _confidence(row.get("confidence", 0.5)),
            "notes": _string(row.get("notes"), 1000),
        })

    return products


def _read_text(filename: str, data: bytes) -> str:
    ext = _extension(filename)

    if ext == "csv":
        decoded = data.decode("utf-8-sig", errors="replace")
        rows = csv.reader(io.StringIO(decoded))

        return "\n".join(
            " | ".join(cell.strip() for cell in row)
            for row in rows
        )

    if ext == "xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(
            io.BytesIO(data),
            read_only=True,
            data_only=True,
        )

        try:
            lines = []

            for sheet in workbook.worksheets:
                lines.append(f"Sheet: {sheet.title}")

                for row in sheet.iter_rows(values_only=True):
                    values = [
                        str(value).strip()
                        for value in row
                        if value is not None and str(value).strip()
                    ]

                    if values:
                        lines.append(" | ".join(values))

            return "\n".join(lines)

        finally:
            workbook.close()

    if ext == "docx":
        from docx import Document

        document = Document(io.BytesIO(data))

        lines = [
            paragraph.text
            for paragraph in document.paragraphs
            if paragraph.text.strip()
        ]

        for table in document.tables:
            for row in table.rows:
                lines.append(
                    " | ".join(cell.text.strip() for cell in row.cells)
                )

        return "\n".join(lines)

    if ext == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))

        return "\n".join(
            page.extract_text() or ""
            for page in reader.pages
        )

    return ""


def _extract_image(filename: str, data: bytes, llm) -> dict:
    if not getattr(llm, "supports_images", False):
        raise ValueError(
            "Image extraction requires the Anthropic AI provider. "
            "Change LLM_PROVIDER to anthropic and configure its API key."
        )

    ext = _extension(filename)

    media_type = (
        "image/png" if ext == "png"
        else "image/jpeg"
    )

    prompt = (
        "Extract all visible physical supply/product items from this image, "
        "including room-wise checklists, tables, and multi-column layouts. "
        "Use room headings as categories. Ignore cleaning instructions and "
        "actions; extract the physical supplies named in them. Read quantities "
        "and prices carefully. Do not guess unreadable values."
    )
    images = [(media_type, data, "Uploaded catalog attachment:")]
    try:
        return llm.complete_json(SYSTEM, prompt, images=images)
    except (ValueError, json.JSONDecodeError):
        return llm.complete_json(
            SYSTEM + "\nOutput must be syntactically valid JSON. Escape all quotes inside strings and do not truncate the products array.",
            prompt + "\nRetry the extraction. Return one complete JSON object only.",
            images=images,
        )


def _complete_json_with_retry(llm, prompt: str) -> dict:
    """Run one bounded extraction request and retry malformed JSON once."""
    try:
        return llm.complete_json(SYSTEM, prompt)
    except (ValueError, json.JSONDecodeError):
        return llm.complete_json(
            SYSTEM + "\nReturn strictly valid, complete JSON only. Do not use markdown.",
            prompt + "\nRetry this section. Return one complete JSON object with a products array. Do not omit rows.",
        )


def _pdf_page_texts(data: bytes) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "").strip() for page in reader.pages]


def _extract_scanned_pdf_page(data: bytes, page_index: int, llm) -> dict:
    """Render one PDF page and use vision/OCR, keeping each request bounded."""
    if not getattr(llm, "supports_images", False):
        raise ValueError(
            f"PDF page {page_index + 1} has no usable text layer. "
            "Image-based PDF reading requires the Anthropic vision model and a valid API key."
        )

    try:
        import fitz  # PyMuPDF: renders vector/scanned PDF pages for vision OCR.
    except ImportError as exc:
        raise ValueError(
            "PDF image reading dependency is missing. Install the project requirements, including PyMuPDF."
        ) from exc

    document = fitz.open(stream=data, filetype="pdf")
    try:
        page = document.load_page(page_index)
        # 2x scale keeps small table text legible without sending a huge image.
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        image_bytes = pixmap.tobytes("png")
    finally:
        document.close()

    prompt = (
        f"This is PDF page {page_index + 1}. Visually inspect the entire page, "
        "including tables, multiple columns, checklist rows, checkboxes and small print. "
        "Extract every physical supply/product item, even if no price is shown. "
        "Use room/area headings as categories. Ignore cleaning actions/instructions. "
        "Preserve product name/specifications, "
        "brand/model/SKU, quantity, unit, unit price, currency and supplier. "
        "Ignore headings, subtotals, tax, shipping and totals. Do not guess unreadable values."
    )
    return llm.complete_json(
        SYSTEM + "\nUse visual OCR. Return every visible product row in valid JSON.",
        prompt,
        images=[("image/png", image_bytes, f"Rendered PDF page {page_index + 1}")],
    )


def _extract_pdf(llm, data: bytes) -> dict:
    """Extract PDF pages in small independent batches and merge their products."""
    page_texts = _pdf_page_texts(data)
    if not page_texts:
        raise ValueError("The PDF contains no pages.")

    extracted: list[dict] = []
    text_pages: list[tuple[int, str]] = []
    for index, page_text in enumerate(page_texts):
        # Some supplier PDFs contain a broken/partial text layer over a scanned
        # page. A few extracted characters are not enough to trust the page.
        usable_text = len(re.sub(r"\s+", "", page_text)) >= 35
        if usable_text:
            text_pages.append((index, page_text))
        else:
            # Flush readable pages before processing a scanned page so page order is retained.
            if text_pages:
                extracted.extend(_extract_pdf_text_pages(llm, text_pages))
                text_pages = []
            page_result = _extract_scanned_pdf_page(data, index, llm)
            extracted.extend(_clean_rows(page_result.get("products")))

    if text_pages:
        extracted.extend(_extract_pdf_text_pages(llm, text_pages))

    return {"products": extracted[:MAX_PRODUCTS]}


def _extract_pdf_text_pages(llm, pages: list[tuple[int, str]]) -> list[dict]:
    """Keep prompts bounded; process no more than two pages / 18k chars per call."""
    batches: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    current_chars = 0
    for page in pages:
        page_size = len(page[1])
        if current and (len(current) >= 2 or current_chars + page_size > 18_000):
            batches.append(current)
            current, current_chars = [], 0
        # Split unusually long single pages to avoid sending a huge prompt.
        if page_size > 18_000:
            if current:
                batches.append(current)
                current, current_chars = [], 0
            text = page[1]
            for offset in range(0, len(text), 16_000):
                batches.append([(page[0], text[offset:offset + 16_000])])
            continue
        current.append(page)
        current_chars += page_size
    if current:
        batches.append(current)

    products: list[dict] = []
    for batch in batches:
        content = "\n\n".join(
            f"--- PDF page {index + 1} ---\n{text}" for index, text in batch
        )
        prompt = (
            "Extract products only from the following PDF page section. "
            "This is one part of a larger document. Do not infer missing details "
            "from other pages. Preserve product names, quantities, units, brands, "
            "supplier/store and unit prices. Ignore totals and summary rows.\n\n"
            + content
        )
        result = _complete_json_with_retry(llm, prompt)
        products.extend(_clean_rows(result.get("products")))
        if len(products) >= MAX_PRODUCTS:
            break
    return products[:MAX_PRODUCTS]


def _extract_scanned_pdf(data: bytes) -> dict:
    if (
        settings.llm_provider.lower() != "anthropic"
        or not settings.anthropic_api_key
    ):
        raise ValueError(
            "This PDF appears to contain scanned pages without readable "
            "text. Scanned PDF extraction requires Anthropic. "
            "Configure LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY."
        )

    import anthropic

    client = anthropic.Anthropic(
        api_key=settings.anthropic_api_key
    )

    document_content = [
        {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(data).decode("utf-8"),
            },
        },
        {
            "type": "text",
            "text": (
                "Extract all product line items from this PDF. "
                "Include scanned pages where readable. "
                "Do not invent missing details. Return one complete JSON object."
            ),
        },
    ]
    response = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=8192,
        system=SYSTEM + "\nRespond with valid JSON only.",
        messages=[
            {"role": "user", "content": document_content}
        ],
    )

    response_text = "".join(
        block.text
        for block in response.content
        if getattr(block, "type", "") == "text"
    )

    if getattr(response, "stop_reason", None) == "max_tokens":
        raise ValueError("The scanned PDF contains too much information for one extraction. Split it into smaller PDF files and retry.")
    try:
        return _parse_json(response_text)
    except (ValueError, json.JSONDecodeError):
        retry = client.messages.create(
            model=settings.anthropic_model,
            max_tokens=8192,
            system=SYSTEM + "\nReturn strictly valid, complete JSON only. Escape quotes inside strings.",
            messages=[
                {"role": "user", "content": document_content},
                {"role": "assistant", "content": response_text},
                {"role": "user", "content": "Retry. Return a complete valid JSON object with the products array. Do not add markdown or prose."},
            ],
        )
        retry_text = "".join(block.text for block in retry.content if getattr(block, "type", "") == "text")
        if getattr(retry, "stop_reason", None) == "max_tokens":
            raise ValueError("The scanned PDF extraction was truncated. Split it into smaller PDF files and retry.")
        return _parse_json(retry_text)


def _merge_product_group(rows: list[dict]) -> dict:
    """Merge duplicate source rows without adding duplicate quantities."""
    if len(rows) == 1:
        return dict(rows[0])

    def completeness(row: dict) -> tuple[int, float, int]:
        fields = ("description", "quantity", "unit", "unit_price", "store", "sku", "brand", "model")
        return (
            sum(bool(row.get(field) not in (None, "")) for field in fields),
            _confidence(row.get("confidence")),
            len(str(row.get("name") or "")),
        )

    ordered = sorted(rows, key=completeness, reverse=True)
    merged = dict(ordered[0])

    # These checklist documents often repeat the same row on multiple pages
    # or in a second source file. Do not add quantities together: repeated
    # entries are evidence of the same requirement, not separate purchases.
    quantities = [_number(row.get("quantity")) for row in rows]
    quantities = [value for value in quantities if value is not None]
    if quantities:
        merged["quantity"] = max(quantities)

    for field in ("unit", "category", "brand", "model", "sku", "unit_price", "currency", "product_url"):
        if merged.get(field) in (None, "", "pcs"):
            for row in ordered:
                value = row.get(field)
                if value not in (None, "", "pcs"):
                    merged[field] = value
                    break

    stores = []
    for row in rows:
        value = str(row.get("store") or "").strip()
        if value and value.casefold() not in {item.casefold() for item in stores}:
            stores.append(value)
    if stores:
        merged["store"] = " / ".join(stores)[:60]

    descriptions = []
    for row in ordered:
        value = str(row.get("description") or "").strip()
        if value and value.casefold() not in {item.casefold() for item in descriptions}:
            descriptions.append(value)
    if descriptions:
        merged["description"] = "\n".join(descriptions)[:4000]

    notes = []
    for row in rows:
        value = str(row.get("notes") or "").strip()
        if value and value.casefold() not in {item.casefold() for item in notes}:
            notes.append(value)
    if notes:
        merged["notes"] = "\n".join(notes)[:1000]

    source_files = []
    for row in rows:
        candidates = row.get("source_filenames") or [row.get("source_filename")]
        if isinstance(candidates, str):
            candidates = [candidates]
        for candidate in candidates:
            value = str(candidate or "").strip()
            if value and value.casefold() not in {item.casefold() for item in source_files}:
                source_files.append(value)
    if source_files:
        merged["source_filenames"] = source_files
        merged["source_filename"] = ", ".join(source_files)

    merged["confidence"] = max(_confidence(row.get("confidence")) for row in rows)
    merged["merged_count"] = sum(int(row.get("merged_count") or 1) for row in rows)
    return merged


def merge_duplicate_products(products: list[dict], llm=None) -> list[dict]:
    """Collapse exact and AI-identified semantic duplicates across all uploads.

    The model only identifies duplicate row indexes. All merged field values
    are selected deterministically from the original extracted rows, so it
    cannot invent or rewrite product information.
    """
    if len(products) < 2:
        return [dict(row) for row in products]

    exact_groups: dict[tuple[str, str], list[dict]] = {}
    for row in products:
        key = (
            normalized_name(str(row.get("category") or "general")),
            normalized_name(str(row.get("name") or "")),
        )
        exact_groups.setdefault(key, []).append(dict(row))
    exact_merged = [_merge_product_group(group) for group in exact_groups.values()]
    if len(exact_merged) < 2:
        return exact_merged

    if llm is None:
        try:
            llm = get_llm()
        except Exception:
            llm = None
    if llm is None or len(exact_merged) > 250:
        return exact_merged

    compact_rows = []
    for index, row in enumerate(exact_merged):
        compact_rows.append({
            "index": index,
            "source": row.get("source_filename"),
            "area": row.get("category"),
            "name": row.get("name"),
            "description": row.get("description"),
            "quantity": row.get("quantity"),
            "unit": row.get("unit"),
            "store": row.get("store"),
        })

    system = (
        "You identify duplicate physical supply items in property setup documents. "
        "Return JSON only: {\"duplicate_groups\":[[0,2],[4,5]]}. "
        "Only group rows that refer to the same physical product in the same room/area. "
        "Examples: 'Hair dryer' and 'Hairdryer' are duplicates; 'bath towel' and "
        "'hand towel' are different; a kitchen garbage bin and washroom garbage bin "
        "are different; kettle and toaster are different. Similar category words do "
        "not make different products duplicates. Include only groups with 2 or more "
        "indexes. Do not return singleton groups or product details."
    )
    prompt = "Compare these extracted rows from all uploaded documents and return duplicate index groups only:\n" + json.dumps(compact_rows, ensure_ascii=False)

    try:
        response = llm.complete_json(system, prompt)
        raw_groups = response.get("duplicate_groups", []) if isinstance(response, dict) else []
    except Exception:
        raw_groups = []

    used: set[int] = set()
    groups: list[list[int]] = []
    for raw_group in raw_groups if isinstance(raw_groups, list) else []:
        if not isinstance(raw_group, list):
            continue
        indexes = []
        for value in raw_group:
            if isinstance(value, int) and 0 <= value < len(exact_merged) and value not in used:
                indexes.append(value)
        if len(indexes) < 2:
            continue
        indexes.sort()
        # Enforce same room/area even if the model proposes an unsafe grouping.
        areas = {normalized_name(str(exact_merged[index].get("category") or "general")) for index in indexes}
        if len(areas) != 1:
            continue
        used.update(indexes)
        groups.append(indexes)

    output = []
    grouped_at = {indexes[0]: indexes for indexes in groups}
    for index, row in enumerate(exact_merged):
        if index in used and index not in grouped_at:
            continue
        indexes = grouped_at.get(index)
        if indexes:
            output.append(_merge_product_group([exact_merged[item] for item in indexes]))
        else:
            output.append(row)
    return output


def normalized_name(value: str) -> str:
    """Normalize product names for duplicate detection."""
    return re.sub(
        r"[^a-z0-9]+",
        " ",
        value.lower(),
    ).strip()


def detect_duplicates(
    products: list[dict],
    db: Session,
) -> list[dict]:
    """
    Compare extracted products against the active catalog and
    against other products in the same attachment.

    This function only checks for matches. It never inserts or
    updates catalog records.
    """
    catalog_items = (
        db.query(CatalogItem)
        .filter(CatalogItem.active.is_(True))
        .all()
    )

    catalog_by_name = {}
    catalog_by_sku = {}

    for item in catalog_items:
        # Index both catalog name and search name.
        for candidate in (item.name, item.search_name):
            normalized = normalized_name(candidate or "")

            if normalized:
                catalog_by_name.setdefault(normalized, item)

        if item.store_sku:
            sku = item.store_sku.strip().casefold()

            if sku:
                catalog_by_sku.setdefault(sku, item)

    results = []

    # Track earlier rows from this same attachment.
    uploaded_by_name = {}
    uploaded_by_sku = {}

    for index, product in enumerate(products, start=1):
        result = dict(product)

        extracted_name = normalized_name(product["name"])
        extracted_sku = (
            product.get("sku") or ""
        ).strip().casefold()

        matched_item = None
        duplicate_status = "new"
        similarity = 0.0
        matched_uploaded_product = None

        # First check existing catalog SKU.
        if extracted_sku:
            matched_item = catalog_by_sku.get(extracted_sku)

        # Then check existing catalog name/search name.
        if matched_item is None and extracted_name:
            matched_item = catalog_by_name.get(extracted_name)

        if matched_item is not None:
            duplicate_status = "already_exists"
            similarity = 1.0

        else:
            # Fuzzy comparison against existing catalog names and search names.
            best_score = 0.0
            best_match = None

            for item in catalog_items:
                for candidate in (item.name, item.search_name):
                    if not candidate:
                        continue

                    candidate_name = normalized_name(candidate)
                    if not candidate_name:
                        continue

                    score = difflib.SequenceMatcher(
                        None,
                        extracted_name,
                        candidate_name,
                    ).ratio()

                    if score > best_score:
                        best_score = score
                        best_match = item

            if best_score >= 0.82 and best_match is not None:
                duplicate_status = "possible_duplicate"
                matched_item = best_match
                similarity = round(best_score, 3)

            # Check whether this product appeared earlier
            # in the same uploaded attachment.
            uploaded_match = None

            if extracted_sku:
                uploaded_match = uploaded_by_sku.get(extracted_sku)

            if uploaded_match is None and extracted_name:
                uploaded_match = uploaded_by_name.get(extracted_name)

            if uploaded_match is not None:
                duplicate_status = "duplicate_in_upload"
                similarity = 1.0
                matched_uploaded_product = uploaded_match

            else:
                # Fuzzy comparison against existing catalog items.
                best_score = 0.0
                best_match = None

                for item in catalog_items:
                    candidates = [
                        item.name,
                        item.search_name,
                    ]

                    for candidate in candidates:
                        if not candidate:
                            continue

                        candidate_name = normalized_name(candidate)

                        if not candidate_name:
                            continue

                        score = difflib.SequenceMatcher(
                            None,
                            extracted_name,
                            candidate_name,
                        ).ratio()

                        if score > best_score:
                            best_score = score
                            best_match = item

                if best_score >= 0.82 and best_match is not None:
                    duplicate_status = "possible_duplicate"
                    matched_item = best_match
                    similarity = round(best_score, 3)

            # Upload-level duplicates take precedence even when both rows
            # independently match the same existing catalog item.
            uploaded_match = None
            if extracted_sku:
                uploaded_match = uploaded_by_sku.get(extracted_sku)
            if uploaded_match is None and extracted_name:
                uploaded_match = uploaded_by_name.get(extracted_name)
            if uploaded_match is not None:
                duplicate_status = "duplicate_in_upload"
                matched_uploaded_product = uploaded_match
                similarity = 1.0

            # Remember this row for subsequent rows in the upload.
            # First occurrence remains the reference row.
            if extracted_name:
                uploaded_by_name.setdefault(
                    extracted_name,
                    {
                        "index": index,
                        "name": product["name"],
                    },
                )

            if extracted_sku:
                uploaded_by_sku.setdefault(
                    extracted_sku,
                    {
                        "index": index,
                        "name": product["name"],
                    },
                )

        # Carry forward catalog values when the source document omits them,
        # so confirming an update does not fail validation or erase known data.
        if matched_item is not None:
            if result.get("quantity") is None:
                result["quantity"] = matched_item.qty
            if result.get("unit_price") is None:
                result["unit_price"] = matched_item.unit_price_estimate
            if not result.get("unit") or result.get("unit") == "pcs":
                result["unit"] = matched_item.unit or "pcs"
            if not result.get("category") or result.get("category") == "General":
                result["category"] = matched_item.category or "General"

        result["duplicate_status"] = duplicate_status

        result["matched_catalog_item"] = (
            {
                "id": matched_item.id,
                "name": matched_item.name,
            }
            if matched_item is not None
            else None
        )

        result["matched_uploaded_product"] = matched_uploaded_product
        result["duplicate_similarity"] = similarity

        results.append(result)

        # Also remember catalog-matched products so later identical
        # rows in the same upload can be identified.
        if extracted_name:
            uploaded_by_name.setdefault(
                extracted_name,
                {
                    "index": index,
                    "name": product["name"],
                },
            )

        if extracted_sku:
            uploaded_by_sku.setdefault(
                extracted_sku,
                {
                    "index": index,
                    "name": product["name"],
                },
            )

    return results


def extract_products(
    filename: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    db: Session | None = None,
) -> list[dict]:
    """
    Extract product information without saving anything to the catalog.

    If a database session is supplied, extracted products are also
    checked against active catalog items and against other rows in
    the same attachment.

    Supported formats:
    CSV, XLSX, DOCX, PDF, JPG, JPEG and PNG.
    """
    if not data:
        raise ValueError("The uploaded attachment is empty.")

    ext = _extension(filename)

    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            "Unsupported attachment format. "
            "Upload CSV, XLSX, DOCX, PDF, JPG or PNG."
        )

    llm = get_llm()

    if llm is None:
        raise RuntimeError(
            "Catalog extraction requires a configured AI provider. "
            "Configure LLM_PROVIDER and its API key."
        )

    if ext in {"jpg", "jpeg", "png"}:
        result = _extract_image(filename, data, llm)

    elif ext == "pdf":
        result = _extract_pdf(llm, data)

    else:
        text = _read_text(filename, data)
        if not text.strip():
            raise ValueError(
                "No readable text was found in this attachment. "
                "Check the file and try again."
            )
        prompt = (
            "Extract product rows from the following attachment content. "
            "Preserve product specifications, quantities and unit prices. "
            "Do not invent missing information.\n\n"
            + text[:MAX_TEXT_CHARS]
        )
        result = _complete_json_with_retry(llm, prompt)

    rows = result.get("products") if isinstance(result, dict) else None

    products = _clean_rows(rows)

    if not products:
        raise ValueError(
            "No product rows could be extracted. "
            "Check the attachment and try again."
        )

    if db is not None:
        products = detect_duplicates(products, db)

    return products
