"""Supplies & readiness flow: find gaps → order → approve → track → install → ready."""
import pytest

from app.agent import PropertyDataCollectionAgent
from app.config import settings
from app.readiness.service import ReadinessService
from app.store import SessionStore

PROPERTY = {
    "property_name": "Sea Breeze", "property_type": "villa", "bedrooms": 3, "bathrooms": 2, "beds": 4,
    "max_guests": 8, "street": "12 Beach Rd", "city": "Goa", "state": "Goa", "postal_code": "403001",
    "country": "India", "owner_name": "Ravi", "owner_email": "ravi@example.com", "owner_phone": "+91 98765 43210",
    "amenities": ["pool", "kitchen", "wifi"], "check_in_time": "15:00", "check_out_time": "11:00",
    "smoking_allowed": False, "pets_allowed": True, "parties_allowed": False,
    "checkin_method": "lockbox", "access_instructions": "Lockbox at gate", "wifi_network": "x", "wifi_password": "y",
    "parking_available": False, "smoke_detector": True, "co_detector": False, "fire_extinguisher": True,
    "first_aid_kit": True, "cleaning_provider": "our_team", "linen_sets_count": 4, "towel_sets_count": 6,
    "kitchen_basics": True, "toiletries_stocked": False, "photo_urls": ["https://example.com/p.jpg"],
}


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "supplier", "demo")
    monkeypatch.setattr(settings, "auto_approve_limit", 0.0)
    store = SessionStore(str(tmp_path / "r.db"))
    agent = PropertyDataCollectionAgent(store, llm=None)
    return ReadinessService(store, agent), agent


def _items(ov):
    return {i["key"]: i for i in ov["items"]}


def test_detects_gaps(svc):
    rs, agent = svc
    sid = agent.start("P1", prefill=PROPERTY).session_id
    items = _items(rs.overview(sid))
    assert items["co_detector"]["missing"] == 1
    assert items["bed_linen_set"]["need"] == 8 and items["bed_linen_set"]["missing"] == 4
    assert items["towel_set"]["missing"] == 10
    assert items["toiletries_kit"]["status"] == "missing"
    assert items["smoke_detector"]["status"] == "ok"
    assert items["smart_lockbox"]["status"] == "not_needed"
    assert rs.overview(sid)["stage"] == "needs_order"


def test_unknown_until_owner_answers(svc):
    rs, agent = svc
    sid = agent.start("P2").session_id
    ov = rs.overview(sid)
    assert ov["stage"] == "collecting_details"
    assert _items(ov)["co_detector"]["status"] == "waiting_for_owner"


def test_full_demo_flow(svc, monkeypatch):
    rs, agent = svc
    sid = agent.start("P3", prefill=PROPERTY).session_id
    order = rs.create_order(sid)
    assert {l["item_key"] for l in order["lines"]} == {"co_detector", "bed_linen_set", "towel_set", "toiletries_kit"}
    assert order["total"] == 2200 + 4 * 1600 + 10 * 700 + 1500
    assert rs.overview(sid)["stage"] == "awaiting_approval"
    with pytest.raises(ValueError):
        rs.create_order(sid)                      # nothing left that isn't already on order

    order = rs.approve(order["id"])
    assert order["status"] == "placed" and order["tracking_number"]
    assert rs.overview(sid)["stage"] == "in_transit"

    monkeypatch.setattr(settings, "demo_shipping_step_seconds", 0.0001)
    order = rs.refresh(order["id"])
    assert order["status"] == "delivered"
    assert [e["status"] for e in order["events"]][-1] == "delivered"
    assert rs.overview(sid)["stage"] == "awaiting_install"

    rs.mark_installed(order["id"])
    ov = rs.overview(sid)
    assert all(i["status"] in ("ok", "not_needed") for i in ov["items"])
    assert ov["stage"] == "ready_to_list"


def test_manual_supplier_and_tracking(svc, monkeypatch):
    rs, agent = svc
    monkeypatch.setattr(settings, "supplier", "manual")
    sid = agent.start("P4", prefill=PROPERTY).session_id
    o = rs.approve(rs.create_order(sid)["id"])
    assert o["status"] == "approved"
    o = rs.update_tracking(o["id"], status="shipped", carrier="BlueDart", tracking_number="BD123")
    assert o["carrier"] == "BlueDart"
    with pytest.raises(ValueError):
        rs.mark_installed(o["id"])                # not delivered yet
    rs.update_tracking(o["id"], status="delivered")
    rs.mark_installed(o["id"])
    assert rs.overview(sid)["stage"] == "ready_to_list"


def test_auto_approve_under_limit(svc, monkeypatch):
    rs, agent = svc
    monkeypatch.setattr(settings, "auto_approve_limit", 100000.0)
    sid = agent.start("P5", prefill=PROPERTY).session_id
    assert rs.create_order(sid)["status"] == "placed"


def test_cancel(svc):
    rs, agent = svc
    sid = agent.start("P6", prefill=PROPERTY).session_id
    o = rs.cancel(rs.create_order(sid)["id"])
    assert o["status"] == "cancelled"
    assert rs.overview(sid)["stage"] == "needs_order"
