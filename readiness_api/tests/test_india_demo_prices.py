"""India demo price comparison must never treat saved CAD amounts as rupees."""
import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import (Channel, Finding, FindingReason, FindingStatus, Property,
                        PRStatus, PurchaseLine, PurchaseRequest, Vendor)
from app.services import compare, procurement
from sqlalchemy import select


@pytest.fixture
def old_plan(client, monkeypatch):
    monkeypatch.setattr(settings, "purchasing_market_override", "IN")
    with SessionLocal() as db:
        prop = Property(code="INDIA-DEMO", name="India comparison", country="Canada")
        vendor = Vendor(name="Online stores", channel=Channel.online_store)
        pr = PurchaseRequest(number="PR-OLD-CAD", property=prop, vendor=vendor,
                             channel=Channel.online_store, status=PRStatus.approved,
                             buy_online=True, currency="CAD", group_id="old-cad",
                             estimate_total=1850, quoted_total=193)
        for name, qty, price, asin in (("Kettle", 1, 47, "B000000001"), ("Door Mat", 2, 73, "B000000002")):
            finding = Finding(property=prop, name=name, required_qty=qty, shortfall_qty=qty,
                              reason=FindingReason.missing, status=FindingStatus.requested)
            pr.lines.append(PurchaseLine(finding=finding, name=name, qty=qty,
                            unit_price_estimate=1350 if name == "Kettle" else 250,
                            unit_price_quoted=price, available=True,
                            buy_store="Amazon", buy_url=f"https://www.amazon.ca/dp/{asin}"))
        db.add(pr)
        db.commit()
        return pr.id, prop.id


@pytest.fixture
def india_search(monkeypatch):
    class IndianSearch:
        calls = 0
        def search_json(self, system, user, sites, **kwargs):
            self.calls += 1
            assert kwargs["location_country"] == "IN"
            assert "INR" in system and "Currency: INR" in user
            assert "amazon.in" in sites and "amazon.ca" not in sites
            return {"items": [
                {"name": "Kettle", "store": "Amazon", "title": "Kettle 1.7L",
                 "price": 999, "url": "https://www.amazon.in/dp/B000000011", "in_stock": True},
                {"name": "Door Mat", "store": "Amazon", "title": "Coir Mat",
                 "price": 350, "url": "https://www.amazon.in/dp/B000000012", "in_stock": True},
                {"name": "Kettle", "store": "Amazon", "price": 1,
                 "url": "https://www.amazon.in/s?k=kettle", "in_stock": True},
                {"name": "Door Mat", "store": "Amazon", "price": 2,
                 "url": "https://www.amazon.ca/dp/B000000002", "in_stock": True},
            ]}
    fake = IndianSearch()
    monkeypatch.setattr(compare, "AnthropicClient", IndianSearch)
    monkeypatch.setattr(compare, "get_llm", lambda: fake)
    return fake


def test_reprice_existing_plan_then_approve_exact_india_cart(client, old_plan, india_search):
    old, property_id = old_plan
    assert client.post(f"/purchase-requests/{old}/online-prices").status_code == 409
    result = client.post(f"/purchase-requests/{old}/recompare-india")
    assert result.status_code == 200, result.text
    new = result.json()
    assert new["currency"] == "INR"
    assert new["status"] == "pending_approval"
    assert new["estimate_total"] == 1699
    old_saved = client.get(f"/purchase-requests/{old}").json()
    assert old_saved["currency"] == "CAD" and old_saved["status"] == "cancelled"
    assert old_saved["quoted_total"] == 193
    assert [l["buy_url"] for l in old_saved["lines"]] == ["https://www.amazon.ca/dp/B000000001", "https://www.amazon.ca/dp/B000000002"]
    assert client.post(f"/purchase-requests/{old}/recompare-india").status_code == 409
    plan = client.get(f"/purchase-requests/{new['id']}/plan").json()
    assert plan["country"] == "IN" and plan["india_reference_prices"]
    assert plan["currency"] == "INR" and plan["online_checked_at"]
    assert [o["online"]["price"] for o in plan["offers"]] == [999, 350]
    resp = client.post(f"/purchase-requests/{new['id']}/decide", json={
        "choices": {o["key"]: "online:Amazon" for o in plan["offers"]},
        "marketplace_urls": {o["key"]: o["online"]["url"] for o in plan["offers"]},
    })
    assert resp.status_code == 200, resp.text
    approved = next(p for p in client.get("/purchase-requests", params={"status": "approved", "property_id": property_id}).json() if p["buy_online"])
    assert approved["currency"] == "INR" and approved["quoted_total"] == 1699
    cart = client.post(f"/purchase-requests/{approved['id']}/amazon/local-cart-plan", json={
        "items": [{"item_name": l["name"], "asin": l["buy_url"].split("/")[-1],
                   "product_url": l["buy_url"], "quantity": int(l["qty"])} for l in approved["lines"]]
    })
    assert cart.status_code == 200, cart.text
    assert [(i["asin"], i["quantity"]) for i in cart.json()["items"]] == [("B000000011", 1), ("B000000012", 2)]
    assert india_search.calls == 1
    with SessionLocal() as db:
        assert db.get(Property, property_id).country == "Canada"


