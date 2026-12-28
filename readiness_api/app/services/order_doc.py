"""
One linked order document per property, store carts, the by-type cross-check, and master-list import.

- order_document(): every ordered line (item, qty, store, price, product link), what the checklist still
  needs but no order covers (by item type), and the decor the team picks by hand.
- carts(): lines grouped by store with a link per product. Amazon gets a pre-filled cart link (on the Amazon
  site of the property's country) when product links carry an ASIN from that same site; other stores get a
  list to add by hand. Nothing is ever checked out for you.
- check_plan(): the gap check run before approval: checklist items no order covers, items ordered twice or
  beyond what the checklist needs, items that aren't on the checklist, and the price / stock flags.
- import_catalog(): load the master supply sheet (CSV) into the catalog.
- record_event(): called when an order moves on (approved, confirmed, delivered, installed). Saves a dated
  snapshot of the order record and emails it (CSV attached) to ORDER_RECORD_EMAILS. It never raises, so it
  can't break the order that triggered it. snapshots() lists the saved copies.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..catalog import applies_to, required_qty
from ..config import settings
from ..marketplaces import amazon_cart_url, country_code, currency_for
from ..models import (CatalogItem, Finding, FindingStatus, OrderRecordSnapshot, Property, PRStatus, PurchaseLine,
                      PurchaseRequest, QtyRule)

log = logging.getLogger(__name__)

LIVE = (PRStatus.pending_approval, PRStatus.approved, PRStatus.sent, PRStatus.quote_review, PRStatus.confirmed,
        PRStatus.dispatched, PRStatus.delivered, PRStatus.installed)
ASIN = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})")
AMAZON_CART = "https://www.amazon.ca/gp/aws/cart/add.html"


def region_code(prop: Property) -> str:
    """Two-letter country for a property: its own when that country is supported, otherwise the home market."""
    home = settings.market_country
    code = country_code(prop.country, home)
    return code if code in settings.supported_countries else home


def _price(l: PurchaseLine) -> float:
    return l.unit_price_quoted if l.unit_price_quoted is not None else l.unit_price_estimate


def _store(l: PurchaseLine, cat: CatalogItem | None, pr: PurchaseRequest) -> str:
    return l.buy_store or (cat.store if cat and cat.store else None) or pr.vendor.name


def lines_for(db: Session, prop: Property) -> list[dict]:
    out = []
    prs = db.scalars(select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id,
                                                   PurchaseRequest.status.in_(LIVE))
                     .order_by(PurchaseRequest.id)).all()
    for pr in prs:
        for l in pr.lines:
            if l.available is False:
                continue
            cat = l.finding.catalog_item if l.finding else None
            out.append({
                "request": pr.number, "status": pr.status.value, "item": l.name, "qty": l.qty, "unit": l.unit,
                "store": _store(l, cat, pr), "unit_price": round(_price(l), 2),
                "total": round(_price(l) * l.qty, 2), "currency": pr.currency,
                "link": l.buy_url or (cat.product_url if cat else None),
                "item_type": cat.item_type if cat else None,
                "catalog_item_id": cat.id if cat else None,
            })
    return out


def _ordered_quantities_by_type(db: Session, prop: Property) -> dict[str, float]:
    """Return quantities already covered by live orders, grouped by item type.

    Vendor alternatives sharing a group_id represent the same proposed purchase,
    so only the largest quantity for that item type in each group is counted.
    Separate purchase groups count independently.
    """
    requests = db.scalars(
        select(PurchaseRequest).where(
            PurchaseRequest.property_id == prop.id,
            PurchaseRequest.status.in_(LIVE),
        ).order_by(PurchaseRequest.id)
    ).all()

    # Sum duplicate-type lines within each request, then take the largest
    # request total within a group. Vendor alternatives share the same group.
    request_totals: dict[tuple[str, int, str], float] = {}
    online_ids = {pr.id for pr in requests if pr.buy_online}
    for pr in requests:
        group_key = pr.group_id or f"pr-{pr.id}"
        for line in pr.lines:
            if line.available is False:
                continue
            cat = line.finding.catalog_item if line.finding else None
            type_key = (cat.item_type or cat.name if cat else line.name).strip().lower()
            key = (group_key, pr.id, type_key)
            try:
                qty = float(line.qty or 0)
            except (TypeError, ValueError):
                continue
            request_totals[key] = request_totals.get(key, 0.0) + qty

    # (purchase group, item type) -> quantity covered by that group.
    group_totals: dict[tuple[str, str], float] = {}
    online_totals: dict[tuple[str, str], float] = {}
    for (group_key, request_id, type_key), qty in request_totals.items():
        key = (group_key, type_key)
        if request_id in online_ids:
            # Split online requests contain disjoint purchased/pending units.
            online_totals[key] = online_totals.get(key, 0.0) + qty
        else:
            group_totals[key] = max(group_totals.get(key, 0.0), qty)
    for key, qty in online_totals.items():
        group_totals[key] = max(group_totals.get(key, 0.0), qty)

    totals: dict[str, float] = {}
    for (_, type_key), qty in group_totals.items():
        totals[type_key] = totals.get(type_key, 0.0) + qty
    return totals


def order_document(db: Session, prop: Property) -> dict:
    lines = lines_for(db, prop)
    ordered_by_type = _ordered_quantities_by_type(db, prop)

    # Cross-check by item type, not brand: any 1.7 L kettle counts as "kettle".
    missing, decor = [], []
    has_findings = _has_findings(db, prop)
    for item in db.scalars(select(CatalogItem).where(CatalogItem.active.is_(True)).order_by(CatalogItem.category)):
        if not applies_to(item, prop):
            continue
        if item.is_decor:
            decor.append({"item": item.name, "category": item.category, "note": "Pick by hand for this unit"})
            continue
        if (item.key in (prop.excluded_items or [])) or item.id in (prop.excluded_items or []):
            continue

        required = float(required_qty(item, prop))
        type_key = (item.item_type or item.name).strip().lower()
        already_ordered = ordered_by_type.get(type_key, 0.0)
        remaining = max(0.0, required - already_ordered)
        if remaining <= 1e-9:
            continue

        # Keep the existing inspection rule: when inspections exist, only report
        # checklist items with an unresolved finding. A partially covered open
        # finding reports just the quantity still outstanding.
        open_finding = db.scalar(select(Finding.id).where(
            Finding.property_id == prop.id, Finding.catalog_item_id == item.id,
            Finding.status != FindingStatus.dismissed, Finding.status != FindingStatus.resolved).limit(1))
        if open_finding is not None or not has_findings:
            missing.append({
                "item": item.name,
                "item_type": item.item_type,
                "qty": int(remaining) if remaining.is_integer() else remaining,
                "store": item.store,
                "estimate": item.unit_price_estimate,
            })
    code = region_code(prop)
    catalog_currency = settings.currency if code == settings.market_country else currency_for(code, settings.market_country)
    totals = {}
    for line in lines:
        totals[line["currency"]] = round(totals.get(line["currency"], 0) + line["total"], 2)
    # Never add CAD and INR together when a property contains historical and
    # India-demo orders. Catalog estimates still use the property's own market.
    currency = next(iter(totals)) if len(totals) == 1 else catalog_currency
    total = sum(totals.values()) if len(totals) <= 1 else None
    return {"property": {"id": prop.id, "code": prop.code, "name": prop.name}, "currency": currency, "country": code,
            "total": total, "totals_by_currency": totals, "catalog_currency": catalog_currency,
            "lines": lines, "not_ordered": missing, "decor_to_pick": decor}


def _has_findings(db: Session, prop: Property) -> bool:
    return db.scalar(select(Finding.id).where(Finding.property_id == prop.id).limit(1)) is not None


def order_document_csv(db: Session, prop: Property) -> str:
    return _csv(prop, order_document(db, prop))


def _csv(prop: Property, doc: dict) -> str:
    """The order record as a spreadsheet. Works from a document dict, so a saved snapshot can be turned into
    exactly the CSV it would have been on the day."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Property", prop.code, prop.name])
    w.writerow([])
    w.writerow(["Order", "Status", "Item", "Qty", "Store", "Unit price", "Total", "Currency", "Product link"])
    for x in doc["lines"]:
        w.writerow([x["request"], x["status"], x["item"], f'{x["qty"]:g}', x["store"], x["unit_price"], x["total"],
                    x["currency"], x["link"] or ""])
    w.writerow([])
    for currency, total in (doc.get("totals_by_currency") or {doc["currency"]: doc["total"]}).items():
        w.writerow(["", "", "Total", "", "", "", total, currency, ""])
    if doc["not_ordered"]:
        w.writerow([])
        w.writerow(["NOT ORDERED YET (on the checklist)"])
        for x in doc["not_ordered"]:
            w.writerow(["", "", x["item"], f'{x["qty"]:g}', x["store"] or "", x["estimate"]])
    if doc["decor_to_pick"]:
        w.writerow([])
        w.writerow(["DECOR TO PICK BY HAND"])
        for x in doc["decor_to_pick"]:
            w.writerow(["", "", x["item"]])
    return buf.getvalue()


