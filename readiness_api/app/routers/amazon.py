from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import get_pr, anyone, staff
from ..marketplaces import profile
from ..models import PRStatus, PurchaseRequest, User
from ..services.amazon_discovery import discover, build_cart_url

router = APIRouter(tags=["Amazon purchasing"], dependencies=[Depends(anyone)])


def _amazon_domain(pr: PurchaseRequest) -> str:
    country = getattr(getattr(pr, "property", None), "country", None)
    amazon_domain = profile(country, settings.market_country).amazon
    if not amazon_domain:
        raise HTTPException(422, "Amazon is not available for this property's country.")
    return amazon_domain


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
def amazon_cart_link(body: CartIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db)):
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
        selected.append({"asin": item.asin.upper(), "quantity": item.quantity})
    try:
        url = build_cart_url(selected, amazon_domain)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "LINK_READY", "marketplace": amazon_domain, "cart_url": url,
            "selected_items": [{"item_name": i.item_name, "asin": i.asin.upper(), "quantity": i.quantity} for i in body.items],
            "message": "Amazon will attempt to add these products. Review the cart manually; this does not confirm that items were added or purchased."}


@router.post("/purchase-requests/{request_id}/amazon/prepare-cart", dependencies=[Depends(staff)])
def prepare_amazon_cart(pr: PurchaseRequest = Depends(get_pr)):
    """Prepare one country-specific Amazon cart from only the lines assigned to Amazon."""
    _approved_online_request(pr)
    amazon_domain = _amazon_domain(pr)
    amazon_lines = []
    other_marketplace_lines = []
    for line in pr.lines:
        store = str(line.buy_store or "").strip().casefold()
        host = urlparse(str(line.buy_url or "")).hostname or ""
        if "amazon" in store or host in (
            amazon_domain, f"www.{amazon_domain}"
        ):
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
            "status": "NO_AMAZON_ITEMS",
            "marketplace": amazon_domain,
            "cart_url": None,
            "selected_items": [],
            "manual_items": other_marketplace_lines,
            "message": "No products in this plan were assigned to Amazon. Other marketplace product links remain available in the purchase request.",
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
            "source_snippet": product.get("source_snippet"),
        })
    if unresolved:
        raise HTTPException(
            422,
            "No sufficiently verified Amazon match was found for: " + ", ".join(unresolved)
            + ". No cart was generated; use the manual product search to review alternatives.",
        )
    try:
        url = build_cart_url(
            [{"asin": item["asin"], "quantity": item["quantity"]} for item in selected],
            amazon_domain,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "status": "LINK_READY",
        "marketplace": amazon_domain,
        "cart_url": url,
        "selected_items": selected,
        "manual_items": other_marketplace_lines,
        "message": f"Amazon cart handoff is ready for {amazon_domain}. Review the products, sellers, current prices and quantities before checkout.",
    }
