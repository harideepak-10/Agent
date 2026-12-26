from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_pr, anyone, staff
from ..models import PRStatus, PurchaseRequest, User
from ..services.amazon_discovery import discover, build_cart_url
from ..services.amazon_browser import add_approved_items_to_cart, AmazonBrowserError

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

