"""Catalog: where it's bought, product link, item type, decor flag.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('catalog_items', schema=None) as batch_op:
        batch_op.add_column(sa.Column('store', sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column('product_url', sa.String(length=1000), nullable=True))
        batch_op.add_column(sa.Column('item_type', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('is_decor', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('catalog_items', schema=None) as batch_op:
        batch_op.drop_column('is_decor')
        batch_op.drop_column('item_type')
        batch_op.drop_column('product_url')
        batch_op.drop_column('store')
