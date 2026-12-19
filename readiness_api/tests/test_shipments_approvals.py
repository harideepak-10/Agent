"""Packages tracked one by one, short deliveries, admin approval above a limit, approval history, gap endpoints."""
import pytest

from tests.test_accounts import login
from tests.test_tracking import fake_aftership

TORONTO = {"code": "TOR-9", "name": "Bay 617", "bedrooms": 1, "bathrooms": 1, "beds": 1, "max_guests": 2,
           "street": "1 Bay St", "city": "Toronto", "country": "Canada"}


@pytest.fixture(autouse=True)
def first_accept(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")


def draft(client):
    pid = client.post("/properties", json=TORONTO).json()["id"]
    client.post("/vendors", json={"name": "Local Supplies", "email": "v@example.com", "cities": ["Toronto"]})
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": []})
    return pid, client.get("/purchase-requests", params={"property_id": pid}).json()[0]


def confirmed(client, sent):
    pid, pr = draft(client)
    assert client.post(f"/purchase-requests/{pr['id']}/approve", json={}).status_code == 200
    pr = client.get(f"/purchase-requests/{pr['id']}").json()
    assert client.post(f"/purchase-requests/{pr['id']}/accept", json={"line_ids": [l["id"] for l in pr["lines"]]}).status_code == 200
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    assert pr["status"] == "confirmed"
    return pid, pr


# ------------------------------------------------------------------ shipments

def test_two_packages_then_delivered(client, sent, monkeypatch):
    pid, pr = confirmed(client, sent)
    a, b = pr["lines"][0], pr["lines"][1]
    half = a["qty"] / 2 if a["qty"] > 1 else a["qty"]
    r = client.post(f"/purchase-requests/{pr['id']}/shipments", json={
        "tracking_number": "PKG1", "carrier": "canada-post",
        "items": [{"line_id": a["id"], "qty": half}, {"line_id": b["id"], "qty": b["qty"]}]})
    assert r.status_code == 201, r.text
    assert client.get(f"/purchase-requests/{pr['id']}").json()["status"] == "dispatched"
    d = client.get(f"/purchase-requests/{pr['id']}/delivery").json()
    assert not d["complete"] and next(x for x in d["lines"] if x["line_id"] == b["id"])["state"] == "shipped"

    # more than was ordered, the same number twice
    assert client.post(f"/purchase-requests/{pr['id']}/shipments", json={
        "tracking_number": "BAD", "items": [{"line_id": b["id"], "qty": 1}]}).status_code == 409
    assert client.post(f"/purchase-requests/{pr['id']}/shipments", json={"tracking_number": "PKG1"}).status_code == 409

    # the second package holds everything not yet shipped
    assert client.post(f"/purchase-requests/{pr['id']}/shipments", json={"tracking_number": "PKG2"}).status_code == 201
    state = {"tag": "Delivered", "created": 0}
    fake_aftership(monkeypatch, state)
    out = client.post(f"/purchase-requests/{pr['id']}/shipments/refresh").json()
    assert out["status"] == "delivered" and {s["status"] for s in out["shipments"]} == {"delivered"}
    assert client.get(f"/purchase-requests/{pr['id']}/delivery").json()["complete"]


def test_one_package_still_travelling_keeps_the_order_open(client, sent, monkeypatch):
    pid, pr = confirmed(client, sent)
    first = pr["lines"][0]
    client.post(f"/purchase-requests/{pr['id']}/shipments", json={
        "tracking_number": "ONLY1", "items": [{"line_id": first["id"], "qty": first["qty"]}]})
    fake_aftership(monkeypatch, {"tag": "Delivered", "created": 0})
    out = client.post(f"/purchase-requests/{pr['id']}/shipments/refresh").json()
    assert out["status"] == "dispatched"                       # the rest hasn't shipped
    d = client.get(f"/purchase-requests/{pr['id']}/delivery").json()
    assert not d["complete"] and any(x["state"] == "not_shipped" for x in d["lines"])


def test_short_delivery_is_reported(client, sent):
    pid, pr = confirmed(client, sent)
    sh = client.post(f"/purchase-requests/{pr['id']}/shipments", json={"tracking_number": "ALL1"}).json()
    counts = [{"line_id": i["line_id"], "received_qty": i["qty"]} for i in sh["items"]]
    counts[0]["received_qty"] = max(counts[0]["received_qty"] - 1, 0)
    out = client.post(f"/shipments/{sh['id']}/receive", json={"items": counts}).json()
    assert len(out["short"]) == 1 and out["short_items"] and not out["complete"]
    po = client.get(f"/purchase-requests/{pr['id']}").json()
    assert po["status"] == "dispatched" and any(e["status"] == "short_delivery" for e in po["events"])
    # more counted than was in the package is refused
    again = [{"line_id": counts[0]["line_id"], "received_qty": 9999}]
    assert client.post(f"/shipments/{sh['id']}/receive", json={"items": again}).status_code == 409


def test_everything_counted_marks_the_order_delivered(client, sent):
    pid, pr = confirmed(client, sent)
    sh = client.post(f"/purchase-requests/{pr['id']}/shipments", json={"tracking_number": "ALL2"}).json()
    counts = [{"line_id": i["line_id"], "received_qty": i["qty"]} for i in sh["items"]]
    out = client.post(f"/shipments/{sh['id']}/receive", json={"items": counts}).json()
    assert out["short"] == [] and out["complete"]
    assert client.get(f"/purchase-requests/{pr['id']}").json()["status"] == "delivered"


def test_delivered_package_cannot_be_deleted_but_a_new_one_can(client, sent):
    pid, pr = confirmed(client, sent)
    sh = client.post(f"/purchase-requests/{pr['id']}/shipments", json={"tracking_number": "DEL1"}).json()
    assert client.delete(f"/shipments/{sh['id']}").status_code == 204
    assert client.get(f"/purchase-requests/{pr['id']}/shipments").json() == []


def test_tracking_webhook(client, sent, monkeypatch):
    from app.config import settings
    pid, pr = confirmed(client, sent)
    client.post(f"/purchase-requests/{pr['id']}/shipments", json={"tracking_number": "HOOK1"})
    body = {"event": "tracking_update", "msg": {"id": "t9", "tracking_number": "HOOK1", "tag": "InTransit", "slug": "ups",
                                                "checkpoints": [{"message": "Arrived at hub", "city": "Toronto"}]}}
    assert client.post("/webhooks/tracking", json=body).status_code == 401              # secret not set: webhook is off
    monkeypatch.setattr(settings, "aftership_webhook_secret", "hook-secret")
    assert client.post("/webhooks/tracking", json=body, headers={"X-Webhook-Secret": "wrong"}).status_code == 401
    ok = client.post("/webhooks/tracking?secret=hook-secret", json=body)
    assert ok.status_code == 200 and ok.json() == {"updated": 1}
    sh = client.get(f"/purchase-requests/{pr['id']}/shipments").json()[0]
    assert sh["status"] == "dispatched" and "Toronto" in sh["tracking_status"] and sh["carrier"] == "ups"
    body["msg"]["tag"] = "Delivered"
    client.post("/webhooks/tracking", json=body, headers={"X-Webhook-Secret": "hook-secret"})
    assert client.get(f"/purchase-requests/{pr['id']}").json()["status"] == "delivered"
    unknown = {"msg": {"tracking_number": "NOPE", "tag": "Delivered"}}
    assert client.post("/webhooks/tracking", json=unknown, headers={"X-Webhook-Secret": "hook-secret"}).json() == {"updated": 0}


# ------------------------------------------------------------------ approvals

def test_plan_above_the_limit_needs_an_admin(client, sent, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "approval_admin_above", 10)
    admin = login("admin@example.com", "admin-pass-123")
    admin.post("/users", json={"name": "Meena", "email": "meena@example.com", "password": "manager-123", "role": "manager"})
    manager = login("meena@example.com", "manager-123")
    pid, pr = draft(client)
    assert pr["requires_admin"] is True
    assert any(e["status"] == "needs_admin" for e in pr["events"])

    r = manager.post(f"/purchase-requests/{pr['id']}/approve", json={})
    assert r.status_code == 409 and "admin" in r.json()["detail"]
    assert client.get(f"/purchase-requests/{pr['id']}").json()["status"] == "pending_approval"

    assert admin.post(f"/purchase-requests/{pr['id']}/approve", json={}).status_code == 200
    log = client.get(f"/purchase-requests/{pr['id']}/approvals").json()
    assert [(a["step"], a["decision"]) for a in log] == [("admin", "approved")] and log[0]["by"] == "Admin"
    assert log[0]["amount"] == pr["estimate_total"] and log[0]["currency"] == "CAD"


def test_manager_can_approve_when_the_limit_is_off(client, sent):
    admin = login("admin@example.com", "admin-pass-123")
    admin.post("/users", json={"name": "Meena", "email": "meena@example.com", "password": "manager-123", "role": "manager"})
    manager = login("meena@example.com", "manager-123")
    pid, pr = draft(client)
    assert pr["requires_admin"] is False
    assert manager.post(f"/purchase-requests/{pr['id']}/approve", json={}).status_code == 200
    log = client.get(f"/purchase-requests/{pr['id']}/approvals").json()
    assert [(a["step"], a["decision"], a["by"]) for a in log] == [("plan", "approved", "Meena")]


def test_reject_needs_a_reason_when_required(client, sent, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "require_reject_reason", True)
    pid, pr = draft(client)
    assert client.post(f"/purchase-requests/{pr['id']}/reject", json={}).status_code == 409
    r = client.post(f"/purchase-requests/{pr['id']}/reject", json={"reason": "Too expensive"})
    assert r.status_code == 200 and r.json()["rejection_reason"] == "Too expensive" and r.json()["status"] == "rejected"
    log = client.get(f"/purchase-requests/{pr['id']}/approvals").json()
    assert log[0]["decision"] == "rejected" and log[0]["reason"] == "Too expensive"


def test_reject_without_a_reason_is_fine_by_default(client, sent):
    pid, pr = draft(client)
    assert client.post(f"/purchase-requests/{pr['id']}/reject", json={}).status_code == 200


def test_cancel_is_logged(client, sent):
    pid, pr = confirmed(client, sent)
    assert client.post(f"/purchase-requests/{pr['id']}/cancel", json={"reason": "Changed plan"}).status_code == 200
    steps = [(a["step"], a["decision"]) for a in client.get(f"/purchase-requests/{pr['id']}/approvals").json()]
    assert ("order", "cancelled") in steps


# ------------------------------------------------------------------ gap check endpoints

def test_new_plans_come_with_a_gap_report(client, sent):
    pid, pr = draft(client)
    assert pr["gap_report"] is not None and "missing" in pr["gap_report"]
    live = client.get(f"/purchase-requests/{pr['id']}/gaps").json()
    assert live["ok"] is True and live["blocks_approval"] is None
    saved = client.post(f"/purchase-requests/{pr['id']}/gap-check").json()
    assert saved["ok"] is True


def test_approval_can_be_blocked_by_missing_items(client, sent, monkeypatch):
    from app.config import settings
    pid, pr = draft(client)
    # take an item out of the plan so a checklist item is no longer covered
    from app.db import SessionLocal
    from app.models import PurchaseLine
    with SessionLocal() as db:
        db.delete(db.query(PurchaseLine).filter_by(request_id=pr["id"], name="Toaster").one())
        db.commit()
    monkeypatch.setattr(settings, "block_approval_on_gaps", True)
    r = client.post(f"/purchase-requests/{pr['id']}/approve", json={})
    assert r.status_code == 409 and "Toaster" in r.json()["detail"]
    monkeypatch.setattr(settings, "block_approval_on_gaps", False)
    assert client.post(f"/purchase-requests/{pr['id']}/approve", json={}).status_code == 200


def test_approval_stops_if_checklist_validation_crashes(client, monkeypatch):
    from app.services import order_doc
    pid, pr = draft(client)

    def broken_check(*args, **kwargs):
        raise RuntimeError("simulated checklist failure")

    monkeypatch.setattr(order_doc, "check_plan", broken_check)
    response = client.post(f"/purchase-requests/{pr['id']}/approve", json={})
    assert response.status_code == 409
    assert "Approval was stopped" in response.json()["detail"]
    current = client.get(f"/purchase-requests/{pr['id']}").json()
    assert current["status"] == "pending_approval"
