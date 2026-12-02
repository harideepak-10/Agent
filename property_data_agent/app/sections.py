"""
Required onboarding sections for a short-term-rental property.

Each section groups the fields the owner must provide before the listing can be
built in Guesty. Edit this file to add/remove fields — the agent, validation,
follow-up questions and status report all read from here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class FieldType(str, Enum):
    STRING = "string"
    TEXT = "text"          # long free text
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    TIME = "time"          # HH:MM, 24h
    EMAIL = "email"
    PHONE = "phone"
    ENUM = "enum"
    LIST = "list"          # list of strings
    URL_LIST = "url_list"  # list of http(s) URLs


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    type: FieldType
    question: str                       # how to ask the owner for it
    required: bool = True
    choices: tuple[str, ...] = ()       # for ENUM
    min_value: Optional[float] = None   # INT/FLOAT
    max_value: Optional[float] = None
    min_items: int = 0                  # LIST / URL_LIST
    # Field is only required when another field has a given value,
    # e.g. parking_instructions only when parking_available is True.
    required_if: Optional[tuple[str, Any]] = None
    sensitive: bool = False             # masked in logs / status output


@dataclass(frozen=True)
class SectionSpec:
    key: str
    title: str
    description: str
    fields: tuple[FieldSpec, ...] = field(default_factory=tuple)

    def field(self, key: str) -> FieldSpec:
        for f in self.fields:
            if f.key == key:
                return f
        raise KeyError(key)


T = FieldType

SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec(
        key="property_basics",
        title="Property basics",
        description="What the property is and how many guests it fits.",
        fields=(
            FieldSpec("property_name", "Property name / nickname", T.STRING,
                      "What do you call the property (a short name or nickname)?"),
            FieldSpec("property_type", "Property type", T.ENUM,
                      "What type of property is it (apartment, house, villa, condo, cabin, townhouse, studio)?",
                      choices=("apartment", "house", "villa", "condo", "cabin", "townhouse", "studio", "other")),
            FieldSpec("bedrooms", "Bedrooms", T.INT, "How many bedrooms are there? (0 for a studio)",
                      min_value=0, max_value=50),
            FieldSpec("bathrooms", "Bathrooms", T.FLOAT, "How many bathrooms? (use .5 for a half bath)",
                      min_value=0, max_value=50),
            FieldSpec("beds", "Beds", T.INT, "How many beds in total?", min_value=1, max_value=100),
            FieldSpec("max_guests", "Maximum guests", T.INT, "What is the maximum number of guests allowed?",
                      min_value=1, max_value=100),
            FieldSpec("size_sqft", "Size (sq ft)", T.INT, "Roughly how big is the property in square feet?",
                      required=False, min_value=50, max_value=100000),
        ),
    ),
    SectionSpec(
        key="address",
        title="Address",
        description="Exact location of the property.",
        fields=(
            FieldSpec("street", "Street address", T.STRING, "What is the street address?"),
            FieldSpec("unit", "Unit / apartment no.", T.STRING, "Is there a unit or apartment number?",
                      required=False),
            FieldSpec("city", "City", T.STRING, "Which city is it in?"),
            FieldSpec("state", "State / region", T.STRING, "Which state or region?"),
            FieldSpec("postal_code", "Postal code", T.STRING, "What is the postal / ZIP code?"),
            FieldSpec("country", "Country", T.STRING, "Which country?"),
        ),
    ),
    SectionSpec(
        key="owner_contact",
        title="Owner contact",
        description="Who we contact about the property.",
        fields=(
            FieldSpec("owner_name", "Owner name", T.STRING, "What is the owner's full name?"),
            FieldSpec("owner_email", "Owner email", T.EMAIL, "What email should we use for the owner?"),
            FieldSpec("owner_phone", "Owner phone", T.PHONE, "What is the owner's phone number (with country code)?"),
            FieldSpec("emergency_contact", "Local emergency contact", T.STRING,
                      "Is there a local emergency contact (name and phone)?", required=False),
        ),
    ),
    SectionSpec(
        key="amenities",
        title="Amenities",
        description="What guests get at the property.",
        fields=(
            FieldSpec("amenities", "Amenities", T.LIST,
                      "Which amenities does the property have (e.g. kitchen, washer, dryer, AC, heating, TV, pool, "
                      "hot tub, workspace, BBQ grill, balcony, elevator)?", min_items=3),
            FieldSpec("amenities_notes", "Amenity notes", T.TEXT,
                      "Anything guests should know about the amenities (e.g. pool is heated May–Sept)?",
                      required=False),
        ),
    ),
    SectionSpec(
        key="house_rules",
        title="House rules",
        description="Check-in/out times and what is or isn't allowed.",
        fields=(
            FieldSpec("check_in_time", "Check-in time", T.TIME, "What time can guests check in (e.g. 15:00)?"),
            FieldSpec("check_out_time", "Check-out time", T.TIME, "What time must guests check out (e.g. 11:00)?"),
            FieldSpec("smoking_allowed", "Smoking allowed", T.BOOL, "Is smoking allowed?"),
            FieldSpec("pets_allowed", "Pets allowed", T.BOOL, "Are pets allowed?"),
            FieldSpec("parties_allowed", "Parties/events allowed", T.BOOL, "Are parties or events allowed?"),
            FieldSpec("quiet_hours", "Quiet hours", T.STRING, "Are there quiet hours (e.g. 22:00–08:00)?",
                      required=False),
            FieldSpec("additional_rules", "Other rules", T.TEXT, "Any other house rules guests must follow?",
                      required=False),
        ),
    ),
    SectionSpec(
        key="access_checkin",
        title="Access & check-in",
        description="How guests get into the property.",
        fields=(
            FieldSpec("checkin_method", "Check-in method", T.ENUM,
                      "How do guests get in (smart lock, keypad, lockbox, key handover, front desk/concierge)?",
                      choices=("smart_lock", "keypad", "lockbox", "key_handover", "front_desk", "other")),
            FieldSpec("access_instructions", "Access instructions", T.TEXT,
                      "Step by step, how does a guest find the property and get inside?"),
            FieldSpec("door_or_lockbox_code", "Door / lockbox code", T.STRING,
                      "What is the door or lockbox code (if it is a fixed code)?",
                      required=False, sensitive=True),
        ),
    ),
    SectionSpec(
        key="wifi",
        title="Wi-Fi",
        description="Internet details for guests.",
        fields=(
            FieldSpec("wifi_network", "Wi-Fi network name", T.STRING, "What is the Wi-Fi network name?"),
            FieldSpec("wifi_password", "Wi-Fi password", T.STRING, "What is the Wi-Fi password?", sensitive=True),
        ),
    ),
    SectionSpec(
        key="parking",
        title="Parking",
        description="Whether and where guests can park.",
        fields=(
            FieldSpec("parking_available", "Parking available", T.BOOL, "Is parking available for guests?"),
            FieldSpec("parking_instructions", "Parking instructions", T.TEXT,
                      "Where exactly should guests park (spot number, garage, street, any cost)?",
                      required_if=("parking_available", True)),
        ),
    ),
    SectionSpec(
        key="safety",
        title="Safety equipment",
        description="Safety items present at the property.",
        fields=(
            FieldSpec("smoke_detector", "Smoke detector", T.BOOL, "Is there a working smoke detector?"),
            FieldSpec("co_detector", "Carbon monoxide detector", T.BOOL, "Is there a carbon monoxide detector?"),
            FieldSpec("fire_extinguisher", "Fire extinguisher", T.BOOL, "Is there a fire extinguisher?"),
            FieldSpec("first_aid_kit", "First aid kit", T.BOOL, "Is there a first aid kit?"),
        ),
    ),
    SectionSpec(
        key="housekeeping",
        title="Housekeeping",
        description="Cleaning, linens and trash.",
        fields=(
            FieldSpec("cleaning_provider", "Cleaning handled by", T.ENUM,
                      "Who will handle cleaning between stays (our team, your own cleaner, or a cleaning company)?",
                      choices=("our_team", "owner_cleaner", "cleaning_company")),
            FieldSpec("linens_provided", "Linens & towels provided", T.BOOL,
                      "Are linens and towels already at the property?"),
            FieldSpec("trash_instructions", "Trash / recycling", T.TEXT,
                      "Where does trash go and which day is collection?", required=False),
        ),
    ),
    SectionSpec(
        key="photos",
        title="Photos",
        description="Listing photos (links to images or a shared folder).",
        fields=(
            FieldSpec("photo_urls", "Photo links", T.URL_LIST,
                      "Please share links to property photos (or a Google Drive / Dropbox folder link).",
                      min_items=1),
            FieldSpec("needs_photographer", "Needs a photographer", T.BOOL,
                      "Would you like us to book a professional photographer?", required=False),
        ),
    ),
)

SECTION_BY_KEY = {s.key: s for s in SECTIONS}
FIELD_INDEX: dict[str, tuple[SectionSpec, FieldSpec]] = {
    f.key: (s, f) for s in SECTIONS for f in s.fields
}


def get_field(key: str) -> FieldSpec:
    return FIELD_INDEX[key][1]


def schema_for_prompt(field_keys: Optional[list[str]] = None) -> str:
    """Compact field description for the LLM extractor prompt."""
    lines = []
    for s in SECTIONS:
        for f in s.fields:
            if field_keys is not None and f.key not in field_keys:
                continue
            extra = ""
            if f.choices:
                extra = f" one of {list(f.choices)}"
            elif f.type == T.TIME:
                extra = " 24h HH:MM"
            elif f.type in (T.LIST, T.URL_LIST):
                extra = " list of strings"
            lines.append(f"- {f.key} ({f.type.value}{extra}): {f.label}")
    return "\n".join(lines)
