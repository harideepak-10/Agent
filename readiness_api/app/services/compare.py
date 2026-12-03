"""
Quote comparison: the same items, priced by every vendor that was asked, next to the
catalog estimate and the best price found online (Amazon, Flipkart, …).
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..llm import AnthropicClient, get_llm
from ..models import OnlinePrice, PRStatus, PurchaseRequest
from .procurement import CLOSED, ProcurementError, group_members

log = logging.getLogger(__name__)

ONLINE_SYSTEM = """You check current online prices in India for a short-term-rental company.
For each item, search the allowed shopping sites and find the cheapest suitable new product
(a reasonable everyday version, not luxury, not a bulk pack unless the quantity needs it).
Return JSON: {"items": [{"name": "<item name exactly as given>", "store": "Amazon|Flipkart|…",
"title": "<product title>", "price": <price for ONE unit in INR, number>, "url": "<product page URL>"}]}
Only include prices you actually saw on the page. If you can't find an item, leave it out."""


def _key(line) -> str:
    return str(line.finding_id) if line.finding_id else line.name.strip().lower()


def comparison(db: Session, pr: PurchaseRequest) -> dict:
    members = group_members(db, pr)
    group_id = pr.group_id or f"pr-{pr.id}"
    online = {}
    for op in db.scalars(select(OnlinePrice).where(OnlinePrice.group_id == group_id)):
        cur = online.get(op.item_name.lower())
        if cur is None or op.price < cur.price:
            online[op.item_name.lower()] = op

    rows: dict[str, dict] = {}
    for m in members:
        for l in m.lines:
            r = rows.setdefault(_key(l), {"name": l.name, "qty": l.qty, "unit": l.unit,
                                          "estimate": l.unit_price_estimate, "quotes": {}})
            r["quotes"][m.id] = {"price": l.unit_price_quoted, "available": l.available}

    vendors = []
    for m in members:
        quoted = m.quoted_total is not None and m.status not in (PRStatus.pending_approval,)
        missing = [l.name for l in m.lines if l.available is False]
        vendors.append({
            "request_id": m.id, "number": m.number, "vendor": m.vendor.name, "status": m.status.value,
            "quoted": quoted, "total": m.quoted_total, "missing": missing, "complete": quoted and not missing,
            "eta": m.eta, "note": m.vendor_note, "can_choose": m.status == PRStatus.quote_review and quoted,
            "chosen": m.status in (PRStatus.confirmed, PRStatus.dispatched, PRStatus.delivered, PRStatus.installed),
        })

    out_rows = []
    for r in rows.values():
        prices = [(vid, q["price"]) for vid, q in r["quotes"].items() if q["available"] and q["price"]]
        best_vendor = min(prices, key=lambda x: x[1]) if prices else None
        op = online.get(r["name"].lower())
        best = None
        if best_vendor:
            best = {"source": next(v["vendor"] for v in vendors if v["request_id"] == best_vendor[0]), "price": best_vendor[1]}
        if op and (best is None or op.price < best["price"]):
            best = {"source": f"{op.store} (online)", "price": op.price}
        out_rows.append({
            "name": r["name"], "qty": r["qty"], "unit": r["unit"], "estimate": r["estimate"],
            "quotes": {str(k): v for k, v in r["quotes"].items()},
            "online": {"store": op.store, "title": op.title, "price": op.price, "url": op.url,
                       "checked_at": op.checked_at.isoformat()} if op else None,
            "best": best,
        })

    # Recommendation: cheapest vendor that can supply everything; otherwise cheapest overall.
    quoted = [v for v in vendors if v["quoted"] and v["status"] not in [s.value for s in CLOSED]]
    pick = min([v for v in quoted if v["complete"]] or quoted, key=lambda v: v["total"], default=None)
    estimate_total = sum(r["qty"] * r["estimate"] for r in out_rows)
    online_total = sum(r["qty"] * r["online"]["price"] for r in out_rows if r["online"])
    recommendation = None
    if pick:
        cheaper_online = [r["name"] for r in out_rows if r["online"] and r["quotes"].get(str(pick["request_id"]), {}).get("price")
                          and r["online"]["price"] < r["quotes"][str(pick["request_id"])]["price"]]
        recommendation = {
            "request_id": pick["request_id"], "vendor": pick["vendor"], "total": pick["total"],
            "complete": pick["complete"], "vs_estimate": round(pick["total"] - estimate_total, 2),
            "cheaper_online": cheaper_online,
        }
    return {
        "group_id": group_id, "currency": pr.currency, "estimate_total": round(estimate_total, 2),
        "online_total": round(online_total, 2) if online_total else None,
        "online_checked": bool(online), "vendors": vendors, "rows": out_rows, "recommendation": recommendation,
        "waiting_for": [v["vendor"] for v in vendors if v["status"] in ("sent", "approved")],
    }


def check_online(db: Session, pr: PurchaseRequest) -> dict:
    llm = get_llm()
    if not isinstance(llm, AnthropicClient):
        raise ProcurementError("Online price check needs the Anthropic AI key (LLM_PROVIDER=anthropic).")
    members = group_members(db, pr)
    group_id = pr.group_id or f"pr-{pr.id}"
    items, seen = [], set()
    for l in members[0].lines:
        if l.name.lower() in seen:
            continue
        seen.add(l.name.lower())
        items.append({"name": l.name, "qty": l.qty, "unit": l.unit, "our_estimate_per_unit": l.unit_price_estimate})
    user = (f"Sites: {', '.join(settings.online_price_sites)}\nCurrency: INR\nItems:\n"
            + json.dumps(items, ensure_ascii=False))
    try:
        result = llm.search_json(ONLINE_SYSTEM, user, settings.online_price_sites, max_uses=min(4 + 2 * len(items), 20))
    except Exception as exc:
        log.warning("online price check failed: %s", exc)
        raise ProcurementError(f"Online price check failed: {exc}") from exc

    names = {i["name"].lower(): i["name"] for i in items}
    db.execute(delete(OnlinePrice).where(OnlinePrice.group_id == group_id))
    found = 0
    for x in (result.get("items") or []):
        name = names.get(str(x.get("name", "")).strip().lower())
        try:
            price = float(x.get("price"))
        except (TypeError, ValueError):
            continue
        if not name or price <= 0:
            continue
        db.add(OnlinePrice(group_id=group_id, item_name=name, store=str(x.get("store") or "Online")[:60],
                           title=(str(x.get("title") or "")[:400] or None), price=price,
                           url=(str(x.get("url") or "")[:1000] or None)))
        found += 1
    db.flush()
    return comparison(db, pr)
