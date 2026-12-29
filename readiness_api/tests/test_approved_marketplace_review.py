"""Compare, confirm and hand off precisely the approved product, without rediscovery."""
from app.llm import AnthropicClient
from tests.test_flow import VILLA, checklist, full_inspection


class IndiaSearch(AnthropicClient):
    calls = 0
    url = "https://www.amazon.in/Exact-Kettle/dp/B000000001/ref=abc?th=1&psc=1"

    def __init__(self):
        pass

    def search_json(self, system, user, domains, max_uses=10, location_country=None):
        IndiaSearch.calls += 1
        assert "amazon.in" in domains
        return {"items": [
            {"name": "Electric kettle (1.7 L)", "store": "Amazon",
             "title": "Exact kettle 1.7L", "price": 1200, "in_stock": True, "url": self.url},
            {"name": "Iron", "store": "Amazon", "in_stock": False,
             "url": "https://www.amazon.in/dp/B000000002"},
            {"name": "Iron", "store": "Flipkart", "price": 950,
             "url": "https://www.flipkart.com/iron/p/123"},
        ]}


def test_confirm_and_chrome_plan_use_same_comparison_listing(client, monkeypatch):
    from app.config import settings
    from app.services import compare
    from app.routers import amazon
    monkeypatch.setattr(settings, "supported_countries", ["CA", "IN"])
    monkeypatch.setattr(compare, "get_llm", lambda: IndiaSearch())
    monkeypatch.setattr(amazon, "discover", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("No second search")))
    IndiaSearch.calls = 0
    pid = client.post("/properties", json={**VILLA, "country": "India", "city": "Goa"}).json()["id"]
    cl = checklist(client, pid)
    response = client.post(f"/properties/{pid}/inspections", json={
        "inspector_name": "A", "submit": True,
        "items": full_inspection(cl, kettle=(0, 0), iron=(0, 0)),
    })
    assert response.status_code in (200, 201), response.text
    draft = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    assert client.post(f"/purchase-requests/{draft['id']}/approve", json={}).status_code == 200
    plan = client.get(f"/purchase-requests/{draft['id']}/plan").json()
    offers = {o["name"]: o for o in plan["offers"]}
    kettle, iron = offers["Electric kettle (1.7 L)"], offers["Iron"]
    assert "Amazon" in plan["marketplaces_checked"]
    assert iron["out_of_stock_at"] == ["Amazon"]
    assert [x["store"] for x in iron["online_all"]] == ["Flipkart"]
    endpoint = f"/purchase-requests/{draft['id']}/decide"
    choices = {kettle["key"]: "online:Amazon", iron["key"]: "online:Flipkart"}
    urls = {kettle["key"]: IndiaSearch.url, iron["key"]: iron["online_all"][0]["url"]}
    # A previously displayed marketplace listing must not silently change.
    stale = client.post(endpoint, json={"choices": choices, "marketplace_urls": {
        **urls, kettle["key"]: "https://www.amazon.in/dp/B000000009"}})
    assert stale.status_code == 409 and "listing changed" in stale.text
    missing = client.post(endpoint, json={"choices": {**choices, iron["key"]: "online:Amazon"}})
    assert missing.status_code == 409 and "unavailable" in missing.text
    tokens = {kettle["key"]: kettle["online_all"][0]["selection_token"],
              iron["key"]: iron["online_all"][0]["selection_token"]}
    result = client.post(endpoint, json={"choices": choices, "marketplace_urls": urls, "marketplace_tokens": tokens})
    assert result.status_code == 200, result.text
    pr = next(p for p in client.get("/purchase-requests", params={"property_id": pid}).json() if p["buy_online"])
    line = next(l for l in pr["lines"] if l["buy_store"] == "Amazon")
    assert (line["buy_url"], line["note"], line["unit_price_quoted"]) == (IndiaSearch.url, "Exact kettle 1.7L", 1200)
    other = next(l for l in pr["lines"] if l["name"] == "Iron")
    assert other["buy_store"] == "Flipkart"
    assert other["buy_url"] == iron["online_all"][0]["url"]
    assert not client.get(f"/purchase-requests/{pr['id']}/plan").json()["deciding"]
    cart = client.post(f"/purchase-requests/{pr['id']}/amazon/local-cart-plan", json={"items": [{
        "item_name": line["name"], "asin": "B000000001", "product_url": IndiaSearch.url,
        "quantity": int(line["qty"]),
    }]})
    assert cart.status_code == 200, cart.text
    assert cart.json()["items"][0]["product_url"] == IndiaSearch.url
    assert cart.json()["items"][0]["asin"] == "B000000001"
    assert cart.json()["items"][0]["quantity"] == line["qty"]
    assert len(cart.json()["items"]) == 1
    assert IndiaSearch.calls == 1
