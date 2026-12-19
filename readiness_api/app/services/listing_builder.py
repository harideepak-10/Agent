
"""Prepare grounded property listing drafts for the Listing Builder Agent.

This service only prepares listing content. It does not publish listings,
upload photos, or modify property records.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from ..llm import get_llm
from ..models import Property

log = logging.getLogger(__name__)


# Common amenities that the model must never claim unless the property record supports them.
UNVERIFIED_FEATURE_TERMS = (
    "wifi", "wi-fi", "swimming pool", "pool", "parking", "air conditioning", "air-conditioning",
    "balcony", "ocean view", "sea view", "mountain view", "city view", "gym", "fitness centre",
    "fitness center", "hot tub", "jacuzzi", "fireplace", "washer", "washing machine", "dryer",
    "dishwasher", "elevator", "lift", "pet friendly", "pets allowed", "breakfast", "beach access",
    "garden", "terrace", "rooftop", "workspace", "dedicated workspace", "television", "smart tv",
)


SYSTEM_PROMPT = """
You are a professional short-term rental listing content specialist.

Create accurate, attractive property listing content using ONLY the
information supplied in the property data.

Rules:
- Never invent amenities, facilities, views, distances, or services.
- Do not claim Wi-Fi, swimming pools, parking, air conditioning, or other
  features unless explicitly provided.
- Use clear, professional, guest-friendly language.
- Do not include private owner or site-contact information.
- Do not include internal property IDs or confidential notes.
- If information is missing, leave the relevant field empty or mention
  that the information needs to be provided.
- Return valid JSON only.

