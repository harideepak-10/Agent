import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["API_KEYS"] = "test-key"
os.environ["LLM_PROVIDER"] = "none"
os.environ["STORE_WEBHOOK_SECRET"] = "whsec"
os.environ["PUBLIC_BASE_URL"] = "https://api.example.com"
os.environ["ADMIN_EMAIL"] = "admin@example.com"
os.environ["ADMIN_PASSWORD"] = "admin-pass-123"
os.environ["JWT_SECRET"] = "test-secret-that-is-long-enough-for-hs256"

import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:                      # so start-up builds the tables again from the migrations
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    with TestClient(app, headers={"X-API-Key": "test-key"}) as c:
        yield c


@pytest.fixture
def sent(monkeypatch):
    """Capture outgoing vendor emails / WhatsApp messages instead of sending them."""
    box = []
    from app.services import procurement
    monkeypatch.setattr(procurement, "send_email", lambda to, subject, body: box.append(("email", to, subject, body)))
    monkeypatch.setattr(procurement, "send_whatsapp", lambda to, text, params: box.append(("whatsapp", to, params)))
    return box
