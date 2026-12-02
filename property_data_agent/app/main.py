"""FastAPI service for the Property Data Collection Agent.

Run:  uvicorn app.main:app --reload --port 8010
Docs: http://localhost:8010/docs
"""
from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .agent import PropertyDataCollectionAgent
from .config import settings
from .guesty_mapper import to_guesty_listing
from .llm import get_llm
from .models import AgentReply, OpsUpdateRequest, OwnerMessageRequest, StartRequest, StatusResponse
from .sections import SECTIONS
from .store import SessionStore

app = FastAPI(title="Property Data Collection Agent", version="0.1.0")

# Comma-separated list of allowed frontend origins, e.g. https://property-data-agent-dashboard.onrender.com
_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

_store = SessionStore(settings.db_path)
try:
    _llm = get_llm()
except Exception:  # missing key → agent still works with template replies, no extraction
    _llm = None
agent = PropertyDataCollectionAgent(_store, _llm)


def _guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/health")
def health():
    return {"ok": True, "llm": settings.llm_provider if _llm else None}


@app.get("/sections")
def list_sections():
    """The required sections and fields (for the frontend / other agents)."""
    return [
        {
            "key": s.key, "title": s.title, "description": s.description,
            "fields": [
                {"key": f.key, "label": f.label, "type": f.type.value, "required": f.required,
                 "required_if": f.required_if, "choices": list(f.choices), "question": f.question}
                for f in s.fields
            ],
        }
        for s in SECTIONS
    ]


@app.post("/sessions", response_model=AgentReply)
def start_session(req: StartRequest):
    """Open a collection session. Returns the first message to send the owner."""
    return agent.start(req.property_id, req.owner_name, req.prefill)


@app.get("/sessions")
def list_sessions(property_id: str | None = None):
    return [
        {
            "id": s.id,
            "property_id": s.property_id,
            "owner_name": s.owner_name,
            "status": s.status,
            "percent_complete": agent.status(s.id).percent_complete,
            "updated_at": s.updated_at,
        }
        for s in _store.list(property_id)
    ]


@app.post("/sessions/{session_id}/messages", response_model=AgentReply)
def owner_message(session_id: str, req: OwnerMessageRequest):
    """Feed in the owner's reply (from email / WhatsApp / form). Returns the agent's next message."""
    return _guard(agent.handle_owner_message, session_id, req.text)


@app.get("/sessions/{session_id}/status", response_model=StatusResponse)
def session_status(session_id: str):
    return _guard(agent.status, session_id)


@app.patch("/sessions/{session_id}/fields", response_model=StatusResponse)
def ops_update(session_id: str, req: OpsUpdateRequest):
    """Ops team sets or corrects fields manually."""
    return _guard(agent.ops_update, session_id, req.fields, req.overwrite)


@app.post("/sessions/{session_id}/approve", response_model=StatusResponse)
def approve(session_id: str):
    return _guard(agent.approve, session_id)


@app.get("/sessions/{session_id}/data")
def session_data(session_id: str, mask: bool = True):
    return _guard(agent.export, session_id, mask)


@app.get("/sessions/{session_id}/guesty-payload")
def guesty_payload(session_id: str):
    """Draft Guesty listing payload for the Guesty Sync agent."""
    return to_guesty_listing(_guard(agent.export, session_id, False))


@app.get("/sessions/{session_id}/history")
def history(session_id: str):
    s = _store.get(session_id)
    if not s:
        raise HTTPException(404, "Session not found")
    return s.history
