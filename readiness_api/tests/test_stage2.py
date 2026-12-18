
"""Notifications, reminders, re-inspections and the AI looking at photos."""
import io
from datetime import datetime, timedelta, timezone

from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.models import Inspection, PurchaseRequest
from app.routers import inspections as insp_router
from tests.test_accounts import login
from tests.test_flow import VILLA, checklist, full_inspection


def _ordered(client, vendor_email="shop@example.com"):
    """A property with one approved request out with a vendor. Returns (property id, request, vendor token)."""
    pid = client.post("/properties", json=VILLA).json()["id"]
    client.post("/vendors", json={
        "name": "Goa Home Supplies",
        "email": vendor_email,
        "channel": "email",
        "categories": ["*"],
        "cities": ["toronto"],
    })
    cl = checklist(client, pid)
    insp = client.post(
        f"/properties/{pid}/inspections",
        json={
            "inspector_name": "Anu",
            "items": full_inspection(cl, kettle=(0, 0)),
        },
    ).json()
    client.post(f"/inspections/{insp['id']}/submit")
    pr = client.get(
        "/purchase-requests",
        params={"property_id": pid},
    ).json()[0]
    pr = client.post(
        f"/purchase-requests/{pr['id']}/approve",
        json={},
    ).json()
    return pid, pr, pr["vendor_link"].rsplit("/", 1)[1]


def _shift(model, id_, **fields):
    """Move times into the past, as if days went by."""
    with SessionLocal() as db:
        row = db.get(model, id_)
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()


def _titles(client):
    return [
        n["title"]
        for n in client.get("/notifications").json()["items"]
    ]


def test_events_become_notifications_and_can_be_marked_read(
    client, sent, monkeypatch
):
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")
    pid, pr, token = _ordered(client)

    titles = _titles(client)
    assert any(t.startswith("Inspection of Sea Breeze") for t in titles)

    view = client.get(f"/vendor/r/{token}/data").json()
    client.post(
        f"/vendor/r/{token}/accept",
        json={"line_ids": [l["id"] for l in view["lines"]]},
    )
    assert any(
        "accepted" in t and "Confirm the order" in t
        for t in _titles(client)
    )

    before = len(_titles(client))
    client.post(
        f"/purchase-requests/{pr['id']}/approve",
        json={},
    )  # the team confirming: no notification
    assert len(_titles(client)) == before

    # Vendor must dispatch the order before marking it delivered.
    client.post(
        f"/vendor/r/{token}/status",
        json={"status": "dispatched"},
    )
    client.post(
        f"/vendor/r/{token}/status",
        json={"status": "delivered"},
    )
    assert any("was delivered" in t for t in _titles(client))

    admin = login("admin@example.com", "admin-pass-123")
    assert admin.get("/notifications/unread").json()["unread"] > 0

    admin.post("/notifications/seen")
    assert admin.get("/notifications/unread").json()["unread"] == 0
    assert not any(
        n["unread"]
        for n in admin.get("/notifications").json()["items"]
    )

    # Inspectors only see notifications meant for everyone.
    admin.post(
        "/users",
        json={
            "name": "Anu",
            "email": "anu@example.com",
            "password": "inspect-123",
            "role": "inspector",
        },
    )
    inspector = login("anu@example.com", "inspect-123")
    assert inspector.get("/notifications").json()["items"] == []

    client.post(
        f"/purchase-requests/{pr['id']}/status",
        json={"status": "installed", "actor": "Anu"},
    )
    assert [
        n["title"]
        for n in inspector.get("/notifications").json()["items"]
    ] == ["Sea Breeze is guest-ready"]


