"""Default readiness catalog (seeded on first start) and quantity rules.

Change items, quantities, prices and SKUs through the /catalog API — this file only
provides the starting list.
"""
from __future__ import annotations

import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import CatalogItem, Property, QtyRule

DEFAULT_CATALOG = [
    # key, name, category, rule, qty, condition_field, condition_value, price, description
    ("smoke_detector", "Smoke detector", "Safety", QtyRule.per_bedroom_plus_one, 1, None, None, 1200,
     "One per bedroom plus the living area."),
    ("co_detector", "Carbon monoxide detector", "Safety", QtyRule.fixed, 1, None, None, 2200, None),
    ("fire_extinguisher", "Fire extinguisher (2 kg)", "Safety", QtyRule.fixed, 1, None, None, 1800,
     "Mounted near the kitchen."),
    ("first_aid_kit", "First aid kit", "Safety", QtyRule.fixed, 1, None, None, 900, None),
    ("key_lockbox", "Key lockbox", "Access", QtyRule.fixed, 1, "self_checkin", False, 2500,
     "Needed when the property has no smart lock / keypad."),
    ("bed_linen_set", "Bed linen set", "Linen", QtyRule.per_bed, 2, None, None, 1600,
     "Two sets per bed so one can be washed between stays."),
    ("pillow", "Pillow", "Linen", QtyRule.per_bed, 2, None, None, 450, None),
    ("towel_set", "Towel set (bath + hand)", "Linen", QtyRule.per_guest, 2, None, None, 700, None),
    ("bath_mat", "Bath mat", "Bathroom", QtyRule.per_bathroom, 1, None, None, 350, None),
    ("toiletries_kit", "Toiletries starter kit", "Bathroom", QtyRule.per_bathroom, 1, None, None, 600,
     "Soap, shampoo, toilet paper."),
    ("hair_dryer", "Hair dryer", "Bathroom", QtyRule.fixed, 1, None, None, 1500, None),
    ("cookware_set", "Cookware set", "Kitchen", QtyRule.fixed, 1, "has_kitchen", True, 4500, None),
    ("dinner_set", "Dinner set (plates, bowls)", "Kitchen", QtyRule.per_guest, 1, "has_kitchen", True, 400,
     "One place setting per guest."),
    ("cutlery_set", "Cutlery set", "Kitchen", QtyRule.per_guest, 1, "has_kitchen", True, 250, None),
    ("glasses", "Drinking glass", "Kitchen", QtyRule.per_guest, 1, "has_kitchen", True, 120, None),
    ("kettle", "Electric kettle", "Kitchen", QtyRule.fixed, 1, "has_kitchen", True, 1300, None),
    ("iron", "Iron and board", "Laundry", QtyRule.fixed, 1, None, None, 2200, None),
    ("hangers", "Clothes hangers", "Bedroom", QtyRule.per_bedroom, 10, None, None, 30, None),
]


def seed_catalog(db: Session) -> None:
    if db.scalar(select(CatalogItem.id).limit(1)) is not None:
        return
    for key, name, cat, rule, qty, cf, cv, price, desc in DEFAULT_CATALOG:
        db.add(CatalogItem(key=key, name=name, category=cat, qty_rule=rule, qty=qty, condition_field=cf,
                           condition_value=cv, unit_price_estimate=price, description=desc))
    db.commit()


def applies_to(item: CatalogItem, prop: Property) -> bool:
    if not item.active:
        return False
    if item.condition_field:
        return bool(getattr(prop, item.condition_field, None)) == bool(item.condition_value)
    return True


def required_qty(item: CatalogItem, prop: Property) -> float:
    if not applies_to(item, prop):
        return 0
    q = item.qty
    rule = item.qty_rule
    if rule == QtyRule.fixed:
        return q
    if rule == QtyRule.per_bed:
        return q * max(prop.beds or 0, 0)
    if rule == QtyRule.per_guest:
        return q * max(prop.max_guests or 0, 0)
    if rule == QtyRule.per_bedroom:
        return q * max(prop.bedrooms or 0, 1)
    if rule == QtyRule.per_bedroom_plus_one:
        return q * max(prop.bedrooms or 0, 1) + 1
    if rule == QtyRule.per_bathroom:
        return q * math.ceil(prop.bathrooms or 1)
    return q
