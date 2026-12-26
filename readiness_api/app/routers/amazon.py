from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_pr, anyone, staff
from ..models import PRStatus, PurchaseRequest, User
from ..services.amazon_discovery import discover, build_cart_url

router = APIRouter(tags=["Amazon purchasing"], dependencies=[Depends(anyone)])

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
        return discover(body.item_name, body.search_for)
    except Exception as exc:
        raise HTTPException(502, f"Amazon product search failed: {exc}") from exc

@router.post("/purchase-requests/{request_id}/amazon/cart-link", dependencies=[Depends(staff)])
def amazon_cart_link(body: CartIn, pr: PurchaseRequest = Depends(get_pr), db: Session = Depends(get_db)):
    _approved_online_request(pr)
    allowed_names = {line.name.strip().casefold() for line in pr.lines}
    selected = []
    for item in body.items:
        if item.item_name.strip().casefold() not in allowed_names:
            raise HTTPException(422, f"{item.item_name} is not part of this approved buying plan.")
        parsed = urlparse(item.product_url)
        if parsed.scheme != "https" or parsed.hostname not in ("amazon.in", "www.amazon.in"):
            raise HTTPException(422, "Only verified Amazon.in product URLs are allowed.")
        if f"/dp/{item.asin.upper()}" not in parsed.path and f"/gp/product/{item.asin.upper()}" not in parsed.path:
            raise HTTPException(422, "The product URL does not match the supplied ASIN.")
        selected.append({"asin": item.asin.upper(), "quantity": item.quantity})
    try:
        url = build_cart_url(selected)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "LINK_READY", "marketplace": "amazon.in", "cart_url": url,
            "selected_items": [{"item_name": i.item_name, "asin": i.asin.upper(), "quantity": i.quantity} for i in body.items],
            "message": "Amazon will attempt to add these products. Review the cart manually; this does not confirm that items were added or purchased."}


@router.post("/purchase-requests/{request_id}/amazon/prepare-cart", dependencies=[Depends(staff)])
def prepare_amazon_cart(pr: PurchaseRequest = Depends(get_pr)):
    """Automatically discover one verified candidate per approved online line and prepare one cart handoff."""
    _approved_online_request(pr)
    selected = []
    unresolved = []
    for line in pr.lines:
        result = discover(line.name)
        products = result.get("products") or []
        if not products:
            unresolved.append(line.name)
            continue
        # Haiku returns only candidates grounded in Tavily's verified Amazon.in URLs.
        product = products[0]
        selected.append({
            "item_name": line.name,
            "asin": product["asin"],
            "product_url": product["url"],
            "quantity": max(1, int(round(line.qty or 1))),
            "title": product.get("title"),
            "price": product.get("price"),
            "match_reason": product.get("match_reason"),
        })
    if unresolved:
        raise HTTPException(
            422,
            "No verified Amazon match was found for: " + ", ".join(unresolved)
            + ". No cart was generated; review these products manually.",
        )
    url = build_cart_url([{"asin": item["asin"], "quantity": item["quantity"]} for item in selected])
    return {
        "status": "LINK_READY",
        "marketplace": "amazon.in",
        "cart_url": url,
        "selected_items": selected,
        "message": "Product matches were selected automatically. Review the Amazon cart, seller, current prices and quantities before checkout.",
    }
