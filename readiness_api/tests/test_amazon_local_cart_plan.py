from types import SimpleNamespace
import time

import pytest
from fastapi import HTTPException, Response

from app.models import PRStatus
from app.routers.amazon import CartIn, local_amazon_cart_plan


def make_request():
    return SimpleNamespace(id=17, buy_online=True, status=PRStatus.approved, lines=[
        SimpleNamespace(name="Bath towel", qty=2, buy_store="Amazon", buy_url="https://www.amazon.in/dp/B000000001"),
    ])


def body(quantity=2, url="https://www.amazon.in/dp/B000000001"):
    return CartIn(items=[dict(item_name="Bath towel", asin="B000000001", quantity=quantity, product_url=url)])


def test_local_cart_plan_preserves_approved_listing_short_lived_and_read_only(monkeypatch):
    from app.routers import amazon
    def forbidden(*args, **kwargs):
        raise AssertionError("Local plan must never start remote shopping")
    monkeypatch.setattr(amazon, "add_approved_items_to_cart", forbidden)
    monkeypatch.setattr(amazon.amazon_cart_jobs, "start", forbidden)
    response = Response()
    request = make_request()
    approved_url = "https://www.amazon.in/Bath-Towel/dp/B000000001/ref=abc?th=1&psc=1"
    request.lines[0].buy_url = approved_url
    plan = local_amazon_cart_plan(body(url=approved_url), response, request)
    assert plan["version"] == 1 and plan["request_id"] == 17
    assert time.time() < plan["expires_at"] <= time.time() + 600
    assert plan["items"] == [{"item_name":"Bath towel", "asin":"B000000001", "quantity":2,
                              "product_url":approved_url}]
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("quantity,url", [(3,"https://www.amazon.in/dp/B000000001"), (2,"https://evil.example/dp/B000000001"), (2,"https://www.amazon.in/dp/B000000002")])
def test_local_plan_rejects_wrong_quantities_or_urls(quantity,url):
    with pytest.raises(HTTPException) as exc:
        local_amazon_cart_plan(body(quantity,url),Response(),make_request())
    assert exc.value.status_code == 422


def test_local_plan_rejects_unapproved_request():
    request = make_request()
    request.status = PRStatus.pending_approval
    with pytest.raises(HTTPException) as exc:
        local_amazon_cart_plan(body(),Response(),request)
    assert exc.value.status_code == 409


def test_local_cart_plan_rejects_substitution_even_with_a_valid_amazon_url():
    alternative = CartIn(items=[dict(item_name="Bath towel", asin="B000000002", quantity=2,
                                     product_url="https://www.amazon.in/dp/B000000002")])
    with pytest.raises(HTTPException, match="price-comparison URL"):
        local_amazon_cart_plan(alternative, Response(), make_request())


@pytest.mark.parametrize("saved_url", [None, "https://www.amazon.ca/dp/B000000001",
                                       "https://www.amazon.in/s?k=/dp/B000000001"])
def test_local_cart_plan_never_substitutes_missing_or_foreign_listing(saved_url):
    request = make_request()
    request.lines[0].buy_url = saved_url
    with pytest.raises(HTTPException) as exc:
        local_amazon_cart_plan(body(), Response(), request)
    assert exc.value.status_code == 422


def test_local_cart_plan_rejects_approved_line_marked_unavailable():
    request = make_request()
    request.lines[0].available = False
    with pytest.raises(HTTPException, match="unavailable"):
        local_amazon_cart_plan(body(), Response(), request)


def test_legacy_canonical_selection_still_returns_exact_saved_url():
    request = make_request()
    request.lines[0].buy_url = "https://www.amazon.in/Bath-Towel/dp/B000000001?th=1&psc=1"
    plan = local_amazon_cart_plan(body(), Response(), request)
    assert plan["items"][0]["product_url"] == request.lines[0].buy_url


def test_same_asin_but_different_listing_parameters_rejected():
    request = make_request()
    request.lines[0].buy_url = "https://www.amazon.in/Bath-Towel/dp/B000000001?th=1&psc=1"
    with pytest.raises(HTTPException, match="differs from the approved marketplace listing"):
        local_amazon_cart_plan(body(url="https://www.amazon.in/Bath-Towel/dp/B000000001?th=0&psc=1"), Response(), request)
