from app.services.amazon_discovery import _amazon_url, build_cart_url
from urllib.parse import parse_qs, urlparse


def test_amazon_url_accepts_only_canonical_amazon_in_product_links():
    asin, url = _amazon_url("https://www.amazon.in/dp/B0ABC12345?tag=anything")
    assert asin == "B0ABC12345"
    assert url == "https://www.amazon.in/dp/B0ABC12345"


def test_amazon_url_rejects_non_amazon_and_search_urls():
    assert _amazon_url("https://amazon.com/dp/B0ABC12345") == (None, None)
    assert _amazon_url("https://amazon.in.evil.example/dp/B0ABC12345") == (None, None)
    assert _amazon_url("https://www.amazon.in/s?k=kettle") == (None, None)


def test_cart_url_supports_multiple_asins_and_quantities():
    url = build_cart_url([
        {"asin": "B0ABC12345", "quantity": 2},
        {"asin": "B0XYZ12345", "quantity": 1},
    ])
    parsed = parse_qs(urlparse(url).query)
    assert url.startswith("https://www.amazon.in/gp/aws/cart/add.html?")
    assert parsed == {"ASIN.1": ["B0ABC12345"], "Quantity.1": ["2"],
                      "ASIN.2": ["B0XYZ12345"], "Quantity.2": ["1"]}


def test_cart_url_rejects_invalid_quantity_and_asin():
    import pytest
    with pytest.raises(ValueError):
        build_cart_url([{"asin": "BAD", "quantity": 1}])
    with pytest.raises(ValueError):
        build_cart_url([{"asin": "B0ABC12345", "quantity": 51}])


def test_amazon_guard_ignores_cancelled_vendor_siblings_for_approved_online_request():
    from types import SimpleNamespace
    from app.models import PRStatus
    from app.routers.amazon import _approved_online_request

    online = SimpleNamespace(
        buy_online=True,
        status=PRStatus.approved,
        lines=[SimpleNamespace(name="Electric kettle")],
    )
    assert _approved_online_request(online) is online


def test_amazon_guard_rejects_unapproved_or_non_online_requests():
    import pytest
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.models import PRStatus
    from app.routers.amazon import _approved_online_request

    pending = SimpleNamespace(buy_online=True, status=PRStatus.pending_approval, lines=[object()])
    with pytest.raises(HTTPException) as exc:
        _approved_online_request(pending)
    assert exc.value.status_code == 409

    vendor = SimpleNamespace(buy_online=False, status=PRStatus.approved, lines=[object()])
    with pytest.raises(HTTPException) as exc:
        _approved_online_request(vendor)
    assert exc.value.status_code == 422


def test_catalog_description_generates_fallback_amazon_queries():
    from app.services.amazon_discovery import _search_queries

    queries = _search_queries("Wooden Dining Chair; solid wood frame; natural finish")
    assert len(queries) == 3
    assert any("solid wood dining chair" in query.lower() for query in queries)
    assert any("natural finish" in query.lower() for query in queries)


def test_discover_collects_results_from_fallback_queries(monkeypatch):
    from app.services import amazon_discovery

    seen = []
    def fake_search(query, search_for=None, amazon_domain="amazon.in"):
        seen.append(query)
        return [{"asin": f"B0ABCDEF{len(seen):02d}", "url": f"https://www.amazon.in/dp/B0ABCDEF{len(seen):02d}",
                 "title": "Solid wood dining chair", "snippet": "solid wood dining chair natural finish", "score": 0.9}]
    monkeypatch.setattr(amazon_discovery, "tavily_search", fake_search)
    monkeypatch.setattr(amazon_discovery, "structure_with_haiku", lambda name, candidates: [])
    result = amazon_discovery.discover("Wooden Dining Chair; solid wood frame; natural finish")
    assert len(seen) == 3
    assert result["candidate_count"] == 3
    assert len(result["search_queries"]) == 3


