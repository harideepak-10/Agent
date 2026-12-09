"""
Inspection analysis: works out what the property needs.

1. Rules: for every catalog item that applies to the property, required qty
   (from beds / guests / bedrooms …) minus usable qty the inspector found
   minus anything already on order = shortfall.
2. Items the inspector added that aren't in the catalog and are damaged / missing.
3. AI (optional): reads the inspector's notes, and looks at the photos (Anthropic), for anything else that needs buying
   or replacing, and writes a short summary.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..catalog import applies_to, required_qty
from ..config import settings
from ..llm import LLMClient
from ..models import (
    CatalogItem, Condition, Finding, FindingReason, FindingStatus, Inspection, PRStatus, PurchaseLine,
    PurchaseRequest,
)

log = logging.getLogger(__name__)

ACTIVE_PR = (PRStatus.pending_approval, PRStatus.approved, PRStatus.sent, PRStatus.quote_review,
             PRStatus.confirmed, PRStatus.dispatched, PRStatus.delivered)

AI_SYSTEM = """You help a short-term-rental company get properties guest-ready.
You get an inspection report and the shortfalls the rules already found.
Find ONLY additional things that must be bought or replaced, based on the inspector's notes
(e.g. "mirror cracked", "curtains torn in bedroom 2", "no dustbin in kitchen").
Do not repeat anything already in the rule findings. Never invent problems the notes don't mention.
Return JSON:
{"summary": "<2-3 sentences for the operations team>",
 "extra_findings": [{"name": "...", "category": "Safety|Access|Linen|Bathroom|Kitchen|Laundry|Bedroom|Furniture|Electrical|Cleaning|General",
                     "qty": <number>, "detail": "<why, quoting the note>", "estimated_unit_price": <number in CAD or 0>}]}"""


AI_PHOTOS = """
You also get the inspector's photos. Look for things that clearly need replacing or buying: stains, tears,
breakage, rust, mould, worn-out linen, missing fittings. Only report what you can actually see; if unsure, leave it
out. For each one, say which photo in "detail" (e.g. "Photo 2: large stain on the sofa cushion").
Mention anything important you saw in the summary."""

PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_PHOTO_BYTES = 4_500_000      # the AI's limit is 5 MB a photo


def _photos(db: Session, inspection: Inspection) -> list[tuple[str, bytes, str]]:
    """Up to AI_PHOTO_LIMIT photos of this inspection, labelled with their caption or item."""
    from .. import media
    names = {it.id: it.name for it in inspection.items}
    out = []
    for ph in sorted(inspection.photos, key=lambda p: p.id)[: max(settings.ai_photo_limit, 0)]:
        got = media.load(db, ph.path)
        if not got or got[0] not in PHOTO_TYPES or len(got[1]) > MAX_PHOTO_BYTES:
            continue
        about = ", ".join(x for x in [names.get(ph.item_id), ph.caption] if x)
        out.append((got[0], got[1], f"Photo {len(out) + 1}" + (f" ({about})" if about else "") + ":"))
    return out


def _on_order_qty(db: Session, property_id: int, catalog_item_id: int) -> float:
    q = (
        select(PurchaseLine.qty, PurchaseLine.available)
        .join(PurchaseRequest, PurchaseLine.request_id == PurchaseRequest.id)
        .join(Finding, PurchaseLine.finding_id == Finding.id)
        .where(PurchaseRequest.property_id == property_id,
               PurchaseRequest.status.in_(ACTIVE_PR),
               Finding.catalog_item_id == catalog_item_id)
    )
    return sum(qty for qty, available in db.execute(q) if available is not False)


def analyse(db: Session, inspection: Inspection, llm: Optional[LLMClient]) -> tuple[list[Finding], Optional[str], bool, Optional[str]]:
    prop = inspection.property

    # A new inspection replaces open findings that haven't been sent for purchase yet.
    for f in db.scalars(select(Finding).where(Finding.property_id == prop.id, Finding.status == FindingStatus.open)):
        f.status = FindingStatus.dismissed
        f.detail = ((f.detail or "") + f" [superseded by inspection #{inspection.id}]").strip()

    reported = {it.catalog_item_id: it for it in inspection.items if it.catalog_item_id}
    excluded = set(prop.excluded_items or [])
    findings: list[Finding] = []

    # 1. catalog rules
    for item in db.scalars(select(CatalogItem).where(CatalogItem.active.is_(True))):
        if not applies_to(item, prop) or item.is_decor:     # decor is picked by hand, never auto-added
            continue
        it = reported.get(item.id)
        if (it and it.not_applicable) or (not it and item.id in excluded):
            continue   # this property doesn't need it
        need = required_qty(item, prop)
        present = it.present_qty if it else 0
        damaged = min(it.damaged_qty, present) if it else 0
        if it and it.condition == Condition.missing:
            present, damaged = 0, 0
        usable = present - damaged
        on_order = _on_order_qty(db, prop.id, item.id)
        shortfall = need - usable - on_order
        if shortfall <= 0:
            continue
        if not it:
            reason, detail = FindingReason.missing, "Not recorded in the inspection."
        elif present == 0:
            reason, detail = FindingReason.missing, it.notes
        elif damaged > 0 and need - present <= 0:
            reason, detail = FindingReason.damaged, it.notes or f"{damaged:g} damaged"
        else:
            reason, detail = FindingReason.insufficient, it.notes or f"{usable:g} usable of {need:g} needed"
        if on_order:
            detail = f"{(detail or '').strip()} {on_order:g} already on order.".strip()
        findings.append(Finding(
            property_id=prop.id, inspection_id=inspection.id, catalog_item_id=item.id, name=item.name,
            category=item.category, required_qty=need, usable_qty=usable, shortfall_qty=shortfall,
            reason=reason, source="rule", detail=detail, unit_price_estimate=item.unit_price_estimate,
        ))

    # 2. inspector-added items outside the catalog
    # remember "not needed here" for future inspections
    prop.excluded_items = sorted(
        {cid for cid, it in reported.items() if it.not_applicable}
        | {cid for cid in excluded if cid not in reported})

    catalog = list(db.scalars(select(CatalogItem).where(CatalogItem.active.is_(True))))
    by_name = {c.name.strip().lower(): c for c in catalog}
    by_type = {c.item_type.strip().lower(): c for c in catalog if c.item_type}      # any "kettle" counts as the kettle
    for it in inspection.items:
        if it.catalog_item_id or it.not_applicable:
            continue
        if it.condition == Condition.missing:
            qty, reason = it.needed_qty or 1, FindingReason.missing
        elif it.condition == Condition.damaged or it.damaged_qty > 0:
            qty, reason = it.needed_qty or max(it.damaged_qty, 1), FindingReason.damaged
        else:
            continue
        typed = (it.name or "").strip().lower()
        match = by_name.get(typed) or by_type.get(typed)         # typed a catalog product: use its price
        findings.append(Finding(
            property_id=prop.id, inspection_id=inspection.id, name=it.name,
            category=(match.category if match and (it.category or "General") == "General" else it.category) or "General",
            catalog_item_id=match.id if match else None,
            required_qty=qty, usable_qty=0, shortfall_qty=qty, reason=reason, source="rule", detail=it.notes,
            unit_price_estimate=match.unit_price_estimate if match else 0,
        ))

    # 3. AI on the inspector's notes (and photos, when the AI can see them)
    summary, ai_used, ai_error = None, False, None
    has_notes = inspection.general_notes or any(it.notes for it in inspection.items)
    images = _photos(db, inspection) if llm is not None and getattr(llm, "supports_images", False) else []
    if llm and (has_notes or images):
        report = {
            "property": {"type": prop.property_type, "bedrooms": prop.bedrooms, "bathrooms": prop.bathrooms,
                         "beds": prop.beds, "max_guests": prop.max_guests},
            "inspector_notes": inspection.general_notes,
            "items": [{"name": it.name, "present": it.present_qty, "damaged": it.damaged_qty,
                       "condition": it.condition.value, "notes": it.notes}
                      for it in inspection.items if not it.not_applicable],
            "not_needed_at_this_property": [it.name for it in inspection.items if it.not_applicable],
            "rule_findings": [{"name": f.name, "qty": f.shortfall_qty, "reason": f.reason.value} for f in findings],
        }
        try:
            if images:
                report["photos"] = f"{len(images)} inspection photo(s) are attached above, each with its label."
                result = llm.complete_json(AI_SYSTEM + AI_PHOTOS, json.dumps(report, ensure_ascii=False), images=images)
            else:
                result = llm.complete_json(AI_SYSTEM, json.dumps(report, ensure_ascii=False))
            summary = (result.get("summary") or "").strip() or None
            known = {f.name.lower() for f in findings}
            for x in (result.get("extra_findings") or [])[:30]:
                name = str(x.get("name") or "").strip()
                if not name or name.lower() in known:
                    continue
                try:
                    qty = float(x.get("qty") or 1)
                    price = float(x.get("estimated_unit_price") or 0)
                except (TypeError, ValueError):
                    qty, price = 1, 0
                qty = min(max(qty, 1), 500)
                findings.append(Finding(
                    property_id=prop.id, inspection_id=inspection.id, name=name[:200],
                    category=str(x.get("category") or "General")[:64], required_qty=qty, usable_qty=0,
                    shortfall_qty=qty, reason=FindingReason.ai_detected, source="ai",
                    detail=str(x.get("detail") or "")[:1000] or None, unit_price_estimate=max(price, 0),
                ))
                known.add(name.lower())
            ai_used = True
        except Exception as exc:   # AI is a bonus; rules still stand
            log.warning("AI analysis failed: %s", exc)
            ai_error = str(exc)[:500]

    if not summary:
        n = len(findings)
        summary = (f"{n} item{'s' if n != 1 else ''} needed before the property is guest-ready."
                   if n else "Nothing missing. The property meets the readiness checklist.")

    for f in findings:
        db.add(f)
    inspection.status = "analyzed"
    inspection.ai_summary = summary
    inspection.analysis_error = ai_error
    db.flush()
    return findings, summary, ai_used, ai_error
