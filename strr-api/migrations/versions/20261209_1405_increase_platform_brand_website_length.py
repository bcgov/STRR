"""Increase platform and strata brand website length to 2048 (REGBACKLOG-438).

Revision ID: f83e152d66ce
Revises: 7d9e0f1a2b3c
Create Date: 2026-12-09 14:05:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f83e152d66ce"
down_revision = "7d9e0f1a2b3c"
branch_labels = None
depends_on = None

WEBSITE_COLUMN = "website"
NEW_WEBSITE_LENGTH = 2048
TABLE_OLD_LENGTHS = (
    ("platform_brands", 500),
    ("platform_brands_history", 500),
    ("strata_hotels", 1000),
    ("strata_hotels_history", 1000),
)


def upgrade():
    """Increase platform_brands and strata_hotels website column lengths to 2048."""
    for table_name, old_length in TABLE_OLD_LENGTHS:
        with op.batch_alter_table(table_name, schema=None) as batch_op:
            batch_op.alter_column(
                WEBSITE_COLUMN,
                existing_type=sa.String(length=old_length),
                type_=sa.String(length=NEW_WEBSITE_LENGTH),
                existing_nullable=False,
            )


def downgrade():
    """Revert platform_brands and strata_hotels website column lengths."""
    for table_name, old_length in reversed(TABLE_OLD_LENGTHS):
        with op.batch_alter_table(table_name, schema=None) as batch_op:
            batch_op.alter_column(
                WEBSITE_COLUMN,
                existing_type=sa.String(length=NEW_WEBSITE_LENGTH),
                type_=sa.String(length=old_length),
                existing_nullable=False,
            )
