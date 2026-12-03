"""
Buying plan for a group of requests: each item at its catalog price, the best price found
online (Amazon, Flipkart, …), and where it's being bought — online when that's the same or
cheaper, otherwise from whichever vendor accepts it first.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..llm import AnthropicClient, get_llm
from ..models import OnlinePrice, PRStatus, PurchaseRequest
from .procurement import CLOSED, ProcurementError, group_members, line_key

log = logging.getLogger(__name__)

ONLINE_SYSTEM = """You check current online prices in India for a short-term-rental company.
For each item, search the allowed shopping sites and find the cheapest suitable new product
(a reasonable everyday version, not luxury, not a bulk pack unless the quantity needs it).
Return JSON: {"items": [{"name": "<item name exactly as given>", "store": "Amazon|Flipkart|…",
"title": "<product title>", "price": <price for ONE unit in INR, number>, "url": "<product page URL>"}]}
Only include prices you actually saw on the page. If you can't find an item, leave it out."""

RECHECK_AFTER = timedelta(hours=24)
ACTIVE = (PRStatus.sent, PRStatus.approved)


def _gid(pr: PurchaseRequest) -> str:
    return pr.group_id or f"pr-{pr.id}"


def _best_online(db: Session, group_id: str) -> dict[str, OnlinePrice]:
    best: dict[str, OnlinePrice] = {}
    for op in db.scalars(select(OnlinePrice).where(OnlinePrice.group_id == group_id)):
        cur = best.get(op.item_name.lower())
        if cur is None or op.price < cur.price:
            best[op.item_name.lower()] = op
    return best


def _checked_at(db: Session, group_id: str):
    return db.scalar(select(OnlinePrice.checked_at).where(OnlinePrice.group_id == group_id)
                     .order_by(OnlinePrice.checked_at.desc()).limit(1))


def check_online(db: Session, pr: PurchaseRequest) -> dict:
    """AI searches the shopping sites for every item in the group and stores the prices found."""
    llm = get_llm()
    if not isinstance(llm, AnthropicClient):
        raise ProcurementError("Online price check needs the Anthropic AI key (LLM_PROVIDER=anthropic).")
    group_id = _gid(pr)
    items, seen = [], set()
    for m in group_members(db, pr):
        for l in m.lines:
            if l.name.lower() in seen:
                continue
            seen.add(l.name.lower())
            items.append({"name": l.name, "qty": l.qty, "unit": l.unit, "our_price_per_unit": l.unit_price_estimate})
    if not items:
        raise ProcurementError("No items to check")
    user = (f"Sites: {', '.join(settings.online_price_sites)}\nCurrency: INR\nItems:\n"
            + json.dumps(items, ensure_ascii=False))
    try:
        result = llm.search_json(ONLINE_SYSTEM, user, settings.online_price_sites, max_uses=min(4 + 2 * len(items), 20))
    except Exception as exc:
        log.warning("online price check failed: %s", exc)
        raise ProcurementError(f"Online price check failed: {exc}") from exc

    names = {i["name"].lower(): i["name"] for i in items}
    db.execute(delete(OnlinePrice).where(OnlinePrice.group_id == group_id))
    now = datetime.now(timezone.utc)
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
                           url=(str(x.get("url") or "")[:1000] or None), checked_at=now))
    db.flush()
    return plan(db, pr)


def online_matches(db: Session, members: list[PurchaseRequest]) -> tuple[dict, str]:
    """Items whose online price is the same as or below the catalog price, keyed by line.
    Checks online first if that hasn't been done in the last day. Returns (matches, note)."""
    if not members:
        return {}, ""
    pr = members[0]
    group_id = _gid(pr)
    last = _checked_at(db, group_id)
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    note = ""
    if last is None or datetime.now(timezone.utc) - last > RECHECK_AFTER:
        try:
            check_online(db, pr)
        except ProcurementError as e:
            note = f"Online prices not checked ({e}); everything goes to vendors."
    best = _best_online(db, group_id)
    matches = {}
    for m in members:
        for l in m.lines:
            op = best.get(l.name.lower())
            if op and op.price <= l.unit_price_estimate:
                matches[line_key(l)] = op
    if not note:
        note = (f"{len(matches)} item(s) same or cheaper online; the rest sent at catalog price"
                if matches else "Nothing cheaper online; sent at catalog price")
    return matches, note


def plan(db: Session, pr: PurchaseRequest) -> dict:
    members = group_members(db, pr)
    group_id = _gid(pr)
    best = _best_online(db, group_id)
    rows: dict[str, dict] = {}
    for m in members:
        for l in m.lines:
            r = rows.setdefault(line_key(l), {"name": l.name, "qty": l.qty, "unit": l.unit,
                                             "estimate": l.unit_price_estimate, "source": None, "price": None,
                                             "state": "draft", "buy_url": None, "declined_by": []})
            if m.status in CLOSED and not (l.available is False and l.note == "Can't supply"):
                continue
            if m.buy_online:
                r.update(source=f"{l.buy_store or 'Online'} (online)", price=l.unit_price_quoted, buy_url=l.buy_url,
                         state="bought" if m.status not in (PRStatus.approved,) else "to_buy")
            elif l.available is True:
                r.update(source=m.vendor.name, price=l.unit_price_quoted or l.unit_price_estimate,
                         state="accepted" if m.status == PRStatus.quote_review else "ordered")
            elif l.available is False and l.note == "Can't supply":
                r["declined_by"].append(m.vendor.name)
            elif l.available is None and m.status in ACTIVE and r["state"] not in ("ordered", "accepted", "bought", "to_buy"):
                r["state"] = "waiting"
    out_rows = []
    for r in rows.values():
        op = best.get(r["name"].lower())
        r["online"] = ({"store": op.store, "title": op.title, "price": op.price, "url": op.url} if op else None)
        r["cheaper_online"] = bool(op and op.price <= r["estimate"])
        if r["state"] == "draft" and any(m.status not in (PRStatus.pending_approval,) for m in members):
            r["state"] = "not_sourced"
        out_rows.append(r)

    vendors = [{
        "request_id": m.id, "number": m.number, "vendor": m.vendor.name, "status": m.status.value,
        "buy_online": m.buy_online,
        "accepted": [l.name for l in m.lines if l.available is True and not m.buy_online],
        "declined": [l.name for l in m.lines if l.available is False and l.note == "Can't supply"],
        "open": [l.name for l in m.lines if l.available is None],
    } for m in members]
    estimate_total = sum(r["qty"] * r["estimate"] for r in out_rows)
    online_saving = sum(r["qty"] * (r["estimate"] - r["price"]) for r in out_rows
                        if r["source"] and r["source"].endswith("(online)") and r["price"] is not None)
    last = _checked_at(db, group_id)
    return {
        "group_id": group_id, "currency": pr.currency, "estimate_total": round(estimate_total, 2),
        "online_checked_at": last.isoformat() if last else None, "online_saving": round(online_saving, 2),
        "rows": out_rows, "vendors": vendors,
        "waiting_for": [v["vendor"] for v in vendors if v["status"] in ("sent", "approved") and not v["buy_online"] and v["open"]],
    }


comparison = plan   # older name
