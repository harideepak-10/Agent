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