# ---- automatic snapshots and email --------------------------------------------------------------------------

EMAIL_COOLDOWN_MINUTES = 10      # the same kind of email for the same property is sent at most this often

EVENT_LABELS = {"plan_approved": "plan approved", "confirmed": "order confirmed", "delivered": "goods delivered",
                "installed": "items installed", "manual": "saved by hand"}


def _digest(doc: dict) -> str:
    """Fingerprint of what matters in the record, so the same record isn't saved twice."""
    keep = {"lines": [[x["request"], x["status"], x["item"], x["qty"], x["store"], x["unit_price"], x["link"]]
                      for x in doc["lines"]],
            "not_ordered": [[x["item"], x["qty"]] for x in doc["not_ordered"]], "total": doc["total"]}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()


def _summary(doc: dict) -> str:
    totals = doc.get("totals_by_currency") or {doc["currency"]: doc["total"]}
    amounts = " · ".join(f"{total:,.2f} {currency}" for currency, total in totals.items())
    text = f'{len(doc["lines"])} items ordered, {amounts}' 
    if doc["not_ordered"]:
        text += f', {len(doc["not_ordered"])} still to order'
    return text


def snapshot(db: Session, prop: Property, reason: str, actor: str = "system",
             force: bool = False) -> OrderRecordSnapshot | None:
    """Save a dated copy of the order record. Returns None when snapshots are off (a manual one always works),
    when nothing has been ordered yet, or when the record is the same as the last saved copy."""
    if reason != "manual" and not settings.order_record_snapshots:
        return None
    doc = order_document(db, prop)
    if not doc["lines"] and reason != "manual":
        return None
    digest = _digest(doc)
    last = db.scalar(select(OrderRecordSnapshot).where(OrderRecordSnapshot.property_id == prop.id)
                     .order_by(OrderRecordSnapshot.id.desc()).limit(1))
    if last is not None and last.digest == digest and not force:
        return None
    snap = OrderRecordSnapshot(property_id=prop.id, reason=reason, summary=_summary(doc), digest=digest,
                               data=json.loads(json.dumps(doc, default=str)), item_count=len(doc["lines"]),
                               currency=doc["currency"], created_by=actor)
    db.add(snap)
    db.flush()
    return snap


