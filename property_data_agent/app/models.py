"""Pydantic models for sessions and API payloads."""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class SessionStatus(str, Enum):
    COLLECTING = "collecting"              # still missing required fields
    READY_FOR_REVIEW = "ready_for_review"  # all required fields present
    APPROVED = "approved"                  # ops team approved → hand to Guesty sync agent


class FieldValue(BaseModel):
    value: Any
    source: str = "owner"          # owner | intake | ops
    confidence: float = 1.0
    updated_at: Optional[str] = None


class Message(BaseModel):
    role: str                       # owner | agent | ops
    text: str
    at: str


class Session(BaseModel):
    id: str
    property_id: str
    owner_name: Optional[str] = None
    status: SessionStatus = SessionStatus.COLLECTING
    data: dict[str, FieldValue] = Field(default_factory=dict)
    rejected: dict[str, str] = Field(default_factory=dict)   # field -> last validation error
    conflicts: dict[str, list[Any]] = Field(default_factory=dict)  # field -> [old, new]
    history: list[Message] = Field(default_factory=list)
    created_at: str
    updated_at: str


# ---- API payloads -------------------------------------------------------

class StartRequest(BaseModel):
    property_id: str
    owner_name: Optional[str] = None
    # Anything the Intake/Agreement agent already extracted (same keys as sections.py)
    prefill: dict[str, Any] = Field(default_factory=dict)


class OwnerMessageRequest(BaseModel):
    text: str


class OpsUpdateRequest(BaseModel):
    fields: dict[str, Any]
    overwrite: bool = True


class SectionStatus(BaseModel):
    key: str
    title: str
    complete: bool
    filled: list[str]
    missing: list[str]


class StatusResponse(BaseModel):
    session_id: str
    property_id: str
    status: SessionStatus
    percent_complete: int
    sections: list[SectionStatus]
    rejected: dict[str, str]
    conflicts: dict[str, list[Any]]


class AgentReply(BaseModel):
    session_id: str
    status: SessionStatus
    percent_complete: int
    accepted: dict[str, Any]
    rejected: dict[str, str]
    reply_to_owner: str
