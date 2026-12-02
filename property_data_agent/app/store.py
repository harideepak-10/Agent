"""SQLite persistence for onboarding sessions (swap for Postgres/Django ORM later)."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

from .models import Session


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionStore:
    def __init__(self, path: str):
        self._path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                property_id TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS ix_property ON sessions(property_id)")
        self._conn.commit()

    def create(self, property_id: str, owner_name: Optional[str] = None) -> Session:
        s = Session(id=str(uuid.uuid4()), property_id=property_id, owner_name=owner_name,
                    created_at=_now(), updated_at=_now())
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions VALUES (?,?,?,?,?)",
                (s.id, s.property_id, s.model_dump_json(), s.created_at, s.updated_at),
            )
            self._conn.commit()
        return s

    def get(self, session_id: str) -> Optional[Session]:
        row = self._conn.execute("SELECT body FROM sessions WHERE id=?", (session_id,)).fetchone()
        return Session.model_validate(json.loads(row[0])) if row else None

    def save(self, s: Session) -> Session:
        s.updated_at = _now()
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET body=?, updated_at=? WHERE id=?",
                (s.model_dump_json(), s.updated_at, s.id),
            )
            self._conn.commit()
        return s

    def list(self, property_id: Optional[str] = None) -> list[Session]:
        if property_id:
            rows = self._conn.execute(
                "SELECT body FROM sessions WHERE property_id=? ORDER BY created_at DESC", (property_id,)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT body FROM sessions ORDER BY created_at DESC").fetchall()
        return [Session.model_validate(json.loads(r[0])) for r in rows]
