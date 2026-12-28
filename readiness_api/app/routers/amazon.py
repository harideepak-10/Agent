from __future__ import annotations

import asyncio
import math
import time
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..deps import get_pr, anyone, staff
from ..models import PRStatus, PurchaseRequest, Role, User
from ..services.amazon_discovery import discover, build_cart_url, _amazon_url
from ..services.amazon_browser import add_approved_items_to_cart, AmazonBrowserError
from ..services import amazon_cart_jobs
from ..config import settings

router = APIRouter(tags=["Amazon purchasing"], dependencies=[Depends(anyone)])


def _amazon_domain(pr: PurchaseRequest) -> str:
    """Temporarily route all Amazon product searches and cart handoffs to India.

    This is intentionally independent of the property's country while the project is
    being tested with an Amazon India account. Other marketplace and property-country
    behavior remains unchanged.
    """
    return "amazon.in"


class SearchIn(BaseModel):
    item_name: str = Field(min_length=2, max_length=200)
    search_for: str | None = Field(default=None, max_length=200)

class CartItem(BaseModel):
    item_name: str = Field(min_length=2, max_length=200)
    asin: str = Field(min_length=10, max_length=10, pattern=r"^[A-Za-z0-9]{10}$")
    product_url: str
    quantity: int = Field(default=1, ge=1, le=50)

class CartIn(BaseModel):
    items: list[CartItem] = Field(min_length=1, max_length=30)


def _approved_online_request(pr: PurchaseRequest) -> PurchaseRequest:
    """Validate the specific online request, not unrelated vendor siblings."""
    if not pr.buy_online:
        raise HTTPException(422, "Amazon search and cart handoff are only available for online purchase requests.")
    if pr.status != PRStatus.approved:
        raise HTTPException(409, "This online purchase request must be approved before Amazon search or cart handoff.")
    if not pr.lines:
        raise HTTPException(409, "This approved online purchase request has no products.")
    return pr

@router.post("/purchase-requests/{request_id}/amazon/search", dependencies=[Depends(staff)])
def search_amazon(body: SearchIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db)):
    _approved_online_request(pr)
    try:
        return discover(body.item_name, body.search_for, _amazon_domain(pr))
    except Exception as exc:
        raise HTTPException(502, f"Amazon product search failed: {exc}") from exc

@router.post("/purchase-requests/{request_id}/amazon/cart-link", dependencies=[Depends(staff)])
async def amazon_cart_link(body: CartIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db)):
    """Add admin-selected, approved Amazon products through Browserless and verify the cart.

    The historical route name is retained for frontend compatibility, but it no longer
    generates an Amazon add-to-cart URL. Success is reported only after the saved
    authenticated Browserless session sees the requested ASINs and quantities in cart.
    """
    _approved_online_request(pr)
    amazon_domain = _amazon_domain(pr)
    allowed_names = {
        line.name.strip().casefold()
        for line in pr.lines
        if "amazon" in str(line.buy_store or "").casefold()
        or (urlparse(str(line.buy_url or "")).hostname or "") in (amazon_domain, f"www.{amazon_domain}")
    }
    selected = []
    for item in body.items:
        if item.item_name.strip().casefold() not in allowed_names:
            raise HTTPException(422, f"{item.item_name} is not part of this approved buying plan.")
        parsed = urlparse(item.product_url)
        if parsed.scheme != "https" or parsed.hostname not in (amazon_domain, f"www.{amazon_domain}"):
            raise HTTPException(422, f"Only verified {amazon_domain} product URLs are allowed.")
        if f"/dp/{item.asin.upper()}" not in parsed.path and f"/gp/product/{item.asin.upper()}" not in parsed.path:
            raise HTTPException(422, "The product URL does not match the supplied ASIN.")
        selected.append({
            "item_name": item.item_name,
            "asin": item.asin.upper(),
            "product_url": f"https://www.{amazon_domain}/dp/{item.asin.upper()}",
            "quantity": item.quantity,
        })

    try:
        result = await add_approved_items_to_cart(selected, amazon_domain)
    except AmazonBrowserError as exc:
        raise HTTPException(502, str(exc)) from exc
    return result