Required JSON structure:
{
  "title": "Short listing title",
  "nickname": "Internal listing nickname",
  "summary": "Short property summary",
  "description": "Detailed listing description",
  "property_type": "Property type",
  "location": {
    "city": "",
    "state": "",
    "country": "",
    "address": ""
  },
  "accommodation": {
    "bedrooms": 0,
    "bathrooms": 0,
    "beds": 0,
    "max_guests": 0
  },
  "amenities": [],
  "check_in_features": [],
  "missing_information": [],
  "content_status": "draft"
}
"""


def _clean(value: Any) -> str:
    """Convert optional property values into clean strings."""
    if value is None:
        return ""
    return str(value).strip()


def _property_data(prop: Property) -> dict:
    """Build a public-safe source of truth from the property record."""
    amenities = []

    if prop.has_kitchen:
        amenities.append("Kitchen")

    check_in_features = []

    if prop.self_checkin:
        check_in_features.append("Self check-in")

    return {
        "property_code": _clean(prop.code),
        "property_name": _clean(prop.name),
        "property_type": _clean(prop.property_type),
        "location": {
            "city": _clean(prop.city),
            "state": _clean(prop.state),
            "country": _clean(prop.country),
            "address": _clean(prop.address),
        },
        "accommodation": {
            "bedrooms": prop.bedrooms,
            "bathrooms": prop.bathrooms,
            "beds": prop.beds,
            "max_guests": prop.max_guests,
        },
        "amenities": amenities,
        "check_in_features": check_in_features,
    }


def _fallback_draft(data: dict) -> dict:
    """Create a basic listing when no AI provider is available."""
    name = data["property_name"]
    city = data["location"]["city"]
    country = data["location"]["country"]
    property_type = data["property_type"] or "Property"

    location_parts = [part for part in (city, country) if part]
    location = ", ".join(location_parts)

    title = f"{property_type} in {city}" if city else name

    bedrooms = data["accommodation"]["bedrooms"]
    bathrooms = data["accommodation"]["bathrooms"]
    guests = data["accommodation"]["max_guests"]

    summary_parts = []

    if bedrooms:
        summary_parts.append(f"{bedrooms} bedrooms")
    if bathrooms:
        summary_parts.append(f"{bathrooms} bathrooms")
    if guests:
        summary_parts.append(f"accommodates up to {guests} guests")
    if location:
        summary_parts.append(f"located in {location}")

    summary = ", ".join(summary_parts) or name

    description = (
        f"Welcome to {name}. "
        f"This {property_type.lower()} is located in {location or 'a location to be confirmed'}. "
        f"It offers {summary}. "
        "Please confirm the remaining property details and amenities "
        "before publishing this listing."
    )

    missing = []

    if not data["property_type"]:
        missing.append("Property type")
    if not city:
        missing.append("City")
    if not country:
        missing.append("Country")
    if not data["amenities"]:
        missing.append("Additional amenities")
    if not data["check_in_features"]:
        missing.append("Check-in instructions")

    return {
        "title": title,
        "nickname": _nickname(data),
        "summary": summary,
        "description": description,
        "property_type": property_type,
        "location": data["location"],
        "accommodation": data["accommodation"],
        "amenities": data["amenities"],
        "check_in_features": data["check_in_features"],
        "missing_information": missing,
        "content_status": "draft",
    }


def _nickname(data: dict) -> str:
    """Create a short stable internal nickname (Guesty accepts at most 20 chars).

    Prefer the property's code, a three-letter city marker and a short name suffix.
    Example: A37313-TOR-BAY617.
    """
    code = re.sub(r"[^A-Za-z0-9]", "", data.get("property_code", "")).upper()
    city = re.sub(r"[^A-Za-z0-9]", "", data.get("location", {}).get("city", "")).upper()[:3]
    name = re.sub(r"[^A-Za-z0-9]", "", data.get("property_name", "")).upper()
    if code and city and name:
        # Reserve space for separators and the city marker.
        code_part = code[:7]
        suffix = name[-7:]
        candidate = f"{code_part}-{city}-{suffix}"
        return candidate[:20].rstrip("-")
    if code and city:
        return f"{code[:16]}-{city}"[:20].rstrip("-")
    return (code or city or "PROPERTY")[:20]


def _validate_ai_result(result: dict, data: dict) -> dict:
    """Keep AI output within the supplied property facts."""
    if not isinstance(result, dict):
        raise ValueError("AI returned an invalid listing format")

    required = (
        "title",
        "nickname",
        "summary",
        "description",
        "property_type",
        "location",
        "accommodation",
        "amenities",
        "check_in_features",
        "missing_information",
    )

    for field in required:
        if field not in result:
            raise ValueError(f"AI listing is missing the {field} field")

    # These fields must always come from the database, not AI assumptions.
    result["location"] = data["location"]
    result["accommodation"] = data["accommodation"]
    result["amenities"] = data["amenities"]
    result["check_in_features"] = data["check_in_features"]
    result["nickname"] = _nickname(data)
    result["property_type"] = data["property_type"] or "Property"
    result["content_status"] = "draft"

    for field in ("title", "summary", "description", "property_type"):
        if not isinstance(result[field], str):
            raise ValueError(f"Invalid AI listing field: {field}")

    for field in ("amenities", "check_in_features", "missing_information"):
        if not isinstance(result[field], list) or any(not isinstance(x, str) for x in result[field]):
            raise ValueError(f"Invalid AI listing field: {field}")

    # Only database-backed amenities are exposed; generated claims stay in copy text.
    result["amenities"] = data["amenities"]
    result["check_in_features"] = data["check_in_features"]
    result["missing_information"] = [x.strip()[:120] for x in result["missing_information"] if x.strip()]
    result["title"] = result["title"].strip()[:200]
    result["summary"] = result["summary"].strip()
    result["description"] = result["description"].strip()
    return result


def _has_unsupported_feature_claim(result: dict, data: dict) -> bool:
    """Conservatively reject common amenity claims absent from the property record."""
    text = " ".join(result.get(field, "") for field in ("title", "summary", "description")).lower()
    supported = " ".join(data.get("amenities", []) + data.get("check_in_features", [])).lower()
    for feature in UNVERIFIED_FEATURE_TERMS:
        if re.search(r"\b" + re.escape(feature) + r"\b", text) and feature not in supported:
            return True
    return False


def generate_listing_draft(prop: Property) -> dict:
    """Generate a listing draft for an existing property.

    AI generation is optional. A deterministic draft is returned when
    no provider is configured or when AI generation fails.
    """
    data = _property_data(prop)
    fallback = _fallback_draft(data)

    llm = get_llm()

    if llm is None:
        return {
            **fallback,
            "generation_method": "template",
            "ai_used": False,
        }

    try:
        result = llm.complete_json(
            SYSTEM_PROMPT,
            json.dumps(data, ensure_ascii=False),
        )

        result = _validate_ai_result(result, data)
        if _has_unsupported_feature_claim(result, data):
            return {
                **fallback,
                "generation_method": "template_fallback",
                "ai_used": False,
                "warning": "AI draft contained an amenity not verified in the property record. A factual template draft was used instead.",
            }

        return {
            **result,
            "generation_method": "ai",
            "ai_used": True,
        }

    except Exception:
        log.exception(
            "Listing generation failed for property %s",
            prop.id,
        )

        return {
            **fallback,
            "generation_method": "template_fallback",
            "ai_used": False,
            "warning": "AI generation failed. A basic draft was created.",
        }
