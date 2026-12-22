"""Courier tracking (AfterShip) for online purchases: Refresh moves the order along."""
import httpx

from tests.test_compare import by_vendor, fake_ai, setup


def fake_aftership(monkeypatch, state):
    import app.services.tracking as tr
    from app.config import settings
    monkeypatch.setattr(settings, "aftership_api_key", "k")

    def handler(req: httpx.Request):
        assert req.headers["as-api-key"] == "k"
        if req.method == "POST":
            state["created"] += 1
            return httpx.Response(201, json={"meta": {"code": 201}, "data": {"id": "t1", "tag": "InfoReceived", "slug": "ekart"}})
        tag = state["tag"]
        return httpx.Response(200, json={"meta": {"code": 200}, "data": {
            "id": "t1", "tag": tag, "slug": "ekart", "courier_estimated_delivery_date": {"estimated_delivery_date": "2026-12-08"},
            "checkpoints": [{"message": "Shipment reached hub", "city": "Panaji"}] if tag != "InfoReceived" else []}})
    monkeypatch.setattr(tr, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler),
                                                           base_url="https://api.aftership.com/tracking/2025-07",
                                                           headers={"as-api-key": "k"}))



def choose_kettle_online(client, pid, pr):
    plan = client.get(f"/purchase-requests/{pr['id']}/plan").json()
    kettle = next(o for o in plan["offers"] if o["name"] == "Electric kettle (1.7 L)")
    iron = next(o for o in plan["offers"] if o["name"] == "Iron")
    result = client.post(
        f"/purchase-requests/{pr['id']}/decide",
        json={"choices": {kettle["key"]: "online:Amazon", iron["key"]: "none"}},
    )
    assert result.status_code == 200, result.text
    return next(
        p for p in client.get("/purchase-requests", params={"property_id": pid}).json()
        if p["buy_online"]
    )


def test_refresh_tracks_online_order_to_delivered(client, sent, monkeypatch):
    fake_ai(monkeypatch)
    pid = setup(client, vendors=())                      # no vendor: kettle bought online
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    pr = choose_kettle_online(client, pid, pr)
    pr = client.post(f"/purchase-requests/{pr['id']}/bought", json={"order_id": "OD123", "tracking_number": "FMPC123"}).json()
    assert pr["status"] == "confirmed"

    # no key yet
    r = client.post(f"/purchase-requests/{pr['id']}/track")
    assert r.status_code == 409 and "AFTERSHIP_API_KEY" in r.json()["detail"]

    state = {"tag": "InfoReceived", "created": 0}
    fake_aftership(monkeypatch, state)
    pr = client.post(f"/purchase-requests/{pr['id']}/track").json()
    assert pr["status"] == "confirmed" and pr["tracking_status"].startswith("Label created") and pr["carrier"] == "ekart"
    state["tag"] = "InTransit"
    pr = client.post(f"/purchase-requests/{pr['id']}/track").json()
    assert pr["status"] == "dispatched" and "Panaji" in pr["tracking_status"] and pr["eta"] == "2026-12-08"
    state["tag"] = "Delivered"
    pr = client.post(f"/purchase-requests/{pr['id']}/track").json()
    assert pr["status"] == "delivered" and state["created"] == 1          # registered once, then fetched by id
    findings = client.get(f"/properties/{pid}/findings").json()
    assert next(f for f in findings if f["name"] == "Electric kettle (1.7 L)")["status"] == "delivered"


def test_refresh_all_background(client, sent, monkeypatch):
    fake_ai(monkeypatch)
    pid = setup(client, vendors=())
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    pr = choose_kettle_online(client, pid, pr)
    client.post(f"/purchase-requests/{pr['id']}/bought", json={"tracking_number": "FMPC9"})
    fake_aftership(monkeypatch, {"tag": "OutForDelivery", "created": 0})
    from app.db import SessionLocal
    from app.services.tracking import refresh_all
    with SessionLocal() as db:
        assert refresh_all(db) == 1
    assert client.get(f"/purchase-requests/{pr['id']}").json()["status"] == "dispatched"


def test_tracking_agent_off_pauses_background_and_webhook(client, sent, monkeypatch):
    fake_ai(monkeypatch)
    pid = setup(client, vendors=())
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    pr = choose_kettle_online(client, pid, pr)
    client.post(f"/purchase-requests/{pr['id']}/bought", json={"tracking_number": "FMPC-OFF"})

    from app.db import SessionLocal
    from app.services.tracking import refresh_all, set_agent_enabled
    with SessionLocal() as db:
        set_agent_enabled(db, False)
        db.commit()
        assert refresh_all(db) == 0

    # A webhook is ignored while disabled, so it cannot silently advance the order.
    from app.models import PurchaseRequest
    with SessionLocal() as db:
        target = db.get(PurchaseRequest, pr["id"])
        before = target.status
        assert __import__("app.services.tracking", fromlist=["handle_update"]).handle_update(
            db, {"tracking": {"tracking_number": "FMPC-OFF", "tag": "Delivered"}}
        ) == []
        assert target.status == before