def test_prepare_cart_only_uses_lines_assigned_to_amazon(monkeypatch):
    from types import SimpleNamespace
    from app.models import PRStatus
    from app.routers import amazon as amazon_router

    def line(name, store, url, qty=1):
        return SimpleNamespace(name=name, buy_store=store, buy_url=url, qty=qty)

    pr = SimpleNamespace(
        property=SimpleNamespace(country="India"),
        buy_online=True,
        status=PRStatus.approved,
        lines=[
            line("Wooden dining chair", "Amazon", "https://www.amazon.in/dp/B0ABCDEF12", 2),
            line("Side table", "Flipkart", "https://www.flipkart.com/item", 1),
        ],
    )
    monkeypatch.setattr(amazon_router, "discover", lambda name, search_for=None, amazon_domain="amazon.in": {
        "products": [{"asin": "B0ABCDEF12", "url": "https://www.amazon.in/dp/B0ABCDEF12",
                      "title": name, "price": 1000, "confidence": 0.9, "match_reason": "match"}]
    })
    async def fake_add(items, domain):
        assert len(items) == 1
        assert items[0]["quantity"] == 2
        return {"status": "CART_VERIFIED", "marketplace": domain,
                "cart_url": f"https://www.{domain}/gp/cart/view.html",
                "selected_items": [{"asin": "B0ABCDEF12", "status": "VERIFIED_IN_CART"}],
                "verified_count": 1, "requested_count": 1}
    monkeypatch.setattr(amazon_router, "add_approved_items_to_cart", fake_add)

    import asyncio
    result = asyncio.run(amazon_router.prepare_amazon_cart(pr))
    assert result["marketplace"] == "amazon.in"
    assert result["status"] == "CART_VERIFIED"
    assert result["verified_count"] == 1
    assert result["manual_items"][0]["item_name"] == "Side table"
    assert result["cart_url"].startswith("https://www.amazon.in/")


def test_amazon_cart_url_uses_the_requested_country_domain():
    from app.services.amazon_discovery import _amazon_url, build_cart_url

    asin, url = _amazon_url("https://www.amazon.ca/dp/B0ABC12345", "amazon.ca")
    assert asin == "B0ABC12345"
    assert url == "https://www.amazon.ca/dp/B0ABC12345"
    cart = build_cart_url([{"asin": "B0ABC12345", "quantity": 1}], "amazon.ca")
    assert cart.startswith("https://www.amazon.ca/gp/aws/cart/add.html?")


def test_amazon_domain_temporarily_forces_india_for_any_property():
    from types import SimpleNamespace
    from app.routers.amazon import _amazon_domain

    canada_property = SimpleNamespace(property=SimpleNamespace(country="Canada"))
    india_property = SimpleNamespace(property=SimpleNamespace(country="India"))
    assert _amazon_domain(canada_property) == "amazon.in"
    assert _amazon_domain(india_property) == "amazon.in"


def test_selected_cart_route_uses_browserless_and_returns_verification(monkeypatch):
    from types import SimpleNamespace
    import asyncio
    from app.routers import amazon as amazon_router
    from app.routers.amazon import CartIn, CartItem
    from app.models import PRStatus

    pr = SimpleNamespace(
        buy_online=True,
        status=PRStatus.approved,
        lines=[SimpleNamespace(name="Cotton Bath Towel", buy_store="Amazon", buy_url=None)],
    )
    body = CartIn(items=[CartItem(
        item_name="Cotton Bath Towel",
        asin="B0G1C5746J",
        product_url="https://www.amazon.in/dp/B0G1C5746J",
        quantity=2,
    )])
    async def fake_add(items, domain):
        assert domain == "amazon.in"
        assert items == [{
            "item_name": "Cotton Bath Towel",
            "asin": "B0G1C5746J",
            "product_url": "https://www.amazon.in/dp/B0G1C5746J",
            "quantity": 2,
        }]
        return {"status": "CART_VERIFIED", "verified_count": 1, "cart_url": "https://www.amazon.in/gp/cart/view.html"}

    monkeypatch.setattr(amazon_router, "add_approved_items_to_cart", fake_add)
    result = asyncio.run(amazon_router.amazon_cart_link(body, pr, None))
    assert result["status"] == "CART_VERIFIED"
    assert result["verified_count"] == 1


def test_product_url_parser_accepts_known_redirect_routes_and_case():
    for path in ("/Kettle/dp/b0abc12345", "/gp/product/B0ABC12345", "/gp/aw/d/b0abc12345", "/-/en/Kettle/dp/B0ABC12345"):
        assert _amazon_url("https://www.amazon.in"+path+"?th=1")[0] == "B0ABC12345"
    for path in ("/s?k=/dp/B0ABC12345", "/gp/cart/view.html/dp/B0ABC12345", "/dp/B0ABC12345X"):
        assert _amazon_url("https://www.amazon.in"+path) == (None, None)
