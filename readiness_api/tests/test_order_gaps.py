"""Gap check before approval (missing, duplicates, not on the checklist) and per-country Amazon cart links."""
from app.config import settings
from app.db import SessionLocal
from app.models import PurchaseLine, PurchaseRequest
from app.services import order_doc

TORONTO = {"code": "TOR-1", "name": "Bay 617", "bedrooms": 1, "bathrooms": 1, "beds": 1, "max_guests": 2,
           "street": "1 Bay St", "city": "Toronto", "country": "Canada"}
AUSTIN = {**TORONTO, "code": "ATX-1", "name": "Congress", "city": "Austin", "country": "USA"}


def _plan(client, prop):
    pid = client.post("/properties", json=prop).json()["id"]
    client.post("/vendors", json={"name": "Local Supplies", "email": "v@example.com", "cities": [prop["city"]]})
    r = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": []})
    assert r.status_code in (200, 201), r.text
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    return pid, pr["id"]


def _line(db, request_id, name):
    return db.query(PurchaseLine).filter_by(request_id=request_id, name=name).one()


def test_clean_plan_has_nothing_missing_or_doubled(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        rep = order_doc.check_plan(db, db.get(PurchaseRequest, rid))
        assert rep["missing"] == [] and rep["duplicates"] == [] and rep["ok"] is True
        assert db.get(PurchaseRequest, rid).gap_report["ok"] is True


def test_item_dropped_from_the_plan_shows_as_missing(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        db.delete(_line(db, rid, "Toaster"))
        db.commit()
        rep = order_doc.check_plan(db, db.get(PurchaseRequest, rid))
    assert [m["item"] for m in rep["missing"]] == ["Toaster"] and rep["ok"] is False


def test_ordering_more_than_the_checklist_needs_is_a_duplicate(client):
    pid, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        first = db.get(PurchaseRequest, rid)
        toaster = _line(db, rid, "Toaster")
        other = PurchaseRequest(number="PR-X-1", property_id=pid, vendor_id=first.vendor_id, channel=first.channel,
                                status=first.status, currency="CAD", group_id="other-group")
        other.lines.append(PurchaseLine(name="Toaster", qty=1, finding_id=toaster.finding_id, unit_price_estimate=30))
        db.add(other)
        db.commit()
        rep = order_doc.check_plan(db, first)
        db.commit()
        assert [d["item"] for d in rep["duplicates"]] == ["Toaster"] and "PR-X-1" in rep["duplicates"][0]["reason"]
        assert "duplicate" in _line(db, rid, "Toaster").flags
        assert _line(db, rid, "Kettle" if False else "Iron").flags in (None, [])


def test_old_flags_are_kept_and_cleared_flags_go(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        iron = _line(db, rid, "Iron")
        iron.flags = ["price_high", "duplicate"]            # "duplicate" is stale: nothing is doubled now
        db.commit()
        order_doc.check_plan(db, db.get(PurchaseRequest, rid))
        db.commit()
        assert _line(db, rid, "Iron").flags == ["price_high"]


def test_items_not_on_the_checklist_are_listed(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        pr = db.get(PurchaseRequest, rid)
        pr.lines.append(PurchaseLine(name="Torn curtain", qty=1, unit_price_estimate=60))
        db.commit()
        rep = order_doc.check_plan(db, pr)
        db.commit()
        assert rep["not_on_checklist"] == ["Torn curtain"]
        assert _line(db, rid, "Torn curtain").flags == ["not_on_checklist"]


def test_blocking_reason_follows_the_setting(client, monkeypatch):
    rep = {"missing": [{"item": "Toaster"}]}
    monkeypatch.setattr(settings, "block_approval_on_gaps", False)
    assert order_doc.blocking_reason(rep) is None
    monkeypatch.setattr(settings, "block_approval_on_gaps", True)
    assert "Toaster" in order_doc.blocking_reason(rep)
    assert order_doc.blocking_reason({"missing": []}) is None


def test_amazon_cart_uses_the_property_countrys_site(client, monkeypatch):
    monkeypatch.setattr(settings, "supported_countries", ["CA", "US"])
    for prop, host, other in ((TORONTO, "amazon.ca", "amazon.com"), (AUSTIN, "amazon.com", "amazon.ca")):
        pid, rid = _plan(client, prop)
        with SessionLocal() as db:
            lines = db.query(PurchaseLine).filter_by(request_id=rid).all()
            for n, l in enumerate(lines):             # the cart link needs an ASIN link on every Amazon item
                l.buy_store, l.buy_url = "Amazon", f"https://www.{host}/dp/B0ABCDEF{n:02d}"
            db.commit()
            amazon = [c for c in order_doc.carts(db, db.get(PurchaseRequest, rid).property) if c["store"] == "Amazon"]
            assert amazon and amazon[0]["cart_link"].startswith(f"https://www.{host}/gp/aws/cart/add.html")
            lines[0].buy_url = f"https://www.{other}/dp/B0ABCDEFGH"      # one ASIN from the wrong country's site
            db.commit()
            amazon = [c for c in order_doc.carts(db, db.get(PurchaseRequest, rid).property) if c["store"] == "Amazon"]
            assert amazon[0]["cart_link"] is None
            