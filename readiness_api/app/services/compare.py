
"""
Buying plan for a group of requests: each item at its catalog price, the best price found
online (Amazon, Walmart, IKEA, Flipkart, …), and where it's being bought.

The shops searched and the currency follow the property's country (see app/marketplaces.py
and SUPPORTED_COUNTRIES). Each ordered line also gets warning flags:
price_high, no_online_price, out_of_stock.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import delete, inspect as sa_inspect, select
from sqlalchemy.orm import Session

from ..config import settings
from ..llm import AnthropicClient, get_llm
from ..marketplaces import STORE_LABELS, Country, country_code, profile, store_label
from ..models import Channel, OnlinePrice, PRStatus, PurchaseRequest
from .procurement import CLOSED, ProcurementError, group_members, line_key

log = logging.getLogger(__name__)


def online_system(country: str = "Canada", currency: str = "CAD", sites: list[str] | None = None) -> str:
    """Instructions for the price search, for one country, currency and list of shops."""
    first = sites or ["walmart.ca", "amazon.ca"]
    example = (
        f'(for example "steam iron site:{first[0]}"'
        + (f', then the same on {first[1]})' if len(first) > 1 else ")")
    )
    return f"""You check current online prices in {country} ({currency}) for a short-term-rental company.
Check EVERY site you're given, one by one: run a separate search on each site for each item
{example}. Don't stop after the first site, even when its price looks good. On each site find
the cheapest suitable new product (a reasonable everyday version, not luxury, not a bulk pack
unless the quantity needs it).
Return exactly one valid JSON object and nothing else (no markdown, no explanation):
{{"items": [{{"name": "<item name exactly as given>", "store": "<store name, e.g. Amazon|Walmart|IKEA|Flipkart|…>",
"title": "<product title>", "price": <price for ONE unit in {currency}, number>, "url": "<direct product page URL>", "in_stock": true}}]}}
If no suitable product was found on any site, return {{"items": []}}. Never invent a price, URL, availability, or product. Use the exact input item name in every result.
When an item has "search_for", search for exactly that product (that brand and model) and pick it,
or the closest listing of the same brand and size; "name" stays the item name as given.
Only include prices you actually saw, for products that ship to {country}. When the product you would
pick is out of stock, return its entry with "in_stock": false and leave the price out.
If an item isn't on a site, leave that entry out."""


ONLINE_SYSTEM = online_system()
COMPARE_FLAGS = ("price_high", "no_online_price", "out_of_stock")
RECHECK_AFTER = timedelta(hours=24)
ACTIVE = (PRStatus.sent, PRStatus.approved)


def _gid(pr: PurchaseRequest) -> str:
    return pr.group_id or f"pr-{pr.id}"


def _best_online(db: Session, group_id: str) -> dict[str, OnlinePrice]:
    best: dict[str, OnlinePrice] = {}
    for op in db.scalars(
        select(OnlinePrice).where(OnlinePrice.group_id == group_id)
    ):
        cur = best.get(op.item_name.lower())
        if cur is None or op.price < cur.price:
            best[op.item_name.lower()] = op
    return best


def _store_name(store: str, url: str) -> str:
    """Name the store from its URL when possible."""
    return store_label(store, url)


def region(pr: PurchaseRequest) -> tuple[Country, list[str]]:
    """Return the country and marketplace sites for a request's property."""
    home = settings.market_country
    code = country_code(
        pr.property.country if pr.property is not None else None,
        home,
    )
    if code not in settings.supported_countries:
        code = home

    country = profile(code, home)
    sites = settings.online_price_sites if code == home else list(country.sites)
    return country, sites


def _out_of_stock(members: list[PurchaseRequest]) -> dict[str, list[str]]:
    """Item name (lower case) -> stores where the product was out of stock."""
    out: dict[str, list[str]] = {}

    for m in members:
        for name, stores in ((m.gap_report or {}).get("out_of_stock") or {}).items():
            out.setdefault(name, [])
            out[name] += [x for x in stores if x not in out[name]]

    return out


