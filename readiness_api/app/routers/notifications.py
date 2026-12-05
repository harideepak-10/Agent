"""The bell: what the team should know about."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import Notification, User
from ..services.notify import visible_to

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class NotificationOut(BaseModel):
    id: int
    kind: str
    title: str
    body: Optional[str] = None
    link: Optional[str] = None
    property_id: Optional[int] = None
    created_at: datetime
    unread: bool


class NotificationsOut(BaseModel):
    unread: int
    items: list[NotificationOut]


def _seen(user: User) -> datetime:
    seen = user.notifications_seen_at or datetime(1970, 1, 1, tzinfo=timezone.utc)
    return seen.replace(tzinfo=timezone.utc) if seen.tzinfo is None else seen


def _unread(db: Session, user: User) -> int:
    return db.scalar(select(func.count(Notification.id)).where(visible_to(user), Notification.created_at > _seen(user))) or 0


@router.get("", response_model=NotificationsOut, summary="Newest notifications and how many are unread")
def list_notifications(limit: int = Query(40, ge=1, le=200), user: User = Depends(current_user), db: Session = Depends(get_db)):
    seen = _seen(user)
    rows = db.scalars(select(Notification).where(visible_to(user))
                      .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)).all()
    items = []
    for n in rows:
        at = n.created_at.replace(tzinfo=timezone.utc) if n.created_at.tzinfo is None else n.created_at
        items.append(NotificationOut(id=n.id, kind=n.kind, title=n.title, body=n.body, link=n.link,
                                     property_id=n.property_id, created_at=at, unread=at > seen))
    return NotificationsOut(unread=_unread(db, user), items=items)


@router.get("/unread", summary="Just the unread count, for the bell")
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"unread": _unread(db, user)}


@router.post("/seen", summary="Mark everything as read")
def mark_seen(user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.notifications_seen_at = datetime.now(timezone.utc)
    db.commit()
    return {"unread": 0}
