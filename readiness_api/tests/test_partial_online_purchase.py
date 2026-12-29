"""Recording a real online order must not confirm units that were not purchased."""
import pytest

from app.db import SessionLocal
from app.models import (Channel, Finding, FindingReason, FindingStatus, Property,
                        PRStatus, PurchaseLine, PurchaseRequest, Vendor)
from app.services.order_doc import _ordered_quantities_by_type


@pytest.fixture
def approved_plan(client):
    with SessionLocal() as db:
        prop = Property(code="PARTIAL-A", name="Partial order test", country="India")
        vendor = Vendor(name="Online stores", channel=Channel.online_store)
        request = PurchaseRequest(number="PR-PARTIAL-1", property=prop, vendor=vendor,
                                  channel=Channel.online_store, status=PRStatus.approved,
                                  buy_online=True, currency="INR", group_id="partial-test",
                                  estimate_total=400, quoted_total=360, approved_by="Admin")
        for name, asin in (("Towel", "B000000001"), ("Chair", "B000000002")):
            finding = Finding(property=prop, name=name, required_qty=2, shortfall_qty=2,
                              reason=FindingReason.missing, status=FindingStatus.requested)
            request.lines.append(PurchaseLine(finding=finding, name=name, qty=2,
                                unit_price_estimate=100, unit_price_quoted=90, available=True,
                                buy_store="Amazon", buy_url=f"https://www.amazon.in/dp/{asin}"))
        db.add(request)
        db.commit()
        return request.id, prop.id, {l.name: l.id for l in request.lines}


def test_partial_purchase_records_only_ordered_units_and_tracks_remainder(client, approved_plan):
    request_id, property_id, ids = approved_plan
    endpoint = f"/purchase-requests/{request_id}/bought"
    for payload in (
        {"order_id": "", "line_quantities": {ids["Towel"]: 1}},
        {"order_id": "123", "line_quantities": {ids["Towel"]: 3}},
        {"order_id": "123", "line_quantities": {ids["Towel"]: 0.5}},
        {"order_id": "123", "line_quantities": {ids["Towel"]: 0}},
        {"order_id": "123", "line_quantities": {99999: 1}},
    ):
        response = client.post(endpoint, json=payload)
        assert response.status_code in (409, 422), response.text

    response = client.post(endpoint, json={"order_id": "123", "line_quantities": {ids["Towel"]: 1},
                                          "amount_paid": 92})
    assert response.status_code == 200, response.text
    order = response.json()
    assert order["status"] == "confirmed"
    assert order["external_order_id"] == "123"
    assert order["quoted_total"] == 92
    assert [(l["name"], l["qty"]) for l in order["lines"]] == [("Towel", 1)]

    requests = client.get("/purchase-requests", params={"property_id": property_id}).json()
    assert len(requests) == 2
    remaining = next(r for r in requests if r["status"] == "approved")
    assert remaining["group_id"] == order["group_id"]
    assert remaining["estimate_total"] == 300 and remaining["quoted_total"] == 270
    assert {l["name"]: l["qty"] for l in remaining["lines"]} == {"Towel": 1, "Chair": 2}
    pending_ids = {l["name"]: l["id"] for l in remaining["lines"]}
    plan = client.get(f"/purchase-requests/{request_id}/plan").json()
    rows = {r["name"]: r for r in plan["rows"]}
    assert rows["Towel"]["state"] == "partially_bought"
    assert (rows["Towel"]["qty"], rows["Towel"]["bought_qty"], rows["Towel"]["pending_qty"]) == (2, 1, 1)
    assert rows["Chair"]["state"] == "to_buy"

    with SessionLocal() as db:
        assert _ordered_quantities_by_type(db, db.get(Property, property_id)) == {"towel": 2, "chair": 2}

    assert client.post(endpoint, json={"order_id": "123", "line_quantities": {ids["Towel"]: 1}}).status_code == 409
    remaining_endpoint = f"/purchase-requests/{remaining['id']}/bought"
    assert client.post(remaining_endpoint, json={"order_id": "123", "line_quantities": {pending_ids["Towel"]: 1}}).status_code == 409

    def advance(pr_id, statuses):
        for status in statuses:
            result = client.post(f"/purchase-requests/{pr_id}/status", json={"status": status})
            assert result.status_code == 200, result.text

    def findings():
        with SessionLocal() as db:
            return {f.name: f.status.value for f in db.get(Property, property_id).findings}

    advance(request_id, ["dispatched", "delivered", "installed"])
    assert findings() == {"Towel": "requested", "Chair": "requested"}
    response = client.post(remaining_endpoint, json={"order_id": "456",
                           "line_quantities": {pending_ids["Towel"]: 1, pending_ids["Chair"]: 2}})
    assert response.status_code == 200, response.text
    assert findings() == {"Towel": "ordered", "Chair": "ordered"}
    advance(remaining["id"], ["dispatched", "delivered"])
    assert findings() == {"Towel": "delivered", "Chair": "delivered"}
    advance(remaining["id"], ["installed"])
    assert findings() == {"Towel": "resolved", "Chair": "resolved"}
    assert len(client.get("/purchase-requests", params={"property_id": property_id}).json()) == 2