def _flags(estimate: float, op: OnlinePrice | None, oos: bool) -> list[str]:
    flags = []
    flag = price_flag(estimate, op.price if op else None)

    if flag == "over_typical":
        flags.append("price_high")
    elif flag == "no_online_price" and not oos:
        flags.append("no_online_price")

    if oos:
        flags.append("out_of_stock")

    return flags


def apply_flags(db: Session, pr: PurchaseRequest) -> None:
    """Update price and stock warnings while preserving other flags."""
    members = group_members(db, pr)
    best = _best_online(db, _gid(pr))
    oos = _out_of_stock(members)

    for m in members:
        for line in m.lines:
            keep = [
                flag for flag in (line.flags or [])
                if flag not in COMPARE_FLAGS
            ]
            line.flags = (
                keep + _flags(
                    line.unit_price_estimate,
                    best.get(line.name.lower()),
                    line.name.lower() in oos,
                )
            ) or None


def _all_online(db: Session, group_id: str) -> dict[str, list[dict]]:
    """Return every marketplace price for each item, cheapest first."""
    out: dict[str, list[dict]] = {}

    for op in db.scalars(
        select(OnlinePrice)
        .where(OnlinePrice.group_id == group_id)
        .order_by(OnlinePrice.price)
    ):
        out.setdefault(op.item_name.lower(), []).append({
            "store": op.store,
            "title": op.title,
            "price": op.price,
            "url": op.url,
        })

    return out


def _checked_at(db: Session, group_id: str):
    return db.scalar(
        select(OnlinePrice.checked_at)
        .where(OnlinePrice.group_id == group_id)
        .order_by(OnlinePrice.checked_at.desc())
        .limit(1)
    )


def _allowed_shop_url(value: object, sites: list[str]) -> str | None:
    """Return a normalized HTTP(S) product URL only when it belongs to a searched shop."""
    raw = str(value or "").strip()
    if not raw or len(raw) > 2000:
        return None
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not host:
        return None
    if parsed.username or parsed.password:
        return None
    allowed = any(
        host == domain.lower().strip().rstrip(".")
        or host.endswith("." + domain.lower().strip().rstrip("."))
        for domain in sites
        if domain and "/" not in domain
    )
    return raw if allowed else None


def _positive_price(value: object) -> float | None:
    """Accept numeric prices or simple currency-formatted strings; reject junk/NaN/inf."""
    try:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip().replace(",", "")
            cleaned = re.sub(r"[^0-9.\-]", "", cleaned)
            if not cleaned or cleaned.count(".") > 1:
                return None
            value = cleaned
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def _validated_online_items(
    result: object, items: list[dict], sites: list[str]
) -> tuple[list[dict], dict[str, list[str]]]:
    """Validate the model's response before replacing previously saved prices."""
    if not isinstance(result, dict) or "items" not in result:
        raise ProcurementError("The online price search returned an unexpected response. Please retry.")
    raw_items = result.get("items")
    if not isinstance(raw_items, list):
        raise ProcurementError("The online price search returned an invalid items list. Please retry.")

    names = {str(item["name"]).strip().casefold(): str(item["name"]) for item in items}
    accepted: list[dict] = []
    out_of_stock: dict[str, list[str]] = {}
    for candidate in raw_items:
        if not isinstance(candidate, dict):
            continue
        name = names.get(str(candidate.get("name", "")).strip().casefold())
        product_url = _allowed_shop_url(candidate.get("url"), sites)
        if not name or not product_url:
            continue

        shop = _store_name(str(candidate.get("store") or ""), product_url)
        stock_value = str(candidate.get("in_stock", True)).strip().casefold()
        if stock_value in ("false", "no", "0", "out of stock", "unavailable"):
            shops = out_of_stock.setdefault(name.casefold(), [])
            if shop not in shops:
                shops.append(shop)
            continue

        price = _positive_price(candidate.get("price"))
        if price is None:
            continue
        accepted.append({
            "name": name,
            "store": shop,
            "title": str(candidate.get("title") or "")[:400] or None,
            "price": price,
            "url": product_url[:1000],
        })

    if raw_items and not accepted and not out_of_stock:
        raise ProcurementError(
            "The online search returned listings, but none had a verifiable product name, "
            "price and marketplace URL. Previous saved prices were kept; please retry."
        )
    return accepted, out_of_stock


