"""
Property Data Collection Agent.

Flow:
  1. start()  – open a session for a property, optionally pre-filled by the Intake agent,
                and return the first message to send the owner.
  2. handle_owner_message() – LLM extracts any field values from the owner's reply,
                values are validated and merged, then the agent asks for what is still missing.
  3. When every required field is filled the session moves to READY_FOR_REVIEW;
     ops approves it and the Guesty sync agent picks up `export()`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from .config import settings
from .llm import LLMClient
from .models import (
    AgentReply, FieldValue, Message, SectionStatus, Session, SessionStatus, StatusResponse,
)
from .sections import FIELD_INDEX, SECTIONS, FieldSpec, schema_for_prompt
from .store import SessionStore
from .validation import FieldValidationError, normalise


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


EXTRACT_SYSTEM = """You extract property onboarding details for a short-term-rental company.
Read the owner's message and return ONLY the fields the owner clearly states.
Never guess or invent values. If something is vague, put the field key in "unclear".
Use the exact field keys and formats from the schema.
Return JSON: {"fields": {"<key>": <value>, ...}, "unclear": ["<key>", ...]}"""

REPLY_SYSTEM = """You write short, friendly messages to a property owner on behalf of {company}.
You are collecting details needed to list their property. Be warm and concise.
Ask ONLY the questions given, as a numbered list. If some answers could not be accepted,
briefly explain why and ask again. Do not invent questions. No sign-off placeholders."""


class PropertyDataCollectionAgent:
    def __init__(self, store: SessionStore, llm: Optional[LLMClient] = None):
        self.store = store
        self.llm = llm

    # ------------------------------------------------------------------ public

    def start(self, property_id: str, owner_name: Optional[str] = None,
              prefill: Optional[dict[str, Any]] = None) -> AgentReply:
        session = self.store.create(property_id, owner_name)
        accepted, rejected = self._merge(session, prefill or {}, source="intake")
        reply = self._compose_reply(session, accepted={}, rejected={}, first=True)
        session.history.append(Message(role="agent", text=reply, at=_now()))
        self._refresh_status(session)
        self.store.save(session)
        return self._agent_reply(session, accepted, rejected, reply)

    def handle_owner_message(self, session_id: str, text: str) -> AgentReply:
        session = self._get(session_id)
        session.history.append(Message(role="owner", text=text, at=_now()))

        extracted = self._extract(session, text)
        accepted, rejected = self._merge(session, extracted, source="owner")

        self._refresh_status(session)
        reply = self._compose_reply(session, accepted, rejected)
        session.history.append(Message(role="agent", text=reply, at=_now()))
        self.store.save(session)
        return self._agent_reply(session, accepted, rejected, reply)

    def ops_update(self, session_id: str, fields: dict[str, Any], overwrite: bool = True) -> StatusResponse:
        """Ops team fills or corrects fields manually (e.g. after a phone call)."""
        session = self._get(session_id)
        if not overwrite:
            fields = {k: v for k, v in fields.items() if k not in session.data}
        self._merge(session, fields, source="ops")
        for k in fields:
            session.conflicts.pop(k, None)   # ops decision resolves conflicts
        self._refresh_status(session)
        self.store.save(session)
        return self.status(session_id)

    def approve(self, session_id: str) -> StatusResponse:
        session = self._get(session_id)
        if self._missing_required(session):
            raise ValueError("Cannot approve: required fields are still missing")
        if session.conflicts:
            raise ValueError("Cannot approve: resolve conflicts first")
        session.status = SessionStatus.APPROVED
        self.store.save(session)
        return self.status(session_id)

    def status(self, session_id: str) -> StatusResponse:
        session = self._get(session_id)
        sections = []
        total_req = filled_req = 0
        for s in SECTIONS:
            filled, missing = [], []
            for f in s.fields:
                if f.key in session.data:
                    filled.append(f.key)
                elif self._is_required(session, f):
                    missing.append(f.key)
                if self._is_required(session, f):
                    total_req += 1
                    filled_req += f.key in session.data
            sections.append(SectionStatus(key=s.key, title=s.title, complete=not missing,
                                          filled=filled, missing=missing))
        return StatusResponse(
            session_id=session.id, property_id=session.property_id, status=session.status,
            percent_complete=int(100 * filled_req / total_req) if total_req else 100,
            sections=sections, rejected=session.rejected, conflicts=session.conflicts,
        )

    def export(self, session_id: str, mask_sensitive: bool = False) -> dict[str, dict[str, Any]]:
        """Collected data grouped by section — input for the Guesty sync agent."""
        session = self._get(session_id)
        out: dict[str, dict[str, Any]] = {}
        for s in SECTIONS:
            out[s.key] = {}
            for f in s.fields:
                if f.key in session.data:
                    v = session.data[f.key].value
                    out[s.key][f.key] = "••••" if (mask_sensitive and f.sensitive) else v
        return out

    # ----------------------------------------------------------------- internals

    def _get(self, session_id: str) -> Session:
        s = self.store.get(session_id)
        if not s:
            raise KeyError(f"Session {session_id} not found")
        return s

    def _is_required(self, session: Session, f: FieldSpec) -> bool:
        if f.required_if:
            dep_key, dep_val = f.required_if
            dep = session.data.get(dep_key)
            return dep is not None and dep.value == dep_val
        return f.required

    def _missing_required(self, session: Session) -> list[FieldSpec]:
        return [f for s in SECTIONS for f in s.fields
                if self._is_required(session, f) and f.key not in session.data]

    def _refresh_status(self, session: Session) -> None:
        if session.status == SessionStatus.APPROVED:
            return
        session.status = (SessionStatus.COLLECTING if self._missing_required(session)
                          else SessionStatus.READY_FOR_REVIEW)

    def _merge(self, session: Session, values: dict[str, Any], source: str):
        accepted: dict[str, Any] = {}
        rejected: dict[str, str] = {}
        for key, raw in values.items():
            if key not in FIELD_INDEX:
                continue  # ignore unknown keys from the LLM
            spec = FIELD_INDEX[key][1]
            try:
                value = normalise(spec, raw)
            except FieldValidationError as e:
                rejected[key] = e.message
                session.rejected[key] = e.message
                continue
            if spec.min_items and isinstance(value, list):
                # list fields accumulate across messages
                existing = session.data.get(key) or session.data.get(f"_partial_{key}")
                if existing and source == "owner":
                    value = normalise(spec, list(existing.value) + value)
                if len(value) < spec.min_items:
                    # keep partial list, but it's not "complete" yet → store and flag
                    session.rejected[key] = f"need at least {spec.min_items} items (have {len(value)})"
                    session.data.pop(key, None)
                    session.data[f"_partial_{key}"] = FieldValue(value=value, source=source, updated_at=_now())
                    rejected[key] = session.rejected[key]
                    continue
                session.data.pop(f"_partial_{key}", None)

            prev = session.data.get(key)
            if prev is not None and prev.value != value and prev.source != source and source != "ops":
                session.conflicts[key] = [prev.value, value]
            session.data[key] = FieldValue(value=value, source=source, updated_at=_now())
            session.rejected.pop(key, None)
            accepted[key] = value
        return accepted, rejected

    def _extract(self, session: Session, text: str) -> dict[str, Any]:
        if not self.llm:
            return {}
        asked = [f.key for f in self._next_questions(session)]
        user = (
            f"Schema:\n{schema_for_prompt()}\n\n"
            f"Fields we just asked about: {asked}\n"
            f"Already collected (do not repeat unless the owner changes them): "
            f"{sorted(k for k in session.data if not k.startswith('_'))}\n\n"
            f"Owner message:\n\"\"\"{text}\"\"\""
        )
        try:
            result = self.llm.complete_json(EXTRACT_SYSTEM, user)
        except Exception:  # LLM down / bad JSON → keep the conversation going
            return {}
        fields = result.get("fields", {}) if isinstance(result, dict) else {}
        return {k: v for k, v in fields.items() if v not in (None, "", [])}

    def _next_questions(self, session: Session) -> list[FieldSpec]:
        """Missing required fields first (in section order), then optional ones in the same sections."""
        missing = self._missing_required(session)
        batch = missing[: settings.max_questions_per_message]
        return batch

    def _compose_reply(self, session: Session, accepted: dict, rejected: dict, first: bool = False) -> str:
        questions = self._next_questions(session)
        if not questions:
            return ("Thank you! We have everything we need to set up your listing. "
                    "Our team will review the details and get back to you if anything else comes up.")

        sections = []
        for q in questions:
            title = FIELD_INDEX[q.key][0].title
            if title not in sections:
                sections.append(title)

        if self.llm:
            user = (
                f"Owner name: {session.owner_name or 'unknown'}\n"
                f"First message of the conversation: {first}\n"
                f"Details just received: {list(accepted.keys())}\n"
                f"Answers we could not accept (field: reason): {rejected}\n"
                f"Sections being covered: {sections}\n"
                f"Questions to ask:\n" + "\n".join(f"- {q.question}" for q in questions)
            )
            try:
                text = self.llm.complete_text(REPLY_SYSTEM.format(company=settings.company_name), user).strip()
                if text:
                    return text
            except Exception:
                pass
        return self._template_reply(session, questions, rejected, first)

    def _template_reply(self, session: Session, questions: list[FieldSpec], rejected: dict, first: bool) -> str:
        name = session.owner_name or "there"
        lines = []
        if first:
            lines.append(f"Hi {name}, welcome aboard! To get your property listed we need a few details.")
        else:
            lines.append(f"Thanks {name}, got it.")
        if rejected:
            lines.append("A couple of answers need another look:")
            for k, why in rejected.items():
                lines.append(f"  • {FIELD_INDEX[k][1].label}: {why}")
        lines.append("Could you tell us:")
        lines += [f"{i}. {q.question}" for i, q in enumerate(questions, 1)]
        return "\n".join(lines)

    def _agent_reply(self, session: Session, accepted: dict, rejected: dict, reply: str) -> AgentReply:
        return AgentReply(
            session_id=session.id, status=session.status,
            percent_complete=self.status(session.id).percent_complete,
            accepted=accepted, rejected=rejected, reply_to_owner=reply,
        )
