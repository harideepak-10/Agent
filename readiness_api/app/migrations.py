"""Small start-up migrations for databases created by earlier versions."""
from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def run(engine: Engine) -> None:
    insp = inspect(engine)
    json_type = "JSON" if engine.dialect.name == "postgresql" else "TEXT"
    with engine.begin() as conn:
        cols = {c["name"] for c in insp.get_columns("properties")}
        if "excluded_items" not in cols:
            conn.execute(text(f"ALTER TABLE properties ADD COLUMN excluded_items {json_type} DEFAULT '[]'"))
        if "photo_path" not in cols:
            conn.execute(text("ALTER TABLE properties ADD COLUMN photo_path VARCHAR(300)"))
        cols = {c["name"] for c in insp.get_columns("inspection_items")}
        if "not_applicable" not in cols:
            conn.execute(text("ALTER TABLE inspection_items ADD COLUMN not_applicable BOOLEAN DEFAULT FALSE"))
        cols = {c["name"] for c in insp.get_columns("purchase_requests")}
        if "group_id" not in cols:
            conn.execute(text("ALTER TABLE purchase_requests ADD COLUMN group_id VARCHAR(40)"))
        if "buy_online" not in cols:
            conn.execute(text("ALTER TABLE purchase_requests ADD COLUMN buy_online BOOLEAN DEFAULT FALSE"))
        for col, typ in (("pricing", "VARCHAR(20)"), ("reply_by", "TIMESTAMP WITH TIME ZONE"),
                         ("tracking_id", "VARCHAR(64)"), ("tracking_status", "VARCHAR(200)"),
                         ("tracking_checked_at", "TIMESTAMP WITH TIME ZONE")):
            if col not in cols:
                conn.execute(text(f"ALTER TABLE purchase_requests ADD COLUMN {col} {typ}"))
        cols = {c["name"] for c in insp.get_columns("purchase_lines")}
        if "buy_url" not in cols:
            conn.execute(text("ALTER TABLE purchase_lines ADD COLUMN buy_url VARCHAR(1000)"))
        if "buy_store" not in cols:
            conn.execute(text("ALTER TABLE purchase_lines ADD COLUMN buy_store VARCHAR(60)"))
        # Kitchen / smart-lock are now handled per property with "Not needed here" in the inspection.
        conn.execute(text("UPDATE catalog_items SET condition_field = NULL, condition_value = NULL "
                          "WHERE condition_field IN ('has_kitchen', 'self_checkin')"))