def _strict_cart_selection(pr: PurchaseRequest, items: list[dict], *, require_approved_listing: bool = False) -> list[dict]:
    """Re-check approved quantities and exact product URLs, including after manual login."""
    _approved_online_request(pr)
    lines = {}
    for line in pr.lines:
        if "amazon" in str(line.buy_store or "").casefold() or (urlparse(str(line.buy_url or "")).hostname or "") in ("amazon.in", "www.amazon.in"):
            key = line.name.strip().casefold()
            lines.setdefault(key, []).append(line)
    selected, seen_names, seen_asins = [], set(), set()
    for item in items:
        key = str(item["item_name"]).strip().casefold()
        asin = str(item["asin"]).upper()
        if key in seen_names or asin in seen_asins:
            raise HTTPException(422, "Each approved item and Amazon listing can be selected only once.")
        matching = lines.get(key, [])
        if len(matching) != 1:
            raise HTTPException(422, "Selected item does not identify a unique approved Amazon line.")
        approved_qty = float(matching[0].qty or 0)
        if not math.isfinite(approved_qty) or approved_qty < 1 or not approved_qty.is_integer() or approved_qty != int(item["quantity"]):
            raise HTTPException(422, "The selected quantity no longer matches the approved whole-unit quantity.")
        product_asin, canonical_url = _amazon_url(str(item["product_url"]))
        if product_asin != asin or not canonical_url:
            raise HTTPException(422, "Only matching Amazon.in product URLs are allowed.")
        navigation_url = canonical_url
        if require_approved_listing:
            if getattr(matching[0], "available", None) is False:
                raise HTTPException(422, f"{matching[0].name}: this item is unavailable. Choose another marketplace.")
            approved_url = str(matching[0].buy_url or "")
            approved_asin, approved_canonical = _amazon_url(approved_url)
            if approved_asin != asin:
                raise HTTPException(422, f"{matching[0].name}: the selected listing does not match the approved Amazon.in price-comparison URL. Review the buying plan.")
            # Legacy clients may identify the same product by its canonical link.
            # Always navigate the saved comparison link, never client-supplied
            # alternative seller/variant parameters or a newly searched product.
            if str(item["product_url"]) not in (approved_url, approved_canonical):
                raise HTTPException(422, f"{matching[0].name}: the URL differs from the approved marketplace listing. Refresh the buying plan.")
            navigation_url = approved_url
        seen_names.add(key)
        seen_asins.add(asin)
        selected.append({"item_name": matching[0].name, "asin": asin,
                         "product_url": navigation_url, "quantity": int(approved_qty)})
    return selected


@router.post("/purchase-requests/{request_id}/amazon/local-cart-plan", dependencies=[Depends(staff)])
def local_amazon_cart_plan(body: CartIn, response: Response, pr: PurchaseRequest = Depends(get_pr)):
    """Return only a short-lived, approved shopping list. No Amazon or Browserless call."""
    if settings.purchasing_market_override == "IN" and pr.currency != "INR":
        raise HTTPException(409, "Search fresh India prices and confirm the INR plan before preparing the Chrome cart.")
    selected = _strict_cart_selection(pr, [item.model_dump() for item in body.items], require_approved_listing=True)
    response.headers["Cache-Control"] = "no-store"
    return {"version": 1, "request_id": pr.id, "expires_at": int(time.time()) + 600, "items": selected}


def _can_recover_amazon(user: User) -> bool:
    # A Live URL exposes the remote purchasing account itself, not just cart
    # results. Restrict it to the designated admin, never to managers/API keys.
    permitted_email = settings.browserless_live_login_email.strip().casefold()
    return bool(permitted_email and user.id and user.role == Role.admin and user.email.strip().casefold() == permitted_email)


@router.post("/purchase-requests/{request_id}/amazon/cart-session")
async def start_amazon_cart_session(body: CartIn, response: Response,
                                    pr: PurchaseRequest = Depends(get_pr), user: User = Depends(staff)):
    selected = _strict_cart_selection(pr, [item.model_dump() for item in body.items])
    owner, request_id = user.id, pr.id
    allow_handoff = _can_recover_amazon(user)

    def revalidate():
        # No request-scoped ORM session is retained by the background job.
        with SessionLocal() as db:
            fresh_user = db.get(User, owner) if owner else None
            if owner and (not fresh_user or not fresh_user.active or fresh_user.role not in (Role.admin, Role.manager)):
                raise AmazonBrowserError("Your account no longer has purchasing access. No cart action was attempted.")
            if allow_handoff and (not fresh_user or not _can_recover_amazon(fresh_user)):
                raise AmazonBrowserError("Manual Amazon session permission changed. No cart action was attempted.")
            fresh_pr = db.get(PurchaseRequest, request_id)
            if not fresh_pr:
                raise AmazonBrowserError("The purchase request no longer exists. No cart action was attempted.")
            try:
                _strict_cart_selection(fresh_pr, selected)
            except HTTPException:
                raise AmazonBrowserError("The approved buying plan changed during cart preparation. Review it and try again.") from None

    async def before_mutation():
        await asyncio.to_thread(revalidate)

    try:
        job = amazon_cart_jobs.start(owner, request_id, selected, allow_handoff=allow_handoff, before_mutation=before_mutation)
    except AmazonBrowserError as exc:
        raise HTTPException(409, str(exc)) from None
    response.headers["Cache-Control"] = "no-store"
    data = job.public()
    if data["live_url"] and not allow_handoff:
        data["live_url"] = None
        data["message"] = "Only the designated purchasing administrator may open the private Amazon sign-in session."
    return data


