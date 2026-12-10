"""Database migrations (alembic/versions) build the same tables the models describe, and old databases upgrade."""
import os
import tempfile

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app import migrations
from app.db import Base, make_engine


def _engine(name):
    return make_engine(f"sqlite:///{os.path.join(tempfile.mkdtemp(), name)}")


def _head(conn):
    return ScriptDirectory.from_config(migrations._config(conn)).get_current_head()


def test_migrations_match_the_models():
    engine = _engine("fresh.db")
    migrations.run(engine)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
        assert diff == [], f"app/models.py and alembic/versions differ. Make a migration: {diff}"
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == _head(conn)
    migrations.run(engine)   # running again changes nothing


def test_database_from_before_alembic_is_upgraded_and_keeps_its_data():
    engine = _engine("old.db")
    with engine.begin() as conn:      # the starting schema, without Alembic's own table: how the first versions looked
        command.upgrade(migrations._config(conn), migrations.BASELINE)
        conn.execute(text("DROP TABLE alembic_version"))
    with engine.begin() as conn:      # and even earlier: some columns and a table missing
        conn.execute(text("ALTER TABLE properties DROP COLUMN photo_path"))
        conn.execute(text("ALTER TABLE purchase_lines DROP COLUMN buy_store"))
        conn.execute(text("DROP TABLE stored_files"))
        conn.execute(text("INSERT INTO properties (code, name, bedrooms, bathrooms, beds, max_guests, has_kitchen, "
                          "self_checkin, excluded_items, stage, created_at, updated_at) VALUES ('OLD-1', 'Old villa', "
                          "2, 1, 2, 4, 1, 0, '[]', 'ready', '2026-01-01', '2026-01-01')"))

    migrations.run(engine)

    with engine.connect() as conn:
        insp = inspect(conn)
        assert "photo_path" in {c["name"] for c in insp.get_columns("properties")}
        assert "buy_store" in {c["name"] for c in insp.get_columns("purchase_lines")}
        assert "stored_files" in insp.get_table_names()
        assert conn.execute(text("SELECT name FROM properties WHERE code = 'OLD-1'")).scalar() == "Old villa"
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == _head(conn)
        assert "notifications" in insp.get_table_names()       # the later migrations ran too
