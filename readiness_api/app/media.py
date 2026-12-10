"""
Uploaded photos, kept in the database so they survive deploys and restarts (hosting disks such as
Render's free plan are wiped on every deploy). Photos are shrunk to web size before saving.

Each photo has a key like "properties/9/ab12….jpg"; it is served at {PUBLIC_BASE_URL}/media/{key}.
"""
from __future__ import annotations

import io
import logging
import uuid
from typing import Iterable, Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .config import settings
from .models import StoredFile

log = logging.getLogger(__name__)

ALLOWED_PHOTO = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic", "image/heif": ".heic"}
MAX_SIDE = 1600       # longest side after shrinking, in pixels
JPEG_QUALITY = 82

try:  # iPhone photos (HEIC); optional so the app still runs without it
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:  # pragma: no cover - depends on the platform
    pass


def url(key: str) -> str:
    return f"{settings.public_base_url}/media/{key}"


def shrink(data: bytes) -> Optional[bytes]:
    """The photo as a JPEG no larger than MAX_SIDE, turned the right way up. None if it can't be read."""
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            im.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
            return out.getvalue()
    except Exception as e:
        log.info("could not resize photo, keeping the original: %s", e)
        return None


async def save_upload(db: Session, file: UploadFile, folder: str) -> str:
    """Check, shrink and store an uploaded photo. Returns its key. The caller commits."""
    ext = ALLOWED_PHOTO.get(file.content_type or "")
    if not ext:
        raise HTTPException(415, "Photos must be JPEG, PNG, WEBP or HEIC")
    data = await file.read()
    if len(data) > settings.max_photo_mb * 1024 * 1024:
        raise HTTPException(413, f"Photo is larger than {settings.max_photo_mb} MB")
    small = shrink(data)
    if small is not None:
        data, ext, content_type = small, ".jpg", "image/jpeg"
    else:
        content_type = file.content_type
    key = f"{folder}/{uuid.uuid4().hex}{ext}"
    db.add(StoredFile(key=key, content_type=content_type, size=len(data), data=data))
    return key


def load(db: Session, key: str) -> Optional[tuple[str, bytes]]:
    """(content type, bytes) of a stored photo, or None if it's gone."""
    f = db.get(StoredFile, key)
    if f:
        return f.content_type, f.data
    import os
    root = os.path.realpath(settings.upload_dir)
    path = os.path.realpath(os.path.join(root, key))
    types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    ext = os.path.splitext(path)[1].lower()
    if path.startswith(root + os.sep) and os.path.isfile(path) and ext in types:
        with open(path, "rb") as fh:
            return types[ext], fh.read()
    return None


def remove(db: Session, keys: Iterable[Optional[str]]) -> None:
    """Delete stored photos by key. The caller commits."""
    keys = [k for k in keys if k]
    if keys:
        db.execute(delete(StoredFile).where(StoredFile.key.in_(keys)))
