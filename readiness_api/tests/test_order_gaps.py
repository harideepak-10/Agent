"""Gap check before approval (missing, duplicates, not on the checklist) and per-country Amazon cart links."""
import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import CatalogItem, Property, PurchaseLine, PurchaseRequest, QtyRule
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


def _add_request_with_line(db, first, line, *, number, group_id, qty):
    """Create another live request for the same property and one matching line."""
    other = PurchaseRequest(
        number=number,
        property_id=first.property_id,
        vendor_id=first.vendor_id,
        channel=first.channel,
        status=first.status,
        currency=first.currency,
        group_id=group_id,
    )
    other.lines.append(PurchaseLine(
        name=line.name,
        qty=qty,
        finding_id=line.finding_id,
        unit_price_estimate=line.unit_price_estimate,
    ))
    db.add(other)
    db.flush()
    return other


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
        assert [d["item"] for d in rep["duplicates"]] == ["Toaster"]
        assert "PR-X-1" in rep["duplicates"][0]["reason"]
        assert "duplicate" in _line(db, rid, "Toaster").flags
        assert _line(db, rid, "Iron").flags in (None, [])


def test_old_flags_are_kept_and_cleared_flags_go(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        iron = _line(db, rid, "Iron")
        iron.flags = ["price_high", "duplicate"]  # duplicate is stale; nothing is doubled now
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


def test_partial_order_reports_only_the_remaining_quantity(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        pr = db.get(PurchaseRequest, rid)
        prop = db.get(Property, pr.property_id)
        toaster = _line(db, rid, "Toaster")
        assert toaster.finding is not None and toaster.finding.catalog_item is not None

        catalog_item = toaster.finding.catalog_item
        catalog_item.qty_rule = QtyRule.fixed
        catalog_item.qty = 4
        toaster.qty = 2
        db.commit()

        doc = order_doc.order_document(db, prop)
        missing = next(item for item in doc["not_ordered"] if item["item"] == "Toaster")
        assert missing["qty"] == 2


def test_fully_ordered_quantity_is_not_reported_as_missing(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        pr = db.get(PurchaseRequest, rid)
        prop = db.get(Property, pr.property_id)
        toaster = _line(db, rid, "Toaster")
        assert toaster.finding is not None and toaster.finding.catalog_item is not None

        catalog_item = toaster.finding.catalog_item
        catalog_item.qty_rule = QtyRule.fixed
        catalog_item.qty = 4
        toaster.qty = 4
        db.commit()

        doc = order_doc.order_document(db, prop)
        assert all(item["item"] != "Toaster" for item in doc["not_ordered"])


def test_vendor_alternatives_in_the_same_group_are_counted_once(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        first = db.get(PurchaseRequest, rid)
        toaster = _line(db, rid, "Toaster")
        first.group_id = "shared-toaster-plan"
        toaster.qty = 2
        _add_request_with_line(
            db, first, toaster, number="PR-ALT-1", group_id="shared-toaster-plan", qty=2
        )
        db.commit()

        totals = order_doc._ordered_quantities_by_type(db, first.property)
        catalog_item = toaster.finding.catalog_item if toaster.finding else None
        type_key = (catalog_item.item_type or catalog_item.name if catalog_item else toaster.name).strip().lower()
        assert totals[type_key] == 2


def test_separate_purchase_groups_are_counted_independently(client):
    _, rid = _plan(client, TORONTO)
    with SessionLocal() as db:
        first = db.get(PurchaseRequest, rid)
        toaster = _line(db, rid, "Toaster")
        first.group_id = "first-toaster-plan"
        toaster.qty = 2
        _add_request_with_line(
            db, first, toaster, number="PR-OTHER-1", group_id="second-toaster-plan", qty=1
        )
        db.commit()

        totals = order_doc._ordered_quantities_by_type(db, first.property)
        catalog_item = toaster.finding.catalog_item if toaster.finding else None
        type_key = (catalog_item.item_type or catalog_item.name if catalog_item else toaster.name).strip().lower()
        assert totals[type_key] == 3


@pytest.mark.parametrize("quantity", ["0", "-1", "NaN", "inf"])
def test_catalog_import_rejects_non_positive_or_non_finite_quantities(client, quantity):
    with SessionLocal() as db:
        result = order_doc.import_catalog(
            db,
            f"name,price,qty\nInvalid Quantity {quantity},25,{quantity}\n",
        )
        assert result["created"] == 0
        assert len(result["errors"]) == 1
        assert "qty must be above 0" in result["errors"][0]
        assert db.query(CatalogItem).filter_by(name=f"Invalid Quantity {quantity}").first() is None


def test_amazon_cart_uses_the_property_countrys_site(client, monkeypatch):
    monkeypatch.setattr(settings, "supported_countries", ["CA", "US"])
    for prop, host, other in ((TORONTO, "amazon.ca", "amazon.com"), (AUSTIN, "amazon.com", "amazon.ca")):
        pid, rid = _plan(client, prop)
        with SessionLocal() as db:
            lines = db.query(PurchaseLine).filter_by(request_id=rid).all()
            for n, line in enumerate(lines):  # cart link needs an ASIN link on every Amazon item
                line.buy_store, line.buy_url = "Amazon", f"https://www.{host}/dp/B0ABCDEF{n:02d}"
            db.commit()
            amazon = [c for c in order_doc.carts(db, db.get(PurchaseRequest, rid).property) if c["store"] == "Amazon"]
            assert amazon and amazon[0]["cart_link"].startswith(f"https://www.{host}/gp/aws/cart/add.html")
            lines[0].buy_url = f"https://www.{other}/dp/B0ABCDEFGH"  # one ASIN from the wrong country's site
            db.commit()
            amazon = [c for c in order_doc.carts(db, db.get(PurchaseRequest, rid).property) if c["store"] == "Amazon"]
            assert amazon[0]["cart_link"] is None
