"""The 12-step checklist from signed agreement to live listing."""
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from tests.test_shipments_approvals import TORONTO


@pytest.fixture(autouse=True)
def manual_start(monkeypatch):
    """These tests are about the checklist itself, so a new property starts without one (the old behaviour).
    The automatic start is tested in test_automation.py."""
    monkeypatch.setattr(settings, "auto_start_onboarding", False)


def new_property(client):
    return client.post("/properties", json=TORONTO).json()["id"]


def test_start_gives_twelve_steps_and_is_safe_to_repeat(client):
    pid = new_property(client)
    assert client.get(f"/properties/{pid}/onboarding").json()["started"] is False
    out = client.post(f"/properties/{pid}/onboarding/start", json={}).json()
    assert out["total"] == 12 and out["done"] == 0 and out["next_step"]["key"] == "agreement" and not out["live"]
    again = client.post(f"/properties/{pid}/onboarding/start", json={}).json()
    assert again["total"] == 12


def test_go_live_needs_every_other_step_finished(client):
    pid = new_property(client)
    client.post(f"/properties/{pid}/onboarding/start", json={})
    r = client.patch(f"/properties/{pid}/onboarding/go_live", json={"status": "done"})
    assert r.status_code == 409 and "Still open" in r.json()["detail"]
    keys = [s["key"] for s in client.get(f"/properties/{pid}/onboarding").json()["steps"] if s["key"] != "go_live"]
    for k in keys:
        assert client.patch(f"/properties/{pid}/onboarding/{k}", json={"status": "skipped" if k == "licence" else "done"}).status_code == 200
    out = client.patch(f"/properties/{pid}/onboarding/go_live", json={"status": "done", "notes": "Checked by Priya"}).json()
    assert out["live"] and out["percent"] == 100 and out["next_step"] is None
    step = next(s for s in out["steps"] if s["key"] == "go_live")
    assert step["completed_by"] == "API integration" and step["notes"] == "Checked by Priya"


def test_reopening_a_step_clears_its_completion(client):
    pid = new_property(client)
    client.post(f"/properties/{pid}/onboarding/start", json={})
    client.patch(f"/properties/{pid}/onboarding/licence", json={"status": "done"})
    out = client.patch(f"/properties/{pid}/onboarding/licence", json={"status": "blocked", "notes": "Waiting on the city"}).json()
    step = next(s for s in out["steps"] if s["key"] == "licence")
    assert step["completed_at"] is None and step["status"] == "blocked" and out["blocked"] == ["licence"]


def test_owner_and_due_date_can_be_changed_and_unknown_things_are_refused(client):
    pid = new_property(client)
    client.post(f"/properties/{pid}/onboarding/start", json={"owners": {"photography": "Sam"}})
    out = client.patch(f"/properties/{pid}/onboarding/photography", json={"owner": "Priya", "due_date": "2027-01-15T00:00:00Z"}).json()
    step = next(s for s in out["steps"] if s["key"] == "photography")
    assert step["owner"] == "Priya" and step["due_date"].startswith("2027-01-15")
    assert client.patch(f"/properties/{pid}/onboarding/nonsense", json={"status": "done"}).status_code == 409
    assert client.patch(f"/properties/{pid}/onboarding/licence", json={"status": "finished"}).status_code == 422


def test_overdue_steps_are_flagged_and_reminded_once(client):
    pid = new_property(client)
    start = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    out = client.post(f"/properties/{pid}/onboarding/start", json={"start": start}).json()
    assert "agreement" in out["overdue"] and "go_live" in out["overdue"]
    rows = client.get("/onboarding/overdue").json()
    assert {r["key"] for r in rows} == set(out["overdue"]) and rows[0]["property"] == "Bay 617"

    from app.db import SessionLocal
    from app.services import reminders
    with SessionLocal() as db:
        first = reminders.run(db)
        db.commit()
    assert first["onboarding"] == len(out["overdue"])
    with SessionLocal() as db:
        assert reminders.run(db)["onboarding"] == 0            # each reminder is sent once


def test_a_step_not_yet_due_is_not_overdue(client):
    pid = new_property(client)
    out = client.post(f"/properties/{pid}/onboarding/start", json={}).json()
    assert out["overdue"] == []


def test_inspection_step_is_ticked_off_by_the_app(client):
    pid = new_property(client)
    client.post(f"/properties/{pid}/onboarding/start", json={})
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": []})
    step = next(s for s in client.get(f"/properties/{pid}/onboarding").json()["steps"] if s["key"] == "inspection")
    assert step["status"] == "done" and step["completed_by"] == "system"
    