def snapshots(db: Session, prop: Property) -> list[OrderRecordSnapshot]:
    """Saved copies, newest first."""
    return list(db.scalars(select(OrderRecordSnapshot).where(OrderRecordSnapshot.property_id == prop.id)
                           .order_by(OrderRecordSnapshot.id.desc())))


def snapshot_csv(prop: Property, snap: OrderRecordSnapshot) -> str:
    return _csv(prop, snap.data)


def email_record(db: Session, prop: Property, snap: OrderRecordSnapshot) -> list[str]:
    """Email a snapshot (CSV attached) to ORDER_RECORD_EMAILS when its event is one of ORDER_RECORD_EMAIL_EVENTS.
    Returns the addresses it reached. Nothing is sent, and nothing fails, when email isn't set up."""
    if not settings.order_record_emails or snap.reason not in settings.order_record_email_events:
        return []
    if not (settings.smtp_host and settings.smtp_from):
        return []
    recent = db.scalar(select(OrderRecordSnapshot.id).where(
        OrderRecordSnapshot.property_id == prop.id, OrderRecordSnapshot.reason == snap.reason,
        OrderRecordSnapshot.emailed_to.isnot(None), OrderRecordSnapshot.id != snap.id,
        OrderRecordSnapshot.created_at >= datetime.now(timezone.utc) - timedelta(minutes=EMAIL_COOLDOWN_MINUTES)).limit(1))
    if recent is not None:      # several orders in one group move together: one email is enough
        return []
    from ..channels import ChannelError, send_email
    label = EVENT_LABELS.get(snap.reason, snap.reason)
    link = f"\n\nOpen: {settings.app_url}/properties/{prop.id}?tab=record" if settings.app_url else ""
    body = (f"{prop.name} ({prop.code}): {label}.\n\n{snap.summary}.\n"
            f"The full order record is attached as a spreadsheet.{link}\n\n{settings.company_name}")
    attach = [(f"{prop.code}-order-record-{snap.created_at:%Y-%m-%d}.csv", snapshot_csv(prop, snap).encode("utf-8"),
               "text/csv")]
    sent = []
    for to in settings.order_record_emails:
        try:
            send_email(to, f"{prop.code}: order record ({label})", body, attachments=attach)
            sent.append(to)
        except ChannelError as exc:
            log.warning("order record email to %s failed: %s", to, exc)
    if sent:
        snap.emailed_to = ", ".join(sent)[:500]
    return sent


