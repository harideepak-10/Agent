"""Country-aware shops and currency, out-of-stock and price flags on the online price check."""
import pytest

from app.llm import AnthropicClient
from app.marketplaces import sites_for

TORONTO = {"code": "TOR-1", "name": "Bay 617", "bedrooms": 1, "bathrooms": 1, "beds": 1, "max_guests": 2,
           "street": "1 Bay St", "city": "Toronto", "country": "Canada"}
GOA = {**TORONTO, "code": "GOA-1", "name": "Sea Breeze", "city": "Goa", "country": "India"}


class FakeSearch(AnthropicClient):
    """Records what it was asked; the toaster is out of stock, the iron is far dearer than our price."""
    seen = []

    def __init__(self):
        pass

    def search_json(self, system, user, domains, max_uses=10):
        FakeSearch.seen.append((system, user, list(domains)))
        return {"items": [
            {"name": "Toaster", "store": "Amazon", "in_stock": False, "url": "https://www.amazon.ca/dp/A"},
            {"name": "Iron", "store": "Walmart", "title": "Steam iron", "price": 9999, "url": "https://www.walmart.ca/p/1"}]}


def _setup(client, prop, monkeypatch):
    import app.services.compare as cm
    FakeSearch.seen = []
    monkeypatch.setattr(cm, "get_llm", lambda: FakeSearch())
    pid = client.post("/properties", json=prop).json()["id"]
    client.post("/vendors", json={"name": "Local Supplies", "email": "v@example.com", "cities": [prop["city"]]})
    r = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": []})
    assert r.status_code in (200, 201), r.text
    return pid


def _requests(client, pid):
    return client.get("/purchase-requests", params={"property_id": pid}).json()


def test_region_uses_the_property_country(client, monkeypatch):
    from app.config import settings
    from app.db import SessionLocal
    from app.models import PurchaseRequest
    from app.services.compare import region
    monkeypatch.setattr(settings, "supported_countries", ["CA", "IN"])
    ca = _setup(client, TORONTO, monkeypatch)
    ind = _setup(client, GOA, monkeypatch)
    with SessionLocal() as db:
        for pid, code in ((ca, "CA"), (ind, "IN")):
            pr = db.query(PurchaseRequest).filter_by(property_id=pid).first()
            country, sites = region(pr)
            assert country.code == code and sites == sites_for(code)
        assert "flipkart.com" in sites


def test_unsupported_country_falls_back_to_home_market(client, monkeypatch):
    from app.config import settings
    from app.db import SessionLocal
    from app.models import PurchaseRequest
    from app.services.compare import region
    monkeypatch.setattr(settings, "supported_countries", ["CA"])
    pid = _setup(client, GOA, monkeypatch)
    with SessionLocal() as db:
        country, sites = region(db.query(PurchaseRequest).filter_by(property_id=pid).first())
    assert country.code == "CA" and "flipkart.com" not in sites


def test_online_check_flags_out_of_stock_and_sends_country_details(client, monkeypatch):
    pid = _setup(client, TORONTO, monkeypatch)
    pr = _requests(client, pid)[0]
    r = client.post(f"/purchase-requests/{pr['id']}/online-prices")
    assert r.status_code == 200, r.text
    system, user, domains = FakeSearch.seen[0]
    assert "Canada (CAD)" in system and "Ship to: Canada" in user and "amazon.ca" in domains
    rows = {x["name"]: x for x in r.json()["rows"]}
    assert "out_of_stock" in rows["Toaster"]["flags"] and rows["Toaster"]["out_of_stock_at"] == ["Amazon"]
    assert rows["Toaster"]["online"] is None
    assert "price_high" in rows["Iron"]["flags"] and rows["Iron"]["online"]["price"] == 9999
    assert "no_online_price" in rows["Vacuum"]["flags"]
    assert r.json()["country"] == "CA"


def test_flags_are_saved_on_the_lines_and_other_flags_are_kept(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import PurchaseLine
    pid = _setup(client, TORONTO, monkeypatch)
    pr = _requests(client, pid)[0]
    with SessionLocal() as db:
        line = db.query(PurchaseLine).filter_by(request_id=pr["id"], name="Iron").one()
        line.flags = ["duplicate"]
        db.commit()
    assert client.post(f"/purchase-requests/{pr['id']}/online-prices").status_code == 200
    with SessionLocal() as db:
        flags = {l.name: l.flags for l in db.query(PurchaseLine).filter_by(request_id=pr["id"])}
    assert flags["Iron"] == ["duplicate", "price_high"]
    assert flags["Toaster"] == ["out_of_stock"]
