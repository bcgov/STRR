"""Add partial composite keyset indexes for POST /applications:query CDC pagination.

Revision ID: 7d9e0f1a2b3c
Revises: 3b5f3dc887bd
Create Date: 2026-12-10 10:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "7d9e0f1a2b3c"
down_revision = "3b5f3dc887bd"
branch_labels = None
depends_on = None


CONCURRENT_INDEXES = (
    (
        "ix_application_query_linked_modified_id",
        "ON application ((COALESCE(modified, created)) ASC, id ASC) "
        "WHERE registration_id IS NOT NULL AND status <> 'DRAFT'",
    ),
    (
        "ix_application_query_submitted_modified_id",
        "ON application ((COALESCE(modified, created)) ASC, id ASC) " "WHERE status <> 'DRAFT'",
    ),
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for index_name, definition in CONCURRENT_INDEXES:
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {index_name} {definition}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for index_name, _ in reversed(CONCURRENT_INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}")
