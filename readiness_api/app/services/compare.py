"""
Buying plan for a group of requests: each item at its catalog price, the best price found
online (Amazon, Walmart, IKEA, Flipkart, …), and where it's being bought — online when that's the same or
cheaper, otherwise from whichever vendor accepts it first.

The shops searched and the currency follow the property's country (see app/marketplaces.py and
SUPPORTED_COUNTRIES). Each ordered line also gets warning flags: price_high, no_online_price, out_of_stock.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..llm import AnthropicClient, get_llm
from ..marketplaces import STORE_LABELS, Country, country_code, profile, store_label   # STORE_LABELS: kept for older imports
from ..models import OnlinePrice, PRStatus, PurchaseRequest
from .procurement import CLOSED, ProcurementError, group_members, line_key

log = logging.getLogger(__name__)

def online_system(country: str = "Canada", currency: str = "CAD", sites: list[str] | None = None) -> str:
    """Instructions for the price search, for one country, currency and list of shops."""
    first = (sites or ["walmart.ca", "amazon.ca"])
    example = f'(for example "steam iron site:{first[0]}"' + (f', then the same on {first[1]})' if len(first) > 1 else ")")
    return f"""You check current online prices in {country} ({currency}) for a short-term-rental company.
Check EVERY site you're given, one by one: run a separate search on each site for each item
{example}. Don't stop after the
first site, even when its price looks good. On each site find the cheapest suitable new product
(a reasonable everyday version, not luxury, not a bulk pack unless the quantity needs it).
Return JSON with one entry per item PER SITE where you found it:
{{"items": [{{"name": "<item name exactly as given>", "store": "<store name, e.g. Amazon|Walmart|IKEA|Flipkart|…>",
"title": "<product title>", "price": <price for ONE unit in {currency}, number>, "url": "<product page URL>"}}]}}
When an item has "search_for", search for exactly that product (that brand and model) and pick it,
or the closest listing of the same brand and size; "name" stays the item name as given.
Only include prices you actually saw, for products that ship to {country}. When the product you would
pick is out of stock, return its entry with "in_stock": false and leave the price out. If an item isn't on a
site, leave that entry out."""


ONLINE_SYSTEM = online_system()      # the Canada default; check_online() builds one for the property's country

# Flags this module owns. Others (duplicate, not_on_checklist) are set elsewhere and left alone here.
COMPARE_FLAGS = ("price_high", "no_online_price", "out_of_stock")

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


def _store_name(store: str, url: str) -> str:
    """Name the store from its URL when possible, so "amazon" / "Amazon.in" count as one store."""
    return store_label(store, url)


def region(pr: PurchaseRequest) -> tuple[Country, list[str]]:
    """The country, and the shops to check, for a request's property.
    A property in one of SUPPORTED_COUNTRIES uses that country's shops; anything else uses the home market."""
    home = settings.market_country
    code = country_code(pr.property.country if pr.property is not None else None, home)
    if code not in settings.supported_countries:
        code = home
    country = profile(code, home)
    sites = settings.online_price_sites if code == home else list(country.sites)
    return country, sites


def _out_of_stock(members: list[PurchaseRequest]) -> dict[str, list[str]]:
    """Item name (lower case) → stores where the product the agent would pick was out of stock."""
    out: dict[str, list[str]] = {}
    for m in members:
        for name, stores in ((m.gap_report or {}).get("out_of_stock") or {}).items():
            out.setdefault(name, [])
            out[name] += [x for x in stores if x not in out[name]]
    return out


def _flags(estimate: float, op: OnlinePrice | None, oos: bool) -> list[str]:
    flags = []
    f = price_flag(estimate, op.price if op else None)
    if f == "over_typical":
        flags.append("price_high")
    elif f == "no_online_price" and not oos:      # "out of stock" already says why nothing was found
        flags.append("no_online_price")
    if oos:
        flags.append("out_of_stock")
    return flags


def apply_flags(db: Session, pr: PurchaseRequest) -> None:
    """Write the price and stock warnings onto every line of the group, keeping flags set by other checks."""
    members = group_members(db, pr)
    best = _best_online(db, _gid(pr))
    oos = _out_of_stock(members)
    for m in members:
        for l in m.lines:
            keep = [f for f in (l.flags or []) if f not in COMPARE_FLAGS]
            l.flags = (keep + _flags(l.unit_price_estimate, best.get(l.name.lower()), l.name.lower() in oos)) or None