@router.get("/purchase-requests/{request_id}/amazon/cart-session/{job_id}")
async def amazon_cart_session_status(request_id: int, job_id: str, response: Response, user: User = Depends(staff)):
    job = amazon_cart_jobs.lookup(job_id, user.id, request_id)
    if not job:
        raise HTTPException(404, "This cart session expired or is unavailable. Review the cart before retrying.")
    response.headers["Cache-Control"] = "no-store"
    data = job.public()
    if data["live_url"] and not _can_recover_amazon(user):
        data["live_url"] = None
        data["message"] = "Only the designated purchasing administrator may open the private Amazon sign-in session."
    return data


@router.post("/purchase-requests/{request_id}/amazon/cart-session/{job_id}/cancel")
async def cancel_amazon_cart_session(request_id: int, job_id: str, response: Response, user: User = Depends(staff)):
    job = amazon_cart_jobs.lookup(job_id, user.id, request_id)
    if not job:
        raise HTTPException(404, "Cart session not found.")
    try:
        amazon_cart_jobs.cancel(job)
    except AmazonBrowserError as exc:
        raise HTTPException(409, str(exc)) from None
    response.headers["Cache-Control"] = "no-store"
    return job.public()


@router.post("/purchase-requests/{request_id}/amazon/prepare-cart", dependencies=[Depends(staff)])
async def prepare_amazon_cart(pr: PurchaseRequest = Depends(get_pr)):
    """Discover approved Amazon lines, add them with the saved profile, and verify the cart.

    This action stops before checkout/payment. Non-Amazon marketplace lines are returned
    separately and are never sent to Amazon.
    """
    _approved_online_request(pr)
    amazon_domain = _amazon_domain(pr)
    amazon_lines = []
    other_marketplace_lines = []
    for line in pr.lines:
        store = str(line.buy_store or "").strip().casefold()
        host = urlparse(str(line.buy_url or "")).hostname or ""
        if "amazon" in store or host in (amazon_domain, f"www.{amazon_domain}"):
            amazon_lines.append(line)
        else:
            other_marketplace_lines.append({
                "item_name": line.name,
                "store": line.buy_store,
                "product_url": line.buy_url,
                "quantity": max(1, int(round(line.qty or 1))),
            })

    if not amazon_lines:
        return {
            "status": "NO_AMAZON_ITEMS", "marketplace": amazon_domain,
            "cart_url": None, "selected_items": [], "manual_items": other_marketplace_lines,
            "message": "No products in this plan were assigned to Amazon. Other marketplace products were not sent to Amazon.",
        }

    selected = []
    unresolved = []
    for line in amazon_lines:
        try:
            result = discover(line.name, amazon_domain=amazon_domain)
        except Exception as exc:
            raise HTTPException(502, f"Amazon search failed for {line.name}: {exc}") from exc
        products = result.get("products") or []
        if not products:
            unresolved.append(line.name)
            continue
        product = products[0]
        selected.append({
            "item_name": line.name,
            "asin": product["asin"],
            "product_url": product["url"],
            "quantity": max(1, int(round(line.qty or 1))),
            "title": product.get("title"),
            "price": product.get("price"),
            "confidence": product.get("confidence"),
            "match_reason": product.get("match_reason"),
        })
    if unresolved:
        raise HTTPException(
            422,
            "No sufficiently verified Amazon match was found for: " + ", ".join(unresolved)
            + ". No products were added; review the matches manually.",
        )

    try:
        result = await add_approved_items_to_cart(selected, amazon_domain)
    except AmazonBrowserError as exc:
        raise HTTPException(502, str(exc)) from exc
    result["manual_items"] = other_marketplace_lines
    return result