def record_event(db: Session, prop: Property, reason: str, actor: str = "system") -> OrderRecordSnapshot | None:
    """Something happened to an order: save a snapshot and email it. Never raises."""
    try:
        with db.begin_nested():                 # a failure here rolls back only this, not the order
            snap = snapshot(db, prop, reason, actor)
            if snap is not None:
                email_record(db, prop, snap)
        return snap
    except Exception:                           # noqa: BLE001
        log.exception("order record snapshot failed for property %s", prop.id)
        return None


def carts(db: Session, prop: Property) -> list[dict]:
    """Group live, not-yet-bought lines by store so a person can fill each cart and check out themselves."""
    code = region_code(prop)
    cart_url = amazon_cart_url(code, settings.market_country) or AMAZON_CART
    amazon_site = urlparse(cart_url).netloc.lower().removeprefix("www.")       # e.g. amazon.ca, amazon.co.uk
    by_store: dict[tuple[str, str], list[dict]] = {}
    for x in lines_for(db, prop):
        if x["status"] not in (PRStatus.pending_approval.value, PRStatus.approved.value):
            continue
        by_store.setdefault((x["store"], x["currency"]), []).append(x)
    out = []
    for (store, currency), items in sorted(by_store.items()):
        cart = {"store": store, "currency": currency, "items": items, "total": round(sum(i["total"] for i in items), 2), "country": code,
                "cart_link": None, "note": "Add each item from its link, then check out yourself."}
        if "amazon" in store.lower() and currency == "INR" and settings.purchasing_market_override == "IN":
            cart["country"] = "IN"
            cart["note"] = "Open the approved buying plan in Purchases and prepare the Amazon.in cart in Chrome."
        elif "amazon" in store.lower():
            parts, ok = [], True
            for i in items:
                link = (i["link"] or "").strip()
                if not link:
                    # Alternative vendor requests can share the same store label but may not
                    # have a product URL. Keep those out of the pre-filled cart.
                    continue
                m = ASIN.search(link)
                host = urlparse(link).netloc.lower().removeprefix("www.")
                # A product URL from another country's Amazon site must never enter this cart.
                if not m or host != amazon_site:
                    ok = False
                    break
                parts.append(f"ASIN.{len(parts) + 1}={m.group(1)}&Quantity.{len(parts) + 1}={int(i['qty'])}")
            if ok and parts:
                cart["cart_link"] = f"{cart_url}?{'&'.join(parts)}"
                cart["note"] = "Opens an Amazon cart with these items. Review it and check out yourself."
        out.append(cart)
    return out


# ------------------------------------------------------------------ gap check before approval

CHECK_FLAGS = ("duplicate", "not_on_checklist")      # line flags this check owns; price / stock flags belong to compare.py