def _all_online(db: Session, group_id: str) -> dict[str, list[dict]]:
    """Every store's price per item, cheapest first."""
    out: dict[str, list[dict]] = {}
    for op in db.scalars(select(OnlinePrice).where(OnlinePrice.group_id == group_id).order_by(OnlinePrice.price)):
        out.setdefault(op.item_name.lower(), []).append(
            {"store": op.store, "title": op.title, "price": op.price, "url": op.url})
    return out


def _checked_at(db: Session, group_id: str):
    return db.scalar(select(OnlinePrice.checked_at).where(OnlinePrice.group_id == group_id)
                     .order_by(OnlinePrice.checked_at.desc()).limit(1))


def check_online(db: Session, pr: PurchaseRequest) -> dict:
    """AI searches the shopping sites for every item in the group and stores the prices found."""
    llm = get_llm()
    if not isinstance(llm, AnthropicClient):
        raise ProcurementError("Online price check needs the Anthropic AI key (LLM_PROVIDER=anthropic).")
    group_id = _gid(pr)
    country, sites = region(pr)
    currency = pr.currency or country.currency
    members = group_members(db, pr)
    items, seen = [], set()
    for m in members:
        for l in m.lines:
            if l.name.lower() in seen:
                continue
            seen.add(l.name.lower())
            item = {"name": l.name, "qty": l.qty, "unit": l.unit, "our_price_per_unit": l.unit_price_estimate}
            cat = l.finding.catalog_item if l.finding else None
            if cat is not None and cat.search_name:
                item["search_for"] = cat.search_name          # the brand / product the team wants
            items.append(item)
    if not items:
        raise ProcurementError("No items to check")
    user = (f"Sites: {', '.join(sites)}\nShip to: {country.name}\nCurrency: {currency}\nItems:\n"
            + json.dumps(items, ensure_ascii=False))
    try:
        result = llm.search_json(online_system(country.name, currency, sites), user, sites,
                                 max_uses=min(2 + 2 * len(items) * len(sites), 40))
    except Exception as exc:
        log.warning("online price check failed: %s", exc)
        raise ProcurementError(f"Online price check failed: {exc}") from exc

    names = {i["name"].lower(): i["name"] for i in items}
    db.execute(delete(OnlinePrice).where(OnlinePrice.group_id == group_id))
    now = datetime.now(timezone.utc)
    kept: dict[tuple[str, str], OnlinePrice] = {}
    oos: dict[str, list[str]] = {}
    for x in (result.get("items") or []):
        name = names.get(str(x.get("name", "")).strip().lower())
        if name and str(x.get("in_stock", True)).strip().lower() in ("false", "no", "0"):
            shop = _store_name(str(x.get("store") or ""), str(x.get("url") or ""))
            if shop not in oos.setdefault(name.lower(), []):
                oos[name.lower()].append(shop)
            continue
        try:
            price = float(x.get("price"))
        except (TypeError, ValueError):
            continue
        if not name or price <= 0:
            continue
        store = _store_name(str(x.get("store") or ""), str(x.get("url") or ""))
        prev = kept.get((name, store))
        if prev is not None and prev.price <= price:
            continue
        if prev is not None:
            db.expunge(prev)
        kept[(name, store)] = op = OnlinePrice(group_id=group_id, item_name=name, store=store,
                                               title=(str(x.get("title") or "")[:400] or None), price=price,
                                               url=(str(x.get("url") or "")[:1000] or None), checked_at=now)
        db.add(op)
    for m in members:                                   # remember where the product was out of stock
        report = dict(m.gap_report or {})
        report["out_of_stock"] = oos
        m.gap_report = report
    db.flush()
    apply_flags(db, pr)
    return plan(db, pr)


def ensure_online_checked(db: Session, members: list[PurchaseRequest]) -> str:
    """Check online prices unless done in the last day. Returns a note if it couldn't be done."""
    if not members:
        return ""
    group_id = _gid(members[0])
    last = _checked_at(db, group_id)
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if last is None or datetime.now(timezone.utc) - last > RECHECK_AFTER:
        try:
            check_online(db, members[0])
        except ProcurementError as e:
            return f"Online prices not checked ({e})"
    return ""


def online_matches(db: Session, members: list[PurchaseRequest]) -> tuple[dict, str]:
    """First-accept mode: items whose online price is the same as or below the catalog price, keyed by line."""
    if not members:
        return {}, ""
    note = ensure_online_checked(db, members)
    if note:
        note += "; everything goes to vendors."
    best = _best_online(db, _gid(members[0]))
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


