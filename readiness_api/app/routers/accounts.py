"""Sign-in and user management."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import clear_failures, create_token, hash_password, record_failure, too_many_attempts, verify_password
from ..config import settings
from ..db import get_db
from ..deps import admin_only, current_user
from ..models import Role, User

router = APIRouter(tags=["Accounts"])


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    role: Role
    active: bool
    created_at: Optional[datetime] = None
    last_login_at: Optional[datetime] = None


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_hours: int
    user: UserOut


class UserCreate(BaseModel):
    name: str = Field(..., min_length=1)
    email: EmailStr
    password: str = Field(..., min_length=8)
    role: Role = Role.inspector


class UserUpdate(BaseModel):
    name: Optional[str] = None
    role: Optional[Role] = None
    active: Optional[bool] = None
    password: Optional[str] = Field(None, min_length=8, description="Set a new password for this user")


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8)


def ensure_admin(db: Session) -> None:
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD when there are no users."""
    if db.scalar(select(func.count(User.id))):
        return
    if not (settings.admin_email and settings.admin_password):
        return
    db.add(User(name=settings.admin_name, email=settings.admin_email.lower(),
                password_hash=hash_password(settings.admin_password), role=Role.admin))
    db.commit()


@router.post("/auth/login", response_model=LoginOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    if too_many_attempts(email):
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    user = db.scalar(select(User).where(User.email == email))
    if not user or not user.active or not verify_password(body.password, user.password_hash):
        record_failure(email)
        raise HTTPException(401, "Email or password is incorrect.")
    clear_failures(email)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return LoginOut(access_token=create_token(user.id), expires_in_hours=settings.jwt_hours,
                    user=UserOut.model_validate(user))


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordChange, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not user.id:
        raise HTTPException(400, "Integrations can't change passwords")
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect.")
    db_user = db.get(User, user.id)
    db_user.password_hash = hash_password(body.new_password)
    db.commit()


@router.get("/users", response_model=list[UserOut], dependencies=[Depends(admin_only)])
def list_users(db: Session = Depends(get_db)):
    return db.scalars(select(User).order_by(User.name)).all()


@router.post("/users", response_model=UserOut, status_code=201, dependencies=[Depends(admin_only)])
def create_user(body: UserCreate, db: Session = Depends(get_db)):
    if db.scalar(select(User.id).where(User.email == body.email.lower())):
        raise HTTPException(409, "A user with this email already exists.")
    u = User(name=body.name, email=body.email.lower(), password_hash=hash_password(body.password), role=body.role)
    db.add(u)
    db.commit()
    return u


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db), me_: User = Depends(admin_only)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    changes = body.model_dump(exclude_unset=True)
    if u.id == me_.id and (changes.get("active") is False or changes.get("role", Role.admin) != Role.admin):
        raise HTTPException(400, "You can't remove your own admin access.")
    if "password" in changes:
        pw = changes.pop("password")
        if pw:
            u.password_hash = hash_password(pw)
    for k, v in changes.items():
        setattr(u, k, v)
    db.commit()
    return u
