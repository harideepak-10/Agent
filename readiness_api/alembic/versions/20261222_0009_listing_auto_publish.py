
"""Add per-listing automatic publishing preference."""

from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    columns = {
        column["name"]
        for column in inspector.get_columns("listing_drafts")
    }

    if "auto_publish_enabled" not in columns:
        op.add_column(
            "listing_drafts",
            sa.Column(
                "auto_publish_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    columns = {
        column["name"]
        for column in inspector.get_columns("listing_drafts")
    }

    if "auto_publish_enabled" in columns:
        op.drop_column("listing_drafts", "auto_publish_enabled")