def _utc(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _type_key(line: PurchaseLine, cat: CatalogItem | None) -> str:
    return (cat.item_type or cat.name if cat else line.name).lower()


def _group(db: Session, pr: PurchaseRequest) -> list[PurchaseRequest]:
    """The request and the others sent for the same items (kept here so this module doesn't import procurement)."""
    if not pr.group_id:
        return [pr]
    return list(db.scalars(select(PurchaseRequest).where(PurchaseRequest.group_id == pr.group_id)
                           .order_by(PurchaseRequest.id)))


def check_plan(db: Session, pr: PurchaseRequest, save: bool = True) -> dict:
    """Check a buying plan against the checklist and the property's other live orders.

    Returns {"missing", "duplicates", "not_on_checklist", "flags", "decor_to_pick", "ok", "checked_at"}:
    - missing: checklist items no live order covers (by item type, so any 1.7 L kettle counts as "kettle")
    - duplicates: the same item type twice in the plan, or more ordered, with other recent orders, than the
      checklist needs (orders from the last DUPLICATE_WINDOW_DAYS)
    - not_on_checklist: items in the plan that aren't catalog items (inspector or AI additions): worth a look
    - flags: price_high / no_online_price / out_of_stock from the online price check
    With save=True the result is stored on the plan (gap_report) and as duplicate / not_on_checklist flags on the lines.
    """
    db.flush()
    prop = pr.property
    members = [m for m in _group(db, pr) if m.status not in (PRStatus.cancelled, PRStatus.rejected)] or [pr]
    member_ids = {m.id for m in members}

    # each distinct item once (every vendor in a group is asked for the same items)
    items: dict[str, dict] = {}
    online_quantities: dict[str, float] = {}
    for m in members:
        for l in m.lines:
            if l.available is False:
                continue
            cat = l.finding.catalog_item if l.finding else None
            it = items.setdefault(l.name.lower(), {"name": l.name, "qty": 0.0, "cat": cat, "lines": []})
            if m.buy_online:
                name_key = l.name.lower()
                online_quantities[name_key] = online_quantities.get(name_key, 0.0) + l.qty
            else:
                it["qty"] = max(it["qty"], l.qty)
            it["lines"].append(l)
    for name_key, online_qty in online_quantities.items():
        items[name_key]["qty"] = max(items[name_key]["qty"], online_qty)

    duplicates: list[dict] = []
    flagged: set[str] = set()

    # 1. the same type twice in this plan
    by_type: dict[str, list[dict]] = {}
    for it in items.values():
        by_type.setdefault(_type_key(it["lines"][0], it["cat"]), []).append(it)
    for tkey, group in by_type.items():
        if len(group) > 1:
            names = [g["name"] for g in group]
            duplicates.append({"item": ", ".join(names), "reason": f"{len(group)} items of the same type ({tkey}) in this plan"})
            flagged.update(n.lower() for n in names)

    # 2. more ordered than the checklist needs, counting the property's other live orders from the last N days
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.duplicate_window_days)
    per_group: dict[tuple[str, str], float] = {}
    online_per_group: dict[tuple[str, str], float] = {}
    who: dict[str, str] = {}
    others = db.scalars(select(PurchaseRequest).where(PurchaseRequest.property_id == prop.id,
                                                      PurchaseRequest.status.in_(LIVE),
                                                      PurchaseRequest.id.notin_(member_ids))).all()
    for o in others:
        created = _utc(o.created_at)
        if created is not None and created < cutoff:
            continue
        og = o.group_id or f"pr-{o.id}"
        for l in o.lines:
            if l.available is False:
                continue
            cat = l.finding.catalog_item if l.finding else None
            k = (og, _type_key(l, cat))
            if o.buy_online:
                online_per_group[k] = online_per_group.get(k, 0.0) + l.qty
            else:
                per_group[k] = max(per_group.get(k, 0.0), l.qty)  # vendor alternatives
            who[k[1]] = o.number
    for key, online_qty in online_per_group.items():
        per_group[key] = max(per_group.get(key, 0.0), online_qty)
    for it in items.values():
        tkey = _type_key(it["lines"][0], it["cat"])
        prior = sum(q for (g, k), q in per_group.items() if k == tkey)
        if prior <= 0:
            continue
        need = required_qty(it["cat"], prop) if it["cat"] is not None else None
        if need is None or prior + it["qty"] > need + 1e-9:
            duplicates.append({"item": it["name"], "reason": (
                f"{prior:g} already on order ({who[tkey]})" + (f", checklist needs {need:g}" if need is not None else ""))
                + f"; this plan adds {it['qty']:g}"})
            flagged.add(it["name"].lower())

    doc = order_document(db, prop)
    not_on_list = [it["name"] for it in items.values() if it["cat"] is None]
    flags = [{"item": it["name"], "flags": [f for f in (it["lines"][0].flags or []) if f not in CHECK_FLAGS]}
             for it in items.values() if [f for f in (it["lines"][0].flags or []) if f not in CHECK_FLAGS]]
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "missing": doc["not_ordered"],
              "duplicates": duplicates, "not_on_checklist": not_on_list, "flags": flags,
              "decor_to_pick": doc["decor_to_pick"], "ok": not doc["not_ordered"] and not duplicates}

    if save:
        for it in items.values():
            for l in it["lines"]:
                keep = [f for f in (l.flags or []) if f not in CHECK_FLAGS]
                new = (["duplicate"] if it["name"].lower() in flagged else []) + (["not_on_checklist"] if it["cat"] is None else [])
                l.flags = (keep + new) or None
        for m in members:
            merged = dict(m.gap_report or {})                         # keeps compare.py's out_of_stock note
            merged.update(report)
            m.gap_report = merged
        db.flush()
    return report


