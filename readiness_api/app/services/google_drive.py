"""Import image files from a publicly shared Google Drive folder.

Private Drive folders require OAuth/service-account authorization and are not
accessed by this API-key-only importer.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

import httpx
from sqlalchemy.orm import Session

from .. import media
from ..config import settings
from ..models import ListingPhoto, StoredFile


class GoogleDriveError(RuntimeError):
    pass


def folder_id_from_url(url: str) -> str:
    match = re.search(r"/folders/([A-Za-z0-9_-]+)", url) or re.search(r"[?&]id=([A-Za-z0-9_-]+)", url)
    if not match:
        raise GoogleDriveError("Paste a Google Drive folder URL, not an individual file link.")
    return match.group(1)


def import_public_folder(db: Session, listing_id: int, folder_url: str) -> list[ListingPhoto]:
    if not settings.google_drive_api_key:
        raise GoogleDriveError("Set GOOGLE_DRIVE_API_KEY to import a publicly shared Google Drive folder.")
    folder_id = folder_id_from_url(folder_url)
    params = {
        "q": f"'{folder_id}' in parents and mimeType contains 'image/' and trashed = false",
        "pageSize": 50,
        "fields": "files(id,name,mimeType,webViewLink),nextPageToken",
        "key": settings.google_drive_api_key,
    }
    try:
        response = httpx.get("https://www.googleapis.com/drive/v3/files", params=params, timeout=25)
        response.raise_for_status()
        files: list[dict[str, Any]] = response.json().get("files", [])
        if not files:
            raise GoogleDriveError("No images were found. Make sure the folder is shared as 'Anyone with the link'.")
        photos = []
        for item in files:
            mime = item.get("mimeType", "")
            if mime not in media.ALLOWED_PHOTO:
                continue
            download = httpx.get(
                f"https://www.googleapis.com/drive/v3/files/{item['id']}",
                params={"alt": "media", "key": settings.google_drive_api_key},
                timeout=40,
            )
            download.raise_for_status()
            data = download.content
            if len(data) > settings.max_photo_mb * 1024 * 1024:
                continue
            small = media.shrink(data)
            content_type = "image/jpeg" if small is not None else mime
            if small is not None:
                data = small
                ext = ".jpg"
            else:
                ext = media.ALLOWED_PHOTO[mime]
            key = f"listing-drafts/{listing_id}/{uuid.uuid4().hex}{ext}"
            db.add(StoredFile(key=key, content_type=content_type, size=len(data), data=data))
            photo = ListingPhoto(
                listing_id=listing_id, storage_key=key, source_type="google_drive",
                source_url=item.get("webViewLink"), caption=item.get("name", "")[:300] or None,
                position=len(photos), is_cover=False,
            )
            photos.append(photo)
        if not photos:
            raise GoogleDriveError("The Drive folder did not contain supported JPEG, PNG, WEBP or HEIC images.")
        return photos
    except GoogleDriveError:
        raise
    except httpx.HTTPError as exc:
        raise GoogleDriveError(f"Google Drive import failed: {exc}") from exc
