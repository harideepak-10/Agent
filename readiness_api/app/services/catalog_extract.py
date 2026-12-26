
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
You extract product rows from supplier documents for a property-readiness catalog.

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
- Extract only products explicitly present in the document.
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
        "Extract all visible product rows from this image. "
        "Read tables, quantities and prices carefully. "
        "Do not guess unreadable values."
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
        "including tables, multiple columns, checkboxes and small print. "
        "Extract every actual product row. Preserve product name/specifications, "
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
