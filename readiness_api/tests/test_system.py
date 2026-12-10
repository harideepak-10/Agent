"""The admin Connections page: what's switched on, and the test buttons."""
from app.config import settings
from app.routers import system
from tests.test_accounts import login


def test_connections_status(client, monkeypatch):
    admin = login("admin@example.com", "admin-pass-123")
    rows = {c["key"]: c for c in admin.get("/system/connections").json()}
    assert set(rows) == {"ai", "prices", "email", "whatsapp", "tracking", "links"}
    assert rows["ai"]["status"] == "off"          # LLM_PROVIDER=none in tests
    assert rows["links"]["status"] == "on"        # https://api.example.com
    assert rows["email"]["status"] == "off" and "SMTP_HOST" in rows["email"]["missing"]

    monkeypatch.setattr(settings, "whatsapp_token", "t")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "1")
    monkeypatch.setattr(settings, "whatsapp_template", "")
    wa = next(c for c in admin.get("/system/connections").json() if c["key"] == "whatsapp")
    assert wa["status"] == "partial" and wa["missing"] == ["WHATSAPP_TEMPLATE"]


def test_connections_are_admin_only(client):
    admin = login("admin@example.com", "admin-pass-123")
    admin.post("/users", json={"name": "Meena", "email": "meena@example.com", "password": "manager-123", "role": "manager"})
    manager = login("meena@example.com", "manager-123")
    assert manager.get("/system/connections").status_code == 403
    assert manager.post("/system/connections/email/test", json={"to": "x@example.com"}).status_code == 403


def test_test_buttons(client, monkeypatch):
    admin = login("admin@example.com", "admin-pass-123")
    assert admin.post("/system/connections/ai/test", json={}).status_code == 400
    assert admin.post("/system/connections/email/test", json={}).status_code == 422

    box = []
    monkeypatch.setattr(system, "send_email", lambda to, subject, body: box.append(to))
    r = admin.post("/system/connections/email/test", json={"to": "me@example.com"})
    assert r.status_code == 200 and box == ["me@example.com"]

    def fail(*a):
        raise system.ChannelError("SMTP login failed")
    monkeypatch.setattr(system, "send_email", fail)
    r = admin.post("/system/connections/email/test", json={"to": "me@example.com"})
    assert r.status_code == 400 and "SMTP login failed" in r.json()["detail"]