def check_online(db: Session, pr: PurchaseRequest) -> dict:
    """Search shopping sites for every item and store the prices found."""
    llm = get_llm()

    if not isinstance(llm, AnthropicClient):
        raise ProcurementError(
            "Online price check needs the Anthropic AI key (LLM_PROVIDER=anthropic)."
        )

    group_id = _gid(pr)
    country, sites = region(pr)
    currency = pr.currency or country.currency
    members = group_members(db, pr)

    items = []
    seen = set()

    for m in members:
        for line in m.lines:
            if line.name.lower() in seen:
                continue

            seen.add(line.name.lower())

            item = {
                "name": line.name,
                "qty": line.qty,
                "unit": line.unit,
                "our_price_per_unit": line.unit_price_estimate,
            }

            cat = line.finding.catalog_item if line.finding else None
            if cat is not None and cat.search_name:
                item["search_for"] = cat.search_name

            items.append(item)

    if not items:
        raise ProcurementError("No items to check")

    def run_search_batch(batch: list[dict], batch_sites: list[str]) -> tuple[list[dict], dict[str, list[str]], set[str]]:
        """Search a small batch; recursively narrow scope if Claude truncates."""
        user = (
            f"Sites: {', '.join(batch_sites)}\n"
            f"Ship to: {country.name}\n"
            f"Currency: {currency}\n"
            f"Items:\n"
            + json.dumps(batch, ensure_ascii=False)
        )
        try:
            result = llm.search_json(
                online_system(country.name, currency, batch_sites),
                user,
                batch_sites,
                max_uses=min(2 * len(batch) * len(batch_sites), 12),
                location_country=country.code,
            )
            found, stock = _validated_online_items(result, batch, batch_sites)
            return found, stock, {str(item["name"]).casefold() for item in batch}
        except Exception as exc:
            message = str(exc).casefold()
            truncated = "truncat" in message or "max_tokens" in message or "output was too large" in message
            if not truncated:
                raise
            # First reduce the number of products. If one product still exceeds
            # the response budget, search one marketplace at a time.
            if len(batch) > 1:
                midpoint = max(1, len(batch) // 2)
                parts = []
                for smaller_batch in (batch[:midpoint], batch[midpoint:]):
                    try:
                        parts.append(run_search_batch(smaller_batch, batch_sites))
                    except Exception as child_exc:
                        failures.append(
                            f"{', '.join(str(item['name']) for item in smaller_batch)}: {child_exc}"
                        )
                if not parts:
                    raise
                return (
                    [item for part in parts for item in part[0]],
                    _merge_stock(*(part[1] for part in parts)),
                    set().union(*(part[2] for part in parts)),
                )
            if len(batch_sites) > 1:
                combined_items: list[dict] = []
                combined_stock: dict[str, list[str]] = {}
                completed: set[str] = set()
                site_failures = []
                for site in batch_sites:
                    try:
                        found, stock, done = run_search_batch(batch, [site])
                        combined_items.extend(found)
                        combined_stock = _merge_stock(combined_stock, stock)
                        completed |= done
                    except Exception as site_exc:
                        site_failures.append(f"{site}: {site_exc}")
                if site_failures:
                    failures.extend(
                        f"{item['name']} ({detail})" for item in batch for detail in site_failures
                    )
                    # Do not delete prior prices unless every requested site was checked.
                    completed.clear()
                if not combined_items and not completed and len(site_failures) == len(batch_sites):
                    raise ValueError("; ".join(site_failures))
                return combined_items, combined_stock, completed
            # A single product on a single site is already the smallest safe
            # unit; propagate its real failure instead of looping indefinitely.
            raise

    def _merge_stock(*values: dict[str, list[str]]) -> dict[str, list[str]]:
        merged: dict[str, list[str]] = {}
        for value in values:
            for name, stores in value.items():
                target = merged.setdefault(name, [])
                target.extend(store for store in stores if store not in target)
        return merged

    validated_items: list[dict] = []
    oos: dict[str, list[str]] = {}
    fully_checked: set[str] = set()
    failures: list[str] = []
    # Start with at most two products per AI request. Larger plans therefore
    # cannot create one oversized all-products response.
    for offset in range(0, len(items), 2):
        batch = items[offset:offset + 2]
        try:
            found, stock, checked = run_search_batch(batch, sites)
            validated_items.extend(found)
            oos = _merge_stock(oos, stock)
            fully_checked |= checked
        except Exception as exc:
            names_in_batch = ", ".join(str(item["name"]) for item in batch)
            failures.append(f"{names_in_batch}: {exc}")
            log.warning("online price batch failed for %s: %s", names_in_batch, exc)

    if not fully_checked:
        detail = failures[0] if failures else "No marketplace search completed."
        raise ProcurementError(f"Online price check failed. No products were checked successfully. {detail}")

    # Replace only products whose complete marketplace search succeeded. Keep
    # previous prices for products whose search failed, and merge new results.
    db.execute(
        delete(OnlinePrice).where(
            OnlinePrice.group_id == group_id,
            OnlinePrice.item_name.in_([item["name"] for item in items if item["name"].casefold() in fully_checked]),
        )
    )

    now = datetime.now(timezone.utc)
    kept: dict[tuple[str, str], OnlinePrice] = {}

    # Existing rows for failed batches are retained; only add a new result when
    # it improves the saved price for that same item/store.
    for old in db.scalars(select(OnlinePrice).where(OnlinePrice.group_id == group_id)):
        key = (old.item_name.casefold(), old.store.casefold())
        kept[key] = old

    for item in validated_items:
        name = item["name"]
        store = item["store"]
        price = item["price"]

        key = (name.casefold(), store.casefold())
        prev = kept.get(key)
        if prev is not None and prev.price <= price:
            continue

        if prev is not None:
            if sa_inspect(prev).persistent:
                db.delete(prev)
            else:
                db.expunge(prev)

        op = OnlinePrice(
            group_id=group_id,
            item_name=name,
            store=store,
            title=item["title"],
            price=price,
            url=item["url"],
            checked_at=now,
        )

        kept[key] = op
        db.add(op)

    for m in members:
        report = dict(m.gap_report or {})
        report["out_of_stock"] = oos
        m.gap_report = report

    db.flush()
    apply_flags(db, pr)

    result_plan = plan(db, pr)
    if failures:
        result_plan["online_price_warning"] = (
            "Some products could not be checked; their previous saved prices were kept. "
            + " | ".join(failures[:4])
        )
    return result_plan


def ensure_online_checked(db: Session, members: list[PurchaseRequest]) -> str:
    """Run a fresh marketplace search for this approval attempt.

    Approval must not silently reuse yesterday's prices. If the live search
    fails, return an error note and let the caller avoid using stale results.
    """
    if not members:
        return ""

    try:
        check_online(db, members[0])
    except ProcurementError as exc:
        log.warning("fresh online price check unavailable: %s", exc)
        return f"Online prices not checked ({exc})"

    return ""


def online_matches(db: Session, members: list[PurchaseRequest]) -> tuple[dict, str]:
    """First-accept mode: use only prices from the fresh approval check."""
    if not members:
        return {}, ""

    note = ensure_online_checked(db, members)

    if note:
        # Do not fall back to stale OnlinePrice rows when a fresh search fails.
        return {}, note + "; everything goes to vendors."

    best = _best_online(db, _gid(members[0]))
    matches = {}

    for m in members:
        for line in m.lines:
            op = best.get(line.name.lower())
            if op and op.price <= line.unit_price_estimate:
                matches[line_key(line)] = op

    if not note:
        note = (
            f"{len(matches)} item(s) same or cheaper online; "
            "the rest sent at catalog price"
            if matches
            else "Nothing cheaper online; sent at catalog price"
        )

    return matches, note


def options(db: Session, members: list[PurchaseRequest]) -> dict[str, dict]:
    """
    Expose available vendors and every online marketplace for each item.

    Vendor choices use the catalog price so the team can choose a vendor
    without waiting for a quote.
    """
    if not members:
        return {}

    group_id = _gid(members[0])
    best = _best_online(db, group_id)
    every = _all_online(db, group_id)

    out: dict[str, dict] = {}

    for m in members:
        if m.buy_online or m.status in CLOSED:
            continue

        for line in m.lines:
            key = line_key(line)

            option = out.setdefault(key, {
                "key": key,
                "name": line.name,
                "qty": line.qty,
                "unit": line.unit,
                "estimate": line.unit_price_estimate,
                "vendors": {},
                "online": None,
                "online_all": [],
                "offers": [],
            })

            if m.channel != Channel.online_store and line.available is not False:
                # Compare a vendor's submitted quote after they have replied.
                # Vendors that have not replied remain at the catalog estimate.
                vendor_price = line.unit_price_estimate
                if line.available is True and line.unit_price_quoted is not None:
                    vendor_price = line.unit_price_quoted

                option["vendors"][str(m.id)] = vendor_price

            if m.channel == Channel.online_store:
                continue

            if line.available is False:
                state = "cant"
            elif m.status == PRStatus.quote_review and line.available:
                state = "price"
            elif m.status in ACTIVE:
                state = "waiting"
            else:
                state = "available"

            option["offers"].append({
                "request_id": m.id,
                "vendor": m.vendor.name,
                "state": state,
                "price": (
                    vendor_price
                    if state != "cant"
                    else None
                ),
            })

    for option in out.values():
        op = best.get(option["name"].lower())

        if op:
            option["online"] = {
                "store": op.store,
                "title": op.title,
                "price": op.price,
                "url": op.url,
            }

        option["online_all"] = every.get(
            option["name"].lower(), []
        )

        candidates = [
            (price, 0, str(vendor_id))
            for vendor_id, price in option["vendors"].items()
        ]

        if op:
            candidates.append((op.price, 1, "online"))

        candidates.sort()

        under_catalog = [
            candidate for candidate in candidates
            if candidate[0] <= option["estimate"]
        ]

        chosen = (
            under_catalog or candidates or [None]
        )[0]

        option["recommended"] = chosen[2] if chosen else None
        option["recommended_price"] = chosen[0] if chosen else None
        option["over_catalog"] = bool(
            chosen and not under_catalog
        )

    return out


def price_flag(typical: float, found: float | None) -> str | None:
    """Flag items with no online price or a price well above typical."""
    if found is None:
        return "no_online_price"

    if (
        typical > 0
        and found > typical * (1 + settings.price_flag_pct / 100)
    ):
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
        for line in m.lines:
            row = rows.setdefault(line_key(line), {
                "name": line.name,
                "qty": line.qty,
                "unit": line.unit,
                "estimate": line.unit_price_estimate,
                "source": None,
                "price": None,
                "state": "draft",
                "buy_url": None,
                "declined_by": [],
            })

            if m.status in CLOSED and not (
                line.available is False
                and line.note == "Can't supply"
            ):
                continue

            if m.buy_online:
                row.update(
                    source=f"{line.buy_store or 'Online'} (online)",
                    price=line.unit_price_quoted,
                    buy_url=line.buy_url,
                    state=(
                        "bought"
                        if m.status not in (PRStatus.approved,)
                        else "to_buy"
                    ),
                )

            elif line.available is True:
                row.update(
                    source=m.vendor.name,
                    price=line.unit_price_quoted or line.unit_price_estimate,
                    state=(
                        "accepted"
                        if m.status == PRStatus.quote_review
                        else "ordered"
                    ),
                )

            elif line.available is False and line.note == "Can't supply":
                row["declined_by"].append(m.vendor.name)

            elif (
                line.available is None
                and m.status in ACTIVE
                and row["state"] not in (
                    "ordered", "accepted", "bought", "to_buy"
                )
            ):
                row["state"] = "waiting"

    out_rows = []

    for row in rows.values():
        op = best.get(row["name"].lower())

        row["online"] = (
            {
                "store": op.store,
                "title": op.title,
                "price": op.price,
                "url": op.url,
            }
            if op else None
        )

        row["online_all"] = every.get(row["name"].lower(), [])
        row["cheaper_online"] = bool(
            op and op.price <= row["estimate"]
        )
        row["flag"] = price_flag(
            row["estimate"],
            op.price if op else None,
        )
        row["flags"] = _flags(
            row["estimate"],
            op,
            row["name"].lower() in oos_names,
        )
        row["out_of_stock_at"] = oos_names.get(
            row["name"].lower(), []
        )

        if row["state"] == "draft" and any(
            m.status not in (PRStatus.pending_approval,)
            for m in members
        ):
            row["state"] = "not_sourced"

        out_rows.append(row)

    vendors = [{
        "request_id": m.id,
        "number": m.number,
        "vendor": m.vendor.name,
        "status": m.status.value,
        "buy_online": m.buy_online,
        "accepted": [
            line.name for line in m.lines
            if line.available is True and not m.buy_online
        ],
        "declined": [
            line.name for line in m.lines
            if line.available is False and line.note == "Can't supply"
        ],
        "open": [
            line.name for line in m.lines
            if line.available is None
        ],
    } for m in members]

    estimate_total = sum(
        row["qty"] * row["estimate"]
        for row in out_rows
    )

    online_saving = sum(
        row["qty"] * (row["estimate"] - row["price"])
        for row in out_rows
        if (
            row["source"]
            and row["source"].endswith("(online)")
            and row["price"] is not None
        )
    )

    last = _checked_at(db, group_id)

    vendor_members = [
        m for m in members if not m.buy_online
    ]

    best_price = any(
        (m.pricing or "") == "best_price"
        for m in vendor_members
    )

    has_pending_drafts = any(
        m.status == PRStatus.pending_approval
        for m in vendor_members
    )

    deciding = bool(vendor_members) and (
        has_pending_drafts
        or (
            best_price
            and any(
                m.status in (
                    PRStatus.sent,
                    PRStatus.approved,
                    PRStatus.quote_review,
                )
                for m in vendor_members
            )
        )
    )

    reply_by = max(
        (m.reply_by for m in vendor_members if m.reply_by),
        default=None,
    )

    decide_rows = []

    if deciding:
        for option in options(db, members).values():
            option = dict(option)

            if option["online"]:
                option["online"] = {
                    key: value
                    for key, value in option["online"].items()
                    if key != "op"
                }

            option["online_all"] = every.get(
                option["name"].lower(), []
            )

            option["vendors"] = {
                str(key): value
                for key, value in option["vendors"].items()
            }

            decide_rows.append(option)

    if reply_by is not None and reply_by.tzinfo is None:
        reply_by = reply_by.replace(tzinfo=timezone.utc)

    replied_all = not any(
        m.status in ACTIVE
        for m in vendor_members
    )

    manual_online_only = bool(vendor_members) and not any(
        m.channel != Channel.online_store for m in vendor_members
    )

    ready = deciding and (
        has_pending_drafts
        or replied_all
        or manual_online_only
        or (
            reply_by is not None
            and reply_by <= datetime.now(timezone.utc)
        )
    )

    return {
        "mode": "best_price" if best_price else "first_accept",
        "deciding": deciding,
        "reply_by": reply_by.isoformat() if reply_by else None,
        "ready": ready,
        "offers": decide_rows,
        "vendor_columns": [
            {
                "request_id": m.id,
                "vendor": m.vendor.name,
                "status": m.status.value,
            }
            for m in vendor_members
            if m.channel != Channel.online_store
        ],
        "group_id": group_id,
        "currency": pr.currency,
        "estimate_total": round(estimate_total, 2),
        "country": country.code,
        "sites": sites,
        "online_checked_at": last.isoformat() if last else None,
        "online_saving": round(online_saving, 2),
        "rows": out_rows,
        "vendors": vendors,
        "waiting_for": [
            vendor["vendor"]
            for vendor in vendors
            if (
                vendor["status"] in ("sent", "approved")
                and not vendor["buy_online"]
                and vendor["open"]
            )
        ],
    }


comparison = plan
