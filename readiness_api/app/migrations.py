"""
Database changes, run on start-up. They are Alembic migrations in alembic/versions/.

After changing app/models.py:
    cd readiness_api
    alembic revision --autogenerate -m "what changed"
Read the new file (autogenerate can miss renames and enum changes), then commit it. The next start applies it.
"""
from __future__ import annotations

import logging
import os

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

log = logging.getLogger(__name__)
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # readiness_api/
BASELINE = "0001"


def _config(conn: Connection) -> Config:
    cfg = Config(os.path.join(HERE, "alembic.ini"))
    cfg.attributes["connection"] = conn
    cfg.attributes["configure_logging"] = False     # keep the app's own logging set-up
    return cfg


def run(engine: Engine) -> None:
    with engine.begin() as conn:
        tables = set(inspect(conn).get_table_names())
        cfg = _config(conn)
        if "alembic_version" not in tables and "properties" in tables:
            log.info("Database from before Alembic: bringing it up to %s", BASELINE)
            _update_pre_alembic_database(conn)
            command.stamp(cfg, BASELINE)
        command.upgrade(cfg, "head")


def _update_pre_alembic_database(conn: Connection) -> None:
    """Databases made before the switch to Alembic were built with create_all plus these column additions.
    Bring one to the starting schema (0001) so Alembic can take over. Runs once per such database."""
    from .db import Base
    from . import models  # noqa: F401

    # Tables added after the database was first made. Only tables that exist in 0001.
    baseline_tables = {"catalog_items", "online_prices", "properties", "stored_files", "users", "vendors",
                       "inspections", "purchase_requests", "findings", "inspection_items", "tracking_events",
                       "inspection_photos", "purchase_lines"}
    Base.metadata.create_all(conn, tables=[t for t in Base.metadata.sorted_tables if t.name in baseline_tables])

    insp = inspect(conn)
    json_type = "JSON" if conn.dialect.name == "postgresql" else "TEXT"

    def add(table: str, column: str, typ: str) -> None:
        if column not in {c["name"] for c in insp.get_columns(table)}:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {typ}"))

    add("properties", "excluded_items", f"{json_type} DEFAULT '[]'")
    add("properties", "photo_path", "VARCHAR(300)")
    add("inspection_items", "not_applicable", "BOOLEAN DEFAULT FALSE")
    add("purchase_requests", "group_id", "VARCHAR(40)")
    add("purchase_requests", "buy_online", "BOOLEAN DEFAULT FALSE")
    for col, typ in (("pricing", "VARCHAR(20)"), ("reply_by", "TIMESTAMP WITH TIME ZONE"),
                     ("tracking_id", "VARCHAR(64)"), ("tracking_status", "VARCHAR(200)"),
                     ("tracking_checked_at", "TIMESTAMP WITH TIME ZONE")):
        add("purchase_requests", col, typ)
    add("purchase_lines", "buy_url", "VARCHAR(1000)")
    add("purchase_lines", "buy_store", "VARCHAR(60)")
    # Kitchen / smart-lock are now handled per property with "Not needed here" in the inspection.
    conn.execute(text("UPDATE catalog_items SET condition_field = NULL, condition_value = NULL "
                      "WHERE condition_field IN ('has_kitchen', 'self_checkin')"))