def options(db: Session, members: list[PurchaseRequest]) -> dict[str, dict]:
    """Best-price mode: every offer for every item and the recommended choice.
    Recommended = cheapest offer at or below the catalog price (a vendor wins a tie with online);
    if every offer is above the catalog price, the cheapest one, flagged over_catalog."""
    best = _best_online(db, _gid(members[0])) if members else {}
    out: dict[str, dict] = {}
    for m in members:
        if m.buy_online:
            continue
        for l in m.lines:
            k = line_key(l)
            o = out.setdefault(k, {"key": k, "name": l.name, "qty": l.qty, "unit": l.unit,
                                   "estimate": l.unit_price_estimate, "vendors": {}, "online": None, "offers": []})
            if m.status == PRStatus.quote_review and l.available:
                o["vendors"][m.id] = l.unit_price_quoted
            state = ("price" if m.status == PRStatus.quote_review and l.available else
                     "cant" if l.available is False else
                     "waiting" if m.status in ACTIVE else "closed")
            o["offers"].append({"request_id": m.id, "vendor": m.vendor.name, "state": state,
                                "price": l.unit_price_quoted if state == "price" else None})
    for o in out.values():
        op = best.get(o["name"].lower())
        if op:
            o["online"] = {"op": op, "store": op.store, "title": op.title, "price": op.price, "url": op.url}
        cands = [(p, 0, str(mid)) for mid, p in o["vendors"].items()]
        if op:
            cands.append((op.price, 1, "online"))
        cands.sort()
        under = [c for c in cands if c[0] <= o["estimate"]]
        chosen = (under or cands or [None])[0]
        o["recommended"] = chosen[2] if chosen else None
        o["recommended_price"] = chosen[0] if chosen else None
        o["over_catalog"] = bool(chosen and not under)
    return out


def price_flag(typical: float, found: float | None) -> str | None:
    """Flag items that need a person to look: nothing found online, or well above our typical price."""
    if found is None:
        return "no_online_price"
    if typical > 0 and found > typical * (1 + settings.price_flag_pct / 100):
        return "over_typical"
    return None


def plan(db: Session, pr: PurchaseRequest) -> dict:
    members = group_members(db, pr)
    group_id = _gid(pr)
    best = _best_online(db, group_id)
    every = _all_online(db, group_id)
    oos_names = _out_of_stock(members)
    country, sites = region(pr)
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
        r["online_all"] = every.get(r["name"].lower(), [])
        r["cheaper_online"] = bool(op and op.price <= r["estimate"])
        r["flag"] = price_flag(r["estimate"], op.price if op else None)
        r["flags"] = _flags(r["estimate"], op, r["name"].lower() in oos_names)
        r["out_of_stock_at"] = oos_names.get(r["name"].lower(), [])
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
    vendor_members = [m for m in members if not m.buy_online]
    best_price = any((m.pricing or "") == "best_price" for m in vendor_members)
    deciding = best_price and any(m.status in (PRStatus.sent, PRStatus.approved, PRStatus.quote_review)
                                  for m in vendor_members)
    reply_by = max((m.reply_by for m in vendor_members if m.reply_by), default=None)
    decide_rows = []
    if deciding:
        for o in options(db, members).values():
            o = dict(o)
            if o["online"]:
                o["online"] = {k: v for k, v in o["online"].items() if k != "op"}
            o["online_all"] = every.get(o["name"].lower(), [])
            o["vendors"] = {str(k): v for k, v in o["vendors"].items()}
            decide_rows.append(o)
    if reply_by is not None and reply_by.tzinfo is None:
        reply_by = reply_by.replace(tzinfo=timezone.utc)
    replied_all = not any(m.status in ACTIVE for m in vendor_members)
    return {
        "mode": "best_price" if best_price else "first_accept",
        "deciding": deciding,
        "reply_by": reply_by.isoformat() if reply_by else None,
        "ready": deciding and (replied_all or (reply_by is not None and reply_by <= datetime.now(timezone.utc))),
        "offers": decide_rows,
        "vendor_columns": [{"request_id": m.id, "vendor": m.vendor.name, "status": m.status.value}
                           for m in vendor_members],
        "group_id": group_id, "currency": pr.currency, "estimate_total": round(estimate_total, 2),
        "country": country.code, "sites": sites,
        "online_checked_at": last.isoformat() if last else None, "online_saving": round(online_saving, 2),
        "rows": out_rows, "vendors": vendors,
        "waiting_for": [v["vendor"] for v in vendors if v["status"] in ("sent", "approved") and not v["buy_online"] and v["open"]],
    }


comparison = plan   # older name