def blocking_reason(report: dict) -> str | None:
    """Why approval should wait, when BLOCK_APPROVAL_ON_GAPS is on and checklist items are still missing."""
    if not settings.block_approval_on_gaps or not report.get("missing"):
        return None
    names = ", ".join(x["item"] for x in report["missing"][:5])
    more = len(report["missing"]) - 5
    return (f"{len(report['missing'])} checklist item(s) aren't on any order yet: {names}" + (f" and {more} more" if more > 0 else "")
            + ". Add them to a plan, or mark them not needed for this property.")


# ------------------------------------------------------------------ master list import

TRUE = {"1", "true", "yes", "y", "x"}
RULES = {r.value: r for r in QtyRule}
RULE_ALIASES = {"fixed": "fixed", "per unit": "fixed", "per bedroom": "per_bedroom", "per bathroom": "per_bathroom",
                "per bed": "per_bed", "per guest": "per_guest"}


def import_catalog(db: Session, text: str, replace: bool = False) -> dict:
    """CSV columns (header row, any order): name, category, price, rule, qty, store, link, item_type, decor, search_name.
    Existing items with the same key (made from the name) are updated; `replace` hides everything else."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in reader]
    created = updated = 0
    errors: list[str] = []
    seen: set[str] = set()
    for n, r in enumerate(rows, start=2):
        name = r.get("name") or r.get("item")
        if not name:
            continue
        try:
            price = float((r.get("price") or r.get("typical price") or "0").replace("$", "").replace(",", ""))
        except ValueError:
            errors.append(f"Row {n} ({name}): price isn't a number")
            continue
        if price <= 0:
            errors.append(f"Row {n} ({name}): price must be above 0")
            continue
        rule_text = (r.get("rule") or r.get("quantity rule") or "fixed").lower().replace("_", " ")
        rule = RULES.get(RULE_ALIASES.get(rule_text, rule_text.replace(" ", "_")))
        if rule is None:
            errors.append(f"Row {n} ({name}): unknown rule '{rule_text}'")
            continue
        try:
            qty = float(r.get("qty") or 1)
        except (TypeError, ValueError):
            errors.append(f"Row {n} ({name}): qty isn't a number")
            continue
        if not math.isfinite(qty) or qty <= 0:
            errors.append(f"Row {n} ({name}): qty must be above 0")
            continue
        key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:64]
        seen.add(key)
        fields = dict(name=name, category=r.get("category") or "General", unit_price_estimate=price, qty_rule=rule,
                      qty=qty, store=r.get("store") or None, product_url=(r.get("link") or r.get("product link") or None),
                      item_type=(r.get("item_type") or r.get("item type") or name).lower()[:80],
                      is_decor=(r.get("decor") or "").lower() in TRUE, search_name=r.get("search_name") or None,
                      active=True)
        item = db.scalar(select(CatalogItem).where(CatalogItem.key == key))
        if item:
            for k, v in fields.items():
                setattr(item, k, v)
            updated += 1
        else:
            db.add(CatalogItem(key=key, **fields))
            created += 1
    hidden = 0
    if replace and seen:
        for item in db.scalars(select(CatalogItem).where(CatalogItem.active.is_(True))):
            if item.key not in seen:
                item.active = False
                hidden += 1
    db.commit()
    return {"created": created, "updated": updated, "hidden": hidden, "errors": errors}
    
