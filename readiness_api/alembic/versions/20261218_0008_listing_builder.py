"""Add listing drafts and listing photo references.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "listing_drafts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("property_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("nickname", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("property_type", sa.String(length=80), nullable=True),
        sa.Column("location", sa.JSON(), nullable=False),
        sa.Column("accommodation", sa.JSON(), nullable=False),
        sa.Column("amenities", sa.JSON(), nullable=False),
        sa.Column("check_in_features", sa.JSON(), nullable=False),
        sa.Column("missing_information", sa.JSON(), nullable=False),
        sa.Column("content_status", sa.String(length=20), nullable=False),
        sa.Column("generation_method", sa.String(length=30), nullable=False),
        sa.Column("ai_used", sa.Boolean(), nullable=False),
        sa.Column("nightly_rate", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("timezone", sa.String(length=80), nullable=True),
        sa.Column("min_nights", sa.Integer(), nullable=False),
        sa.Column("max_nights", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approved_by", sa.String(length=200), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("guesty_listing_id", sa.String(length=100), nullable=True),
        sa.Column("guesty_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("guesty_response", sa.JSON(), nullable=True),
        sa.Column("angel_host_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["property_id"], ["properties.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_listing_drafts_property_id"), "listing_drafts", ["property_id"], unique=False)
    op.create_index(op.f("ix_listing_drafts_status"), "listing_drafts", ["status"], unique=False)
    op.create_index(op.f("ix_listing_drafts_guesty_listing_id"), "listing_drafts", ["guesty_listing_id"], unique=False)

    op.create_table(
        "listing_photos",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("listing_id", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=True),
        sa.Column("source_url", sa.String(length=2000), nullable=True),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("caption", sa.String(length=300), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("is_cover", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["listing_id"], ["listing_drafts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_listing_photos_listing_id"), "listing_photos", ["listing_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_listing_photos_listing_id"), table_name="listing_photos")
    op.drop_table("listing_photos")
    op.drop_index(op.f("ix_listing_drafts_guesty_listing_id"), table_name="listing_drafts")
    op.drop_index(op.f("ix_listing_drafts_status"), table_name="listing_drafts")
    op.drop_index(op.f("ix_listing_drafts_property_id"), table_name="listing_drafts")
    op.drop_table("listing_drafts")
