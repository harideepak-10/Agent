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
    # key, name, category, rule, qty, condition_field, condition_value, price (CAD), store, description
    # Prices are typical estimates; replace the list with your master supply sheet via POST /catalog/import.
    ("smoke_detector", "Smoke detector", "Safety", QtyRule.per_bedroom_plus_one, 1, None, None, 25, "Amazon",
     "One per bedroom plus the living area."),
    ("co_detector", "Carbon monoxide detector", "Safety", QtyRule.fixed, 1, None, None, 35, "Amazon", None),
    ("fire_extinguisher", "Fire extinguisher", "Safety", QtyRule.fixed, 1, None, None, 40, "Home Depot",
     "Mounted near the kitchen."),
    ("first_aid_kit", "First aid kit", "Safety", QtyRule.fixed, 1, None, None, 20, "Walmart", None),
    ("duvet_cover", "Duvet cover", "Bedroom", QtyRule.per_bed, 1, None, None, 40, "IKEA", None),
    ("duvet", "Duvet", "Bedroom", QtyRule.per_bed, 1, None, None, 50, "IKEA", None),
    ("sheet_set", "Sheet set", "Bedroom", QtyRule.per_bed, 2, None, None, 45, "Amazon",
     "Two sets per bed so one can be washed between stays."),
    ("pillow", "Pillow", "Bedroom", QtyRule.per_bed, 2, None, None, 20, "Amazon", None),
    ("pillow_protector", "Pillow protector", "Bedroom", QtyRule.per_bed, 2, None, None, 12, "Amazon", None),
    ("mattress_encasement", "Mattress encasement", "Bedroom", QtyRule.per_bed, 1, None, None, 40, "Amazon", None),
    ("blackout_curtains", "Blackout curtains", "Bedroom", QtyRule.per_bedroom, 1, None, None, 45, "IKEA", None),
    ("hangers", "Clothes hangers", "Bedroom", QtyRule.per_bedroom, 10, None, None, 1.5, "Walmart", None),
    ("bath_towel_set", "Bath towel set", "Bath", QtyRule.per_bedroom, 1, None, None, 45, "Costco", None),
    ("shower_curtain_set", "Shower curtain rod and rings", "Bath", QtyRule.per_bathroom, 1, None, None, 30, "Amazon", None),
    ("plunger_brush", "Plunger and brush set", "Bath", QtyRule.per_bathroom, 1, None, None, 18, "Walmart", None),
    ("waste_bin_bath", "Bathroom waste bin", "Bath", QtyRule.per_bathroom, 1, None, None, 15, "IKEA", None),
    ("under_sink_organizer", "Under-sink organizer", "Bath", QtyRule.per_bathroom, 1, None, None, 25, "Amazon", None),
    ("hair_dryer", "Hair dryer", "Bath", QtyRule.fixed, 1, None, None, 30, "Amazon", None),
    ("cookware_set", "Cookware set", "Kitchen", QtyRule.fixed, 1, "has_kitchen", True, 110, "Amazon", None),
    ("cutlery_set", "Cutlery set", "Kitchen", QtyRule.fixed, 1, "has_kitchen", True, 35, "IKEA", None),
    ("wine_glass", "Wine glass", "Kitchen", QtyRule.per_bed, 1, "has_kitchen", True, 4, "IKEA", None),
    ("drinking_glass", "Drinking glass", "Kitchen", QtyRule.per_bed, 1, "has_kitchen", True, 3, "IKEA", None),
    ("kettle", "Electric kettle (1.7 L)", "Kitchen", QtyRule.fixed, 1, None, None, 35, "Amazon", None),
    ("toaster", "Toaster", "Kitchen", QtyRule.fixed, 1, None, None, 35, "Walmart", None),
    ("coffee_maker", "Coffee maker", "Kitchen", QtyRule.fixed, 1, None, None, 45, "Walmart", None),
    ("vacuum", "Vacuum", "Cleaning", QtyRule.fixed, 1, None, None, 120, "Amazon", None),
    ("mop", "Mop and bucket", "Cleaning", QtyRule.fixed, 1, None, None, 30, "Walmart", None),
    ("iron", "Iron", "Cleaning", QtyRule.fixed, 1, None, None, 35, "Amazon", None),
    ("ironing_board", "Ironing board", "Cleaning", QtyRule.fixed, 1, None, None, 40, "Amazon", None),
    ("key_lockbox", "Key lockbox", "Access", QtyRule.fixed, 1, None, None, 35, "Amazon",
     "Mark 'Not needed' if the property has a smart lock or keypad."),
]

# Chosen by hand for each unit's style; kept in the checklist but never added to orders automatically.
DECOR_ITEMS = [
    ("lamp", "Lamps", "Decor", 40), ("art", "Wall art", "Decor", 60), ("throw", "Throws", "Decor", 30),
    ("plant", "Plants", "Decor", 25), ("coffee_table", "Coffee table", "Decor", 120),
]


def seed_catalog(db: Session) -> None:
    if db.scalar(select(CatalogItem.id).limit(1)) is not None:
        return
    for key, name, cat, rule, qty, cf, cv, price, store, desc in DEFAULT_CATALOG:
        db.add(CatalogItem(key=key, name=name, category=cat, qty_rule=rule, qty=qty, condition_field=cf,
                           condition_value=cv, unit_price_estimate=price, store=store, description=desc,
                           item_type=name.split(" (")[0].lower()))
    for key, name, cat, price in DECOR_ITEMS:
        db.add(CatalogItem(key=key, name=name, category=cat, qty_rule=QtyRule.fixed, qty=1,
                           unit_price_estimate=price, is_decor=True, item_type=name.lower()))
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
