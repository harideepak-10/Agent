"""
Map collected data to a Guesty listing payload (draft).

This is the hand-off format for the Guesty Sync agent. Field names follow the
Guesty Open API listing object as we understand it — verify against the current
Guesty docs before going live (especially the private/description fields).
"""
from __future__ import annotations

from typing import Any

PROPERTY_TYPE_MAP = {
    "apartment": "Apartment", "house": "House", "villa": "Villa", "condo": "Condominium",
    "cabin": "Cabin", "townhouse": "Townhouse", "studio": "Apartment", "other": "Other",
}

CHECKIN_METHOD_LABEL = {
    "smart_lock": "Smart lock", "keypad": "Keypad", "lockbox": "Lockbox",
    "key_handover": "Key handover", "front_desk": "Front desk / concierge", "other": "Other",
}


def _yn(v: Any) -> str:
    return "allowed" if v else "not allowed"


def to_guesty_listing(sections: dict[str, dict[str, Any]]) -> dict[str, Any]:
    b = sections.get("property_basics", {})
    a = sections.get("address", {})
    am = sections.get("amenities", {})
    hr = sections.get("house_rules", {})
    ac = sections.get("access_checkin", {})
    wf = sections.get("wifi", {})
    pk = sections.get("parking", {})
    sf = sections.get("safety", {})
    ph = sections.get("photos", {})

    full_address = ", ".join(
        x for x in [a.get("street"), a.get("unit"), a.get("city"), a.get("state"),
                    a.get("postal_code"), a.get("country")] if x
    )

    house_rules = [
        f"Smoking {_yn(hr.get('smoking_allowed'))}.",
        f"Pets {_yn(hr.get('pets_allowed'))}.",
        f"Parties/events {_yn(hr.get('parties_allowed'))}.",
    ]
    if hr.get("quiet_hours"):
        house_rules.append(f"Quiet hours: {hr['quiet_hours']}.")
    if hr.get("additional_rules"):
        house_rules.append(hr["additional_rules"])

    amenities = list(am.get("amenities", []))
    for key, label in [("smoke_detector", "Smoke detector"), ("co_detector", "Carbon monoxide detector"),
                       ("fire_extinguisher", "Fire extinguisher"), ("first_aid_kit", "First aid kit")]:
        if sf.get(key):
            amenities.append(label)
    if pk.get("parking_available"):
        amenities.append("Free parking on premises")
    if wf.get("wifi_network"):
        amenities.append("Wireless Internet")

    access_lines = []
    if ac.get("checkin_method"):
        access_lines.append(f"Check-in: {CHECKIN_METHOD_LABEL.get(ac['checkin_method'], ac['checkin_method'])}.")
    if ac.get("access_instructions"):
        access_lines.append(ac["access_instructions"])
    if pk.get("parking_instructions"):
        access_lines.append(f"Parking: {pk['parking_instructions']}")

    return {
        "nickname": b.get("property_name"),
        "title": b.get("property_name"),   # Listing Content agent will replace with a marketing title
        "propertyType": PROPERTY_TYPE_MAP.get(b.get("property_type", ""), "Other"),
        "roomType": "Entire home/apartment",
        "accommodates": b.get("max_guests"),
        "bedrooms": b.get("bedrooms"),
        "bathrooms": b.get("bathrooms"),
        "beds": b.get("beds"),
        "areaSquareFeet": b.get("size_sqft"),
        "address": {
            "full": full_address,
            "street": a.get("street"),
            "apt": a.get("unit"),
            "city": a.get("city"),
            "state": a.get("state"),
            "zipcode": a.get("postal_code"),
            "country": a.get("country"),
        },
        "amenities": sorted(set(amenities)),
        "defaultCheckInTime": hr.get("check_in_time"),
        "defaultCheckOutTime": hr.get("check_out_time"),
        "publicDescription": {
            "houseRules": " ".join(house_rules),
            "access": "\n".join(access_lines) or None,
            "notes": am.get("amenities_notes"),
        },
        # Guest-only details: sent post-booking, not public. Verify target fields in Guesty.
        "privateDescription": {
            "wifiName": wf.get("wifi_network"),
            "wifiPassword": wf.get("wifi_password"),
            "doorCode": ac.get("door_or_lockbox_code"),
        },
        "pictures": [{"original": u} for u in ph.get("photo_urls", [])],
        "_internal": {  # not sent to Guesty; for downstream agents
            "owner": sections.get("owner_contact", {}),
            "housekeeping": sections.get("housekeeping", {}),
            "needs_photographer": ph.get("needs_photographer", False),
        },
    }
