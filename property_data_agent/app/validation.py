"""Normalise and validate values the LLM (or ops team) supplies for each field."""
from __future__ import annotations

import re
from typing import Any

from .sections import FieldSpec, FieldType as T

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[0-9 ()\-]{7,20}$")
_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", re.I)
_URL_RE = re.compile(r"^https?://\S+$", re.I)

_TRUE = {"true", "yes", "y", "1", "allowed", "available", "present"}
_FALSE = {"false", "no", "n", "0", "not allowed", "none", "not available", "absent"}


class FieldValidationError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


def normalise(spec: FieldSpec, value: Any) -> Any:
    """Return a cleaned value or raise FieldValidationError."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise FieldValidationError(spec.key, "empty value")

    t = spec.type
    try:
        if t in (T.STRING, T.TEXT):
            return str(value).strip()

        if t == T.INT:
            n = int(float(str(value).strip()))
            _check_range(spec, n)
            return n

        if t == T.FLOAT:
            n = float(str(value).strip())
            _check_range(spec, n)
            return n

        if t == T.BOOL:
            if isinstance(value, bool):
                return value
            s = str(value).strip().lower()
            if s in _TRUE:
                return True
            if s in _FALSE:
                return False
            raise FieldValidationError(spec.key, f"not a yes/no answer: {value!r}")

        if t == T.TIME:
            return _parse_time(spec, str(value))

        if t == T.EMAIL:
            s = str(value).strip().lower()
            if not _EMAIL_RE.match(s):
                raise FieldValidationError(spec.key, f"invalid email: {value!r}")
            return s

        if t == T.PHONE:
            s = str(value).strip()
            if not _PHONE_RE.match(s):
                raise FieldValidationError(spec.key, f"invalid phone: {value!r}")
            return s

        if t == T.ENUM:
            s = str(value).strip().lower().replace(" ", "_").replace("-", "_")
            if s not in spec.choices:
                raise FieldValidationError(spec.key, f"{value!r} is not one of {list(spec.choices)}")
            return s

        if t in (T.LIST, T.URL_LIST):
            items = value if isinstance(value, list) else re.split(r"[,\n]", str(value))
            items = [str(i).strip() for i in items if str(i).strip()]
            if t == T.URL_LIST:
                bad = [i for i in items if not _URL_RE.match(i)]
                if bad:
                    raise FieldValidationError(spec.key, f"not valid URLs: {bad}")
            # de-duplicate, keep order
            seen, out = set(), []
            for i in items:
                k = i.lower()
                if k not in seen:
                    seen.add(k)
                    out.append(i)
            return out
    except FieldValidationError:
        raise
    except (TypeError, ValueError) as exc:
        raise FieldValidationError(spec.key, f"could not parse {value!r}: {exc}") from exc

    raise FieldValidationError(spec.key, f"unsupported type {t}")


def _check_range(spec: FieldSpec, n: float) -> None:
    if spec.min_value is not None and n < spec.min_value:
        raise FieldValidationError(spec.key, f"must be ≥ {spec.min_value}")
    if spec.max_value is not None and n > spec.max_value:
        raise FieldValidationError(spec.key, f"must be ≤ {spec.max_value}")


def _parse_time(spec: FieldSpec, raw: str) -> str:
    m = _TIME_RE.match(raw.strip())
    if not m:
        raise FieldValidationError(spec.key, f"invalid time: {raw!r}")
    h, mnt, ampm = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mnt <= 59):
        raise FieldValidationError(spec.key, f"invalid time: {raw!r}")
    return f"{h:02d}:{mnt:02d}"
