"""Passwords (PBKDF2-SHA256) and login tokens (JWT)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt

from .config import settings

_ITER = 390_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITER)
    return f"pbkdf2_sha256${_ITER}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(iters))
        return algo == "pbkdf2_sha256" and hmac.compare_digest(dk, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def create_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user_id), "iat": now, "exp": now + timedelta(hours=settings.jwt_hours)},
                      settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> Optional[int]:
    try:
        return int(jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


# Simple brute-force guard: 5 failed logins per email per 15 minutes.
_failures: dict[str, list[float]] = {}


def too_many_attempts(email: str) -> bool:
    now = time.time()
    recent = [t for t in _failures.get(email, []) if now - t < 900]
    _failures[email] = recent
    return len(recent) >= 5


def record_failure(email: str) -> None:
    _failures.setdefault(email, []).append(time.time())


def clear_failures(email: str) -> None:
    _failures.pop(email, None)
