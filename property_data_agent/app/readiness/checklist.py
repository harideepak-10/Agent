"""
Readiness checklist: what every property must have before guests arrive.

Each item says how many are needed (often scaled by beds / guests / bedrooms) and
how many are already there, based on what the owner told the data collection agent.
Edit CATALOG to change items, quantities, suppliers' SKUs or estimated prices.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

Data = dict[str, object]   # flat field_key -> value from the onboarding session


@dataclass(frozen=True)
class ChecklistItem:
    key: str
    name: str
    category: str
    sku: str                    # supplier product code (replace with the real supplier's SKU)
    unit_price: float           # estimate, in settings.currency
    # how many the property needs; None = can't tell yet (owner hasn't answered)
    need: Callable[[Data], Optional[int]]
    # how many are already there; None = can't tell yet
    have: Callable[[Data], Optional[int]]
    why: str                    # shown to the team / client


def _int(d: Data, k: str) -> Optional[int]:
    v = d.get(k)
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _bool_have(key: str, qty: Callable[[Data], Optional[int]]):
    """Owner answered yes → we have what's needed; no → 0; unanswered → unknown."""
    def have(d: Data) -> Optional[int]:
        v = d.get(key)
        if v is True:
            return qty(d)
        if v is False:
            return 0
        return None
    return have


def _one(_: Data) -> int:
    return 1


def _smoke_need(d: Data) -> Optional[int]:
    bedrooms = _int(d, "bedrooms")
    return None if bedrooms is None else max(1, bedrooms) + 1   # one per bedroom + living area


def _linen_need(d: Data) -> Optional[int]:
    beds = _int(d, "beds")
    return None if beds is None else beds * 2                   # one on the bed, one in the wash


def _towel_need(d: Data) -> Optional[int]:
    guests = _int(d, "max_guests")
    return None if guests is None else guests * 2


def _lockbox_need(d: Data) -> Optional[int]:
    method = d.get("checkin_method")
    if method is None:
        return None
    return 1 if method in ("key_handover", "other") else 0      # self check-in is required


def _lockbox_have(d: Data) -> Optional[int]:
    method = d.get("checkin_method")
    if method is None:
        return None
    return 1 if method in ("smart_lock", "keypad", "lockbox", "front_desk") else 0


def _kitchen_need(d: Data) -> Optional[int]:
    amenities = d.get("amenities")
    if amenities is None:
        return None
    has_kitchen = any("kitchen" in str(a).lower() for a in amenities)  # type: ignore[union-attr]
    return 1 if has_kitchen else 0


CATALOG: tuple[ChecklistItem, ...] = (
    ChecklistItem("smoke_detector", "Smoke detector", "Safety", "SAF-SMOKE-01", 1200,
                  _smoke_need, _bool_have("smoke_detector", _smoke_need),
                  "One per bedroom plus the living area."),
    ChecklistItem("co_detector", "Carbon monoxide detector", "Safety", "SAF-CO-01", 2200,
                  _one, _bool_have("co_detector", _one), "Required for guest safety."),
    ChecklistItem("fire_extinguisher", "Fire extinguisher (2 kg)", "Safety", "SAF-EXT-2KG", 1800,
                  _one, _bool_have("fire_extinguisher", _one), "One near the kitchen."),
    ChecklistItem("first_aid_kit", "First aid kit", "Safety", "SAF-FAK-01", 900,
                  _one, _bool_have("first_aid_kit", _one), "Kept in an easy-to-find place."),
    ChecklistItem("smart_lockbox", "Key lockbox (self check-in)", "Access", "ACC-LOCKBOX-01", 2500,
                  _lockbox_need, _lockbox_have, "Guests need to check in without meeting anyone."),
    ChecklistItem("bed_linen_set", "Bed linen set", "Linen", "LIN-BED-QUEEN", 1600,
                  _linen_need, lambda d: _int(d, "linen_sets_count"),
                  "Two sets per bed so one can be washed between stays."),
    ChecklistItem("towel_set", "Towel set (bath + hand)", "Linen", "LIN-TOWEL-SET", 700,
                  _towel_need, lambda d: _int(d, "towel_sets_count"), "Two sets per guest."),
    ChecklistItem("kitchen_starter_kit", "Kitchen starter kit", "Kitchen", "KIT-STARTER-01", 6500,
                  _kitchen_need, _bool_have("kitchen_basics", _kitchen_need),
                  "Cookware, plates, cutlery and glasses."),
    ChecklistItem("toiletries_kit", "Toiletries starter kit", "Bathroom", "BTH-TOILETRY-01", 1500,
                  _one, _bool_have("toiletries_stocked", _one), "Soap, shampoo, toilet paper."),
)

ITEM_BY_KEY = {i.key: i for i in CATALOG}

# When an order line is installed, update what the owner told us so the gap closes.
INSTALL_UPDATES: dict[str, Callable[[Data, int], dict]] = {
    "smoke_detector": lambda d, q: {"smoke_detector": True},
    "co_detector": lambda d, q: {"co_detector": True},
    "fire_extinguisher": lambda d, q: {"fire_extinguisher": True},
    "first_aid_kit": lambda d, q: {"first_aid_kit": True},
    "smart_lockbox": lambda d, q: {"checkin_method": "lockbox"},
    "bed_linen_set": lambda d, q: {"linen_sets_count": (_int(d, "linen_sets_count") or 0) + q},
    "towel_set": lambda d, q: {"towel_sets_count": (_int(d, "towel_sets_count") or 0) + q},
    "kitchen_starter_kit": lambda d, q: {"kitchen_basics": True},
    "toiletries_kit": lambda d, q: {"toiletries_stocked": True},
}