def test_reminders(client, sent, monkeypatch):
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")
    pid, pr, token = _ordered(client)

    run = lambda: client.post("/system/reminders/run").json()  # noqa: E731

    assert run()["vendor"] == 0  # too soon

    _shift(
        PurchaseRequest,
        pr["id"],
        sent_at=datetime.now(timezone.utc) - timedelta(hours=30),
    )
    n = len(sent)
    assert run()["vendor"] == 1
    assert sent[n][2].startswith("Reminder: Purchase request")
    assert run()["vendor"] == 0  # only once

    # A second plan that nobody approves.
    other = client.post(
        "/properties",
        json={**VILLA, "code": "GOA-0200", "name": "Palm Villa"},
    ).json()["id"]

    insp = client.post(
        f"/properties/{other}/inspections",
        json={
            "inspector_name": "Anu",
            "items": full_inspection(
                checklist(client, other),
                kettle=(0, 0),
            ),
        },
    ).json()
    client.post(f"/inspections/{insp['id']}/submit")

    waiting = client.get(
        "/purchase-requests",
        params={"property_id": other},
    ).json()[0]

    _shift(
        PurchaseRequest,
        waiting["id"],
        created_at=datetime.now(timezone.utc) - timedelta(days=2),
    )

    assert run()["approval"] == 1
    assert run()["approval"] == 0
    assert any(
        "still waiting for approval" in t
        for t in _titles(client)
    )


def test_reinspection_due(client, sent, monkeypatch):
    pid = client.post("/properties", json=VILLA).json()["id"]
    cl = checklist(client, pid)

    insp = client.post(
        f"/properties/{pid}/inspections",
        json={
            "inspector_name": "Anu",
            "items": full_inspection(cl),
        },
    ).json()
    client.post(f"/inspections/{insp['id']}/submit")

    p = client.get(f"/properties/{pid}").json()
    assert p["stage"] == "ready"
    assert p["reinspect_default_days"] == 90

    due = datetime.fromisoformat(p["next_inspection_due"])
    assert (
        timedelta(days=89)
        < due - datetime.now(timezone.utc)
        <= timedelta(days=90)
    )
    assert client.post("/system/reminders/run").json()["reinspect"] == 0

    _shift(
        Inspection,
        insp["id"],
        inspected_at=datetime.now(timezone.utc) - timedelta(days=100),
    )

    assert client.post("/system/reminders/run").json()["reinspect"] == 1
    assert client.post("/system/reminders/run").json()["reinspect"] == 0
    assert "Sea Breeze is due for an inspection" in _titles(client)

    # This property is never re-inspected.
    client.patch(
        f"/properties/{pid}",
        json={"reinspect_every_days": 0},
    )
    assert client.get(
        f"/properties/{pid}"
    ).json()["next_inspection_due"] is None

    client.patch(
        f"/properties/{pid}",
        json={"reinspect_every_days": 365},
    )
    assert client.get(
        f"/properties/{pid}"
    ).json()["next_inspection_due"] is not None


def _jpeg():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 180, 150)).save(out, "JPEG")
    return out.getvalue()


def test_ai_looks_at_inspection_photos(client, monkeypatch):
    seen = {}

    class FakeVisionLLM:
        supports_images = True

        def complete_json(self, system, user, images=None):
            seen["images"], seen["system"] = images, system
            return {
                "summary": "Sofa needs a new cover.",
                "extra_findings": [
                    {
                        "name": "Sofa cover",
                        "category": "Furniture",
                        "qty": 1,
                        "detail": "Photo 1: large stain",
                        "estimated_unit_price": 2500,
                    }
                ],
            }

    monkeypatch.setattr(
        insp_router,
        "get_llm",
        lambda: FakeVisionLLM(),
    )

    pid = client.post("/properties", json=VILLA).json()["id"]

    insp = client.post(
        f"/properties/{pid}/inspections",
        json={
            "inspector_name": "A",
            "submit": False,
            "items": full_inspection(checklist(client, pid)),
        },
    ).json()  # no notes at all

    client.post(
        f"/inspections/{insp['id']}/photos",
        files={
            "file": ("s.jpg", _jpeg(), "image/jpeg"),
        },
        data={"caption": "living room sofa"},
    )

    out = client.post(
        f"/inspections/{insp['id']}/submit"
    ).json()

    assert out["ai_used"]
    assert len(seen["images"]) == 1
    assert seen["images"][0][0] == "image/jpeg"
    assert seen["images"][0][2] == "Photo 1 (living room sofa):"
    assert "photos" in seen["system"]

    assert [
        f["detail"]
        for f in out["findings"]
        if f["source"] == "ai"
    ] == ["Photo 1: large stain"]