def test_search_failure_keeps_old_plan_approved(client, old_plan, india_search, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("search unavailable")
    monkeypatch.setattr(india_search, "search_json", unavailable)
    old, property_id = old_plan
    resp = client.post(f"/purchase-requests/{old}/recompare-india")
    assert resp.status_code == 409
    saved = client.get("/purchase-requests", params={"property_id": property_id}).json()
    assert len(saved) == 1 and saved[0]["status"] == "approved" and saved[0]["currency"] == "CAD"


def test_recorded_order_cannot_be_repriced(client, old_plan, india_search):
    old, _ = old_plan
    with SessionLocal() as db:
        pr = db.get(PurchaseRequest, old)
        pr.status = PRStatus.confirmed
        pr.external_order_id = "already-bought"
        db.commit()
    assert client.post(f"/purchase-requests/{old}/recompare-india").status_code == 409
    assert india_search.calls == 0


def test_new_foreign_demo_auto_plan_uses_fresh_reference_prices(client, old_plan, india_search):
    _, property_id = old_plan
    with SessionLocal() as db:
        prop = db.get(Property, property_id)
        finding = Finding(property=prop, name="Kettle", required_qty=1, shortfall_qty=1,
                          reason=FindingReason.missing, status=FindingStatus.open, unit_price_estimate=47)
        db.add(finding)
        db.commit()
    resp = client.post(f"/properties/{property_id}/purchase-requests/auto")
    assert resp.status_code == 201, resp.text
    new = resp.json()["created"][0]
    assert new["currency"] == "INR" and new["estimate_total"] == 0
    assert new["pricing"] == "best_price"
    # Search fixture contains an unrelated Door Mat result; it must be ignored.
    plan = client.post(f"/purchase-requests/{new['id']}/online-prices")
    assert plan.status_code == 200, plan.text
    assert plan.json()["estimate_total"] == 999


def test_mixed_currency_order_totals_stay_separate(client, old_plan, india_search):
    from app.services.order_doc import order_document
    old, property_id = old_plan
    with SessionLocal() as db:
        pr = db.get(PurchaseRequest, old)
        pr.status = PRStatus.confirmed
        extra = PurchaseRequest(number="PR-INR-TEST", property=pr.property, vendor=pr.vendor,
                                channel=Channel.online_store, status=PRStatus.approved,
                                buy_online=True, currency="INR", group_id="india-test")
        extra.lines.append(PurchaseLine(name="Towel", qty=2, unit_price_estimate=500,
                                       unit_price_quoted=500, available=True,
                                       buy_store="Amazon", buy_url="https://www.amazon.in/dp/B000000033"))
        db.add(extra)
        db.commit()
        result = order_document(db, pr.property)
        assert result["total"] is None
        assert result["totals_by_currency"] == {"CAD": 193, "INR": 1000}


def test_reviewed_buy_from_listings_are_preserved_after_later_search(client, old_plan, india_search, monkeypatch):
    old, property_id = old_plan
    draft = client.post(f"/purchase-requests/{old}/recompare-india").json()
    endpoint = f"/purchase-requests/{draft['id']}"
    plan = client.get(endpoint + "/plan").json()
    offers = {o["name"]: o for o in plan["offers"]}
    payload = {
        "choices": {o["key"]: "online:Amazon" for o in offers.values()},
        "marketplace_urls": {o["key"]: o["online"]["url"] for o in offers.values()},
        "marketplace_tokens": {o["key"]: o["online"]["selection_token"] for o in offers.values()},
    }
    assert plan["marketplace_review_version"] == 1

    def refreshed(*args, **kwargs):
        india_search.calls += 1
        return {"items": [
            {"name": "Kettle", "store": "Amazon", "price": 1999,
             "url": "https://www.amazon.in/dp/B000000099", "title": "Different kettle"},
            {"name": "Door Mat", "store": "Flipkart", "price": 400,
             "url": "https://www.flipkart.com/mat/p/987", "title": "Different mat"},
        ]}
    monkeypatch.setattr(india_search, "search_json", refreshed)
    latest = client.post(endpoint + "/online-prices")
    assert latest.status_code == 200, latest.text
    assert {o["name"]: o["online"]["store"] for o in latest.json()["offers"]} == {"Kettle": "Amazon", "Door Mat": "Flipkart"}

    # The latest search must never become a silent substitute. The reviewed
    # proof is also bound to precisely the store, URL, item and quantity.
    key = offers["Door Mat"]["key"]
    bad = dict(payload)
    response = client.post(endpoint + "/decide", json={**bad,
        "marketplace_urls": {**payload["marketplace_urls"], key: "https://www.amazon.in/dp/B000000999"}})
    assert response.status_code == 409 and "reviewed listing" in response.text
    response = client.post(endpoint + "/decide", json={**bad,
        "choices": {**payload["choices"], key: "online:Flipkart"}})
    assert response.status_code == 409
    response = client.post(endpoint + "/decide", json={**bad,
        "marketplace_tokens": {**payload["marketplace_tokens"], key: "tampered"}})
    assert response.status_code == 409
    response = client.post(endpoint + "/decide", json={**bad,
        "choices": {offers["Kettle"]["key"]: "online:Amazon"}})
    assert response.status_code == 409
    assert client.get(endpoint).json()["status"] == "pending_approval"

    response = client.post(endpoint + "/decide", json=payload)
    assert response.status_code == 200, response.text
    approved = next(p for p in client.get("/purchase-requests", params={"status": "approved", "property_id": property_id}).json() if p["buy_online"])
    assert approved["quoted_total"] == 1699
    assert {l["name"]: (l["buy_store"], l["buy_url"], l["qty"], l["unit_price_quoted"], l["note"]) for l in approved["lines"]} == {
        "Kettle": ("Amazon", "https://www.amazon.in/dp/B000000011", 1, 999, "Kettle 1.7L"),
        "Door Mat": ("Amazon", "https://www.amazon.in/dp/B000000012", 2, 350, "Coir Mat"),
    }
    cart = client.post(f"/purchase-requests/{approved['id']}/amazon/local-cart-plan", json={"items": [
        {"item_name": l["name"], "asin": l["buy_url"].split("/")[-1], "product_url": l["buy_url"], "quantity": int(l["qty"])}
        for l in approved["lines"]
    ]})
    assert cart.status_code == 200, cart.text
    assert [(i["asin"], i["quantity"]) for i in cart.json()["items"]] == [("B000000011", 1), ("B000000012", 2)]
    assert india_search.calls == 2
    assert client.post(endpoint + "/decide", json=payload).status_code == 409


def test_reviewed_offer_expires_and_cannot_be_reused_for_a_different_item(client, old_plan, india_search, monkeypatch):
    from datetime import timedelta
    old, _ = old_plan
    draft = client.post(f"/purchase-requests/{old}/recompare-india").json()
    endpoint = f"/purchase-requests/{draft['id']}"
    plan = client.get(endpoint + "/plan").json()
    a, b = plan["offers"]
    payload = {
        "choices": {o["key"]: "online:Amazon" for o in (a, b)},
        "marketplace_urls": {o["key"]: o["online"]["url"] for o in (a, b)},
        "marketplace_tokens": {a["key"]: b["online"]["selection_token"], b["key"]: a["online"]["selection_token"]},
    }
    assert client.post(endpoint + "/decide", json=payload).status_code == 409
    monkeypatch.setattr(compare, "OFFER_REVIEW_TTL", timedelta(seconds=-1))
    expired = client.get(endpoint + "/plan").json()["offers"]
    payload["marketplace_tokens"] = {o["key"]: o["online"]["selection_token"] for o in expired}
    assert client.post(endpoint + "/decide", json=payload).status_code == 409
    assert client.get(endpoint).json()["status"] == "pending_approval"
