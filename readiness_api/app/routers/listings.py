"""Listing Builder: generate, edit, approve, photograph and hand off listings."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import media
from ..channels import ChannelError, send_email
from ..config import settings
from ..db import get_db
from ..deps import anyone, staff
from ..models import ListingDraft, ListingPhoto, Property, User
from ..services import onboarding
from ..marketplaces import currency_for
from ..services.listing_builder import generate_listing_draft
from ..services import guesty, google_drive

log = logging.getLogger(__name__)
router = APIRouter(tags=["Listing Builder"], dependencies=[Depends(anyone)])


class ListingUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    nickname: Optional[str] = Field(None, max_length=64)
    summary: Optional[str] = None
    description: Optional[str] = None
    property_type: Optional[str] = Field(None, max_length=80)
    amenities: Optional[list[str]] = None
    check_in_features: Optional[list[str]] = None
    missing_information: Optional[list[str]] = None
    nightly_rate: Optional[float] = Field(None, gt=0)
    currency: Optional[str] = Field(None, min_length=3, max_length=3, pattern="^[A-Za-z]{3}$")
    timezone: Optional[str] = Field(None, max_length=80)
    min_nights: Optional[int] = Field(None, ge=1, le=365)
    max_nights: Optional[int] = Field(None, ge=1, le=365)


class PhotoLinkIn(BaseModel):
    url: HttpUrl
    caption: Optional[str] = Field(None, max_length=300)
    source_type: str = Field("external", pattern="^(google_drive|external)$")


class ImportDriveIn(BaseModel):
    folder_url: HttpUrl


class PhotoUpdate(BaseModel):
    caption: Optional[str] = Field(None, max_length=300)
    position: Optional[int] = Field(None, ge=0, le=1000)
    is_cover: Optional[bool] = None


class ReorderPhotosIn(BaseModel):
    photo_ids: list[int]


def _photo_out(photo: ListingPhoto) -> dict:
    url = media.url(photo.storage_key) if photo.storage_key else photo.source_url
    return {
        "id": photo.id, "url": url, "source_url": photo.source_url,
        "source_type": photo.source_type, "caption": photo.caption,
        "position": photo.position, "is_cover": photo.is_cover,
        "created_at": photo.created_at,
    }


def _out(draft: ListingDraft) -> dict:
    return {
        "id": draft.id, "property_id": draft.property_id,
        "property": {"id": draft.property.id, "code": draft.property.code, "name": draft.property.name},
        "title": draft.title, "nickname": draft.nickname, "summary": draft.summary,
        "description": draft.description, "property_type": draft.property_type,
        "location": draft.location, "accommodation": draft.accommodation,
        "amenities": draft.amenities, "check_in_features": draft.check_in_features,
        "missing_information": draft.missing_information,
        "content_status": draft.content_status, "generation_method": draft.generation_method,
        "ai_used": draft.ai_used, "auto_publish_enabled": draft.auto_publish_enabled,
        "nightly_rate": draft.nightly_rate, "currency": draft.currency,
        "timezone": draft.timezone, "min_nights": draft.min_nights, "max_nights": draft.max_nights,
        "status": draft.status,
        "approved_by": draft.approved_by, "approved_at": draft.approved_at,
        "guesty_listing_id": draft.guesty_listing_id,
        "guesty_published_at": draft.guesty_published_at,
        "guesty_sync_warning": (draft.guesty_response or {}).get("description_sync_error"),
        "angel_host_notified_at": draft.angel_host_notified_at,
        "photos": [_photo_out(x) for x in draft.photos],
        "created_at": draft.created_at, "updated_at": draft.updated_at,
    }


def _complete_onboarding_step(db: Session, prop: Property, key: str, actor: str, note: str) -> None:
    """Complete a workflow step when the checklist exists; never override blocked/manual-finished steps."""
    step = next((x for x in prop.onboarding_steps if x.key == key), None)
    if step is None or step.status in ("done", "skipped", "blocked"):
        return
    try:
        onboarding.update_step(db, prop, key, actor, status="done", notes=note)
    except onboarding.OnboardingError:
        log.exception("could not complete onboarding step %s for property %s", key, prop.id)


def _ensure_editable(draft: ListingDraft) -> None:
    if draft.status in ("guesty_created", "published"):
        raise HTTPException(409, "This listing has already been created in Guesty. Manage further changes in Guesty or create a new draft.")
    if draft.status == "approved":
        draft.status = "draft"
        draft.content_status = "draft"
        draft.approved_by = None
        draft.approved_at = None


def _get_draft(db: Session, draft_id: int) -> ListingDraft:
    draft = db.scalar(select(ListingDraft).options(selectinload(ListingDraft.photos), selectinload(ListingDraft.property))
                       .where(ListingDraft.id == draft_id))
    if not draft:
        raise HTTPException(404, "Listing draft not found")
    return draft


@router.get("/properties/{property_id}/listings")
def list_property_listings(property_id: int, db: Session = Depends(get_db)):
    prop = db.get(Property, property_id)
    if not prop:
        raise HTTPException(404, "Property not found")
    drafts = db.scalars(select(ListingDraft).options(selectinload(ListingDraft.photos), selectinload(ListingDraft.property))
                        .where(ListingDraft.property_id == property_id).order_by(ListingDraft.updated_at.desc())).all()
    return [_out(x) for x in drafts]


@router.post("/properties/{property_id}/listings/generate", status_code=201, dependencies=[Depends(staff)])
def generate_for_property(property_id: int, db: Session = Depends(get_db)):
    prop = db.get(Property, property_id)
    if not prop:
        raise HTTPException(404, "Property not found")
    content = generate_listing_draft(prop)
    draft = ListingDraft(
        property_id=prop.id, title=content.get("title", "")[:200],
        nickname=content.get("nickname", "")[:64], summary=content.get("summary", ""),
        description=content.get("description", ""), property_type=content.get("property_type"),
        location=content.get("location", {}), accommodation=content.get("accommodation", {}),
        amenities=content.get("amenities", []), check_in_features=content.get("check_in_features", []),
        missing_information=content.get("missing_information", []),
        content_status="draft", generation_method=content.get("generation_method", "template"),
        ai_used=bool(content.get("ai_used")),
        nightly_rate=settings.guesty_base_price if settings.guesty_base_price > 0 else None,
        currency=currency_for(prop.country, settings.market_country), timezone=settings.guesty_timezone or None,
        min_nights=settings.guesty_min_nights, max_nights=settings.guesty_max_nights, status="draft",
    )
    db.add(draft)
    db.commit()
    return _out(_get_draft(db, draft.id))


@router.get("/listing-drafts/{draft_id}")
def get_listing(draft_id: int, db: Session = Depends(get_db)):
    return _out(_get_draft(db, draft_id))


@router.patch("/listing-drafts/{draft_id}", dependencies=[Depends(staff)])
def update_listing(draft_id: int, body: ListingUpdate, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return _out(draft)
    _ensure_editable(draft)
    for key, value in changes.items():
        setattr(draft, key, value)
    if changes:
        draft.status = "draft"
        draft.approved_by = None
        draft.approved_at = None
        draft.content_status = "draft"
    db.commit()
    return _out(_get_draft(db, draft.id))


@router.post("/listing-drafts/{draft_id}/approve", dependencies=[Depends(staff)])
def approve_listing(draft_id: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    if not draft.title.strip() or not draft.description.strip():
        raise HTTPException(422, "Add a title and description before approving this listing.")
    if draft.status in ("guesty_created", "published") or draft.guesty_listing_id:
        raise HTTPException(409, "This listing has already been created in Guesty.")
    draft.status = "approved"
    draft.content_status = "approved"
    draft.approved_by = user.email
    draft.approved_at = datetime.now(timezone.utc)
    db.commit()
    return _out(_get_draft(db, draft.id))


@router.post("/listing-drafts/{draft_id}/photos", status_code=201, dependencies=[Depends(staff)])
async def upload_listing_photo(
    draft_id: int,
    file: UploadFile = File(...),
    caption: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    draft = _get_draft(db, draft_id)
    _ensure_editable(draft)
    key = await media.save_upload(db, file, f"listing-drafts/{draft_id}")
    photo = ListingPhoto(listing_id=draft_id, storage_key=key, source_type="upload",
                         caption=(caption or "").strip() or None,
                         position=len(draft.photos), is_cover=not bool(draft.photos))
    draft.photos.append(photo)
    db.commit()
    return _out(_get_draft(db, draft_id))


@router.post("/listing-drafts/{draft_id}/photos/link", status_code=201, dependencies=[Depends(staff)])
def add_photo_link(draft_id: int, body: PhotoLinkIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    _ensure_editable(draft)
    url = str(body.url)
    if urlparse(url).scheme != "https":
        raise HTTPException(422, "Photo links must use HTTPS.")
    photo = ListingPhoto(listing_id=draft_id, source_url=url, source_type=body.source_type,
                         caption=body.caption, position=len(draft.photos), is_cover=not bool(draft.photos))
    draft.photos.append(photo)
    db.commit()
    return _out(_get_draft(db, draft_id))


@router.post("/listing-drafts/{draft_id}/photos/import-drive", status_code=201, dependencies=[Depends(staff)])
def import_drive_photos(draft_id: int, body: ImportDriveIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    _ensure_editable(draft)
    try:
        imported = google_drive.import_public_folder(db, draft_id, str(body.folder_url))
    except google_drive.GoogleDriveError as exc:
        raise HTTPException(422, str(exc)) from exc
    for photo in imported:
        photo.position = len(draft.photos)
        photo.is_cover = not bool(draft.photos) and photo is imported[0]
        draft.photos.append(photo)
    db.commit()
    return _out(_get_draft(db, draft_id))


@router.patch("/listing-drafts/{draft_id}/photos/{photo_id}", dependencies=[Depends(staff)])
def update_photo(draft_id: int, photo_id: int, body: PhotoUpdate, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    _ensure_editable(draft)
    photo = next((x for x in draft.photos if x.id == photo_id), None)
    if not photo:
        raise HTTPException(404, "Photo not found")
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(photo, key, value)
    if body.is_cover:
        for other in draft.photos:
            if other.id != photo.id:
                other.is_cover = False
    db.commit()
    return _out(_get_draft(db, draft_id))


@router.post("/listing-drafts/{draft_id}/photos/reorder", dependencies=[Depends(staff)])
def reorder_photos(draft_id: int, body: ReorderPhotosIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    _ensure_editable(draft)
    by_id = {x.id: x for x in draft.photos}
    if len(set(body.photo_ids)) != len(body.photo_ids) or set(body.photo_ids) != set(by_id):
        raise HTTPException(422, "photo_ids must contain every photo ID exactly once.")
    for position, photo_id in enumerate(body.photo_ids):
        by_id[photo_id].position = position
    db.commit()
    return _out(_get_draft(db, draft_id))


@router.delete("/listing-drafts/{draft_id}/photos/{photo_id}", dependencies=[Depends(staff)])
def delete_photo(draft_id: int, photo_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    _ensure_editable(draft)
    photo = next((x for x in draft.photos if x.id == photo_id), None)
    if not photo:
        raise HTTPException(404, "Photo not found")
    old_key = photo.storage_key
    was_cover = photo.is_cover
    draft.photos.remove(photo)
    db.delete(photo)
    db.flush()
    if was_cover and draft.photos:
        draft.photos[0].is_cover = True
    media.remove(db, [old_key])
    db.commit()
    return _out(_get_draft(db, draft_id))


@router.post("/listing-drafts/{draft_id}/publish", dependencies=[Depends(staff)])
def create_in_guesty(draft_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    prop = draft.property
    if draft.status not in ("approved", "guesty_created") and not draft.auto_publish_enabled:
        raise HTTPException(409, "Approve the listing or enable automatic publishing before sending it to Guesty.")
    if draft.guesty_listing_id:
        raise HTTPException(409, f"This draft is already in Guesty ({draft.guesty_listing_id}).")
    if not draft.nightly_rate or draft.nightly_rate <= 0:
        raise HTTPException(422, "Set the real nightly rate for this property before creating the Guesty listing.")
    if not draft.timezone or not draft.timezone.strip():
        raise HTTPException(422, "Set the property's local IANA timezone before creating the Guesty listing.")
    if draft.min_nights > draft.max_nights:
        raise HTTPException(422, "Maximum nights must be greater than or equal to minimum nights.")
    if not prop.address or not prop.city or not prop.country:
        raise HTTPException(422, "Complete the property's address, city and country before publishing.")
    if not draft.title.strip() or not (3 <= len(draft.title.strip()) <= 50):
        raise HTTPException(422, "Guesty requires a listing title between 3 and 50 characters.")
    nickname = draft.nickname.strip()
    if not nickname:
        raise HTTPException(422, "Add an internal nickname before publishing.")
    if len(nickname) > 20:
        raise HTTPException(422, "Guesty requires the internal nickname to be 20 characters or fewer.")
    photos = [x for x in draft.photos if (x.source_url or x.storage_key)]
    if not photos:
        raise HTTPException(422, "Add at least one property photo before creating the Guesty listing.")
    picture_data = []
    for photo in photos:
        url = media.url(photo.storage_key) if photo.storage_key else photo.source_url
        if not url or urlparse(url).scheme != "https":
            raise HTTPException(422, "Guesty can only import publicly accessible HTTPS photo URLs.")
        picture_data.append({"original": url, "thumbnail": url, "caption": photo.caption or ""})
    payload = {
        "title": draft.title.strip(), "nickname": nickname,
        "address": {"full": prop.address, "street": prop.street or "", "city": prop.city,
                     "state": prop.state or "", "zipcode": prop.postal_code or "", "country": prop.country},
        "accommodates": prop.max_guests, "prices": {"basePrice": draft.nightly_rate,
                       "currency": (draft.currency or currency_for(prop.country, settings.market_country)).upper()},
        "terms": {"minNights": draft.min_nights, "maxNights": draft.max_nights},
        "timezone": draft.timezone, "pictures": picture_data, "type": "SINGLE",
        "propertyType": draft.property_type or prop.property_type or "Apartment",
        "roomType": "Entire home/apt", "amenities": list(draft.amenities or []), "isListed": False,
    }
    try:
        result = guesty.create_listing(payload)
    except guesty.GuestyError as exc:
        log.warning("Guesty create failed for listing draft %s: %s", draft.id, exc)
        raise HTTPException(502, str(exc)) from exc
    listing_id = result.get("_id") or result.get("id")
    if not listing_id:
        raise HTTPException(502, "Guesty accepted the request but did not return a listing ID. Check Guesty before retrying.")
    draft.guesty_listing_id = str(listing_id)
    draft.guesty_response = result
    draft.status = "guesty_created"  # Created in Guesty but intentionally not listed on booking channels.
    draft.guesty_published_at = datetime.now(timezone.utc)
    _complete_onboarding_step(db, prop, "listing_build", "system", "Listing created in Guesty as an unlisted draft")
    db.commit()
    try:
        description_result = guesty.update_listing(str(listing_id), {
            "publicDescription": {"summary": draft.summary, "space": draft.description},
        })
        draft.guesty_response = {**(draft.guesty_response or {}), "description_update": description_result}
        db.commit()
    except guesty.GuestyError as exc:
        # The listing exists already. Preserve its ID and report the description sync issue.
        draft.guesty_response = {**(draft.guesty_response or {}), "description_sync_error": str(exc)}
        db.commit()
    return _out(_get_draft(db, draft.id))


@router.post("/listing-drafts/{draft_id}/go-live", dependencies=[Depends(staff)])
def go_live(draft_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    if not draft.guesty_listing_id:
        raise HTTPException(409, "Create the listing in Guesty before making it live.")
    if draft.status == "published":
        return _out(draft)
    if (draft.guesty_response or {}).get("description_sync_error"):
        try:
            description_result = guesty.update_listing(draft.guesty_listing_id, {
                "publicDescription": {"summary": draft.summary, "space": draft.description},
            })
            updated_response = dict(draft.guesty_response or {})
            updated_response.pop("description_sync_error", None)
            updated_response["description_update"] = description_result
            draft.guesty_response = updated_response
            db.commit()
        except guesty.GuestyError as exc:
            raise HTTPException(502, f"Guesty listing exists, but the description still could not be updated: {exc}") from exc
    go_live_step = next((x for x in draft.property.onboarding_steps if x.key == "go_live"), None)
    if go_live_step is not None:
        open_steps = [x.title.split(":")[0] for x in draft.property.onboarding_steps
                      if x.position < go_live_step.position and x.status not in ("done", "skipped")]
        if open_steps:
            raise HTTPException(409, "Complete the earlier onboarding steps before going live: " + "; ".join(open_steps))
    try:
        result = guesty.set_listed(draft.guesty_listing_id, True)
    except guesty.GuestyError as exc:
        raise HTTPException(502, str(exc)) from exc
    draft.status = "published"
    draft.guesty_response = {**(draft.guesty_response or {}), "go_live_response": result}
    _complete_onboarding_step(db, draft.property, "go_live", "system", "Listing switched live in Guesty")
    db.commit()
    return _out(_get_draft(db, draft.id))


@router.patch("/listing-drafts/{draft_id}/auto-publish", dependencies=[Depends(staff)])
def set_auto_publish(draft_id: int, body: dict, db: Session = Depends(get_db)):
    """Persist the per-listing auto-publish preference. Enabling it immediately attempts publishing."""
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(422, "enabled must be true or false.")
    draft = _get_draft(db, draft_id)
    if draft.status == "published" and not enabled:
        draft.auto_publish_enabled = False
        db.commit()
        return _out(_get_draft(db, draft_id))
    draft.auto_publish_enabled = enabled
    db.commit()
    if enabled and draft.status != "published":
        # No approval step in automatic mode: create in Guesty and immediately make it live.
        create_in_guesty(draft_id, db)
        go_live(draft_id, db)
    return _out(_get_draft(db, draft_id))


@router.post("/listing-drafts/{draft_id}/publish-now", dependencies=[Depends(staff)])
def publish_now(draft_id: int, db: Session = Depends(get_db)):
    """Manual publish path; independent of the automatic-publishing preference."""
    draft = _get_draft(db, draft_id)
    if draft.status == "published":
        return _out(draft)
    if not draft.guesty_listing_id:
        # Permit the manual action to bypass the review-only status, but retain all Guesty validation.
        previous = draft.auto_publish_enabled
        draft.auto_publish_enabled = True
        db.flush()
        try:
            create_in_guesty(draft_id, db)
        finally:
            draft.auto_publish_enabled = previous
            db.commit()
    go_live(draft_id, db)
    return _out(_get_draft(db, draft_id))


@router.post("/listing-drafts/{draft_id}/notify-angel-host", dependencies=[Depends(staff)])
def notify_angel_host(draft_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    recipient = settings.listing_notification_email
    if not recipient:
        raise HTTPException(503, "Set LISTING_NOTIFICATION_EMAIL to the Angel Host / listing optimization team's email address.")
    if draft.angel_host_notified_at:
        return _out(draft)
    if not draft.guesty_listing_id:
        raise HTTPException(409, "Create the listing in Guesty before notifying the optimization team.")
    subject = f"Listing ready for optimization: {draft.property.code}"
    body = (
        f"Hello,\n\nThe property listing has been created in Guesty and is ready for optimization.\n\n"
        f"Property: {draft.property.name}\nProperty code: {draft.property.code}\n"
        f"Internal nickname: {draft.nickname}\nGuesty listing ID: {draft.guesty_listing_id}\n"
        f"Title: {draft.title}\n\nPlease review and optimize the listing in Guesty.\n\n{settings.company_name}"
    )
    try:
        send_email(recipient, subject, body)
    except ChannelError as exc:
        raise HTTPException(503, str(exc)) from exc
    draft.angel_host_notified_at = datetime.now(timezone.utc)
    _complete_onboarding_step(db, draft.property, "listing_optimization", "system",
                              "Angel Host notified that the Guesty listing is ready for optimization")
    db.commit()
    return _out(_get_draft(db, draft.id))
