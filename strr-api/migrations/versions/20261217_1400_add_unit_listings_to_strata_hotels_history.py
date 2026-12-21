"""Add unit_listings to strata_hotels_history and CDC history/mapping indexes (REGBACKLOG-466).

Revision ID: c4d5e6f7a8b9
Revises: f83e152d66ce
Create Date: 2026-12-17 14:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
# pylint: disable=invalid-name
revision = "c4d5e6f7a8b9"
down_revision = "f83e152d66ce"
branch_labels = None
depends_on = None

CONCURRENT_INDEXES = (
    # Targeted registration_id + changed composite indexes for history watermark lookups
    ("ix_rental_properties_history_reg_id_changed", "ON rental_properties_history (registration_id, changed)", False),
    (
        "ix_platform_registration_history_reg_id_changed",
        "ON platform_registration_history (registration_id, changed)",
        False,
    ),
    (
        "ix_strata_hotel_registration_history_reg_id_changed",
        "ON strata_hotel_registration_history (registration_id, changed)",
        False,
    ),
    # CDC changed timestamp indexes for linked entity history tables
    ("ix_platforms_history_changed", "ON platforms_history (changed)", False),
    ("ix_strata_hotels_history_changed", "ON strata_hotels_history (changed)", False),
    # FK join indexes for linked entity history CDC branches
    ("ix_platform_registration_platform_id", "ON platform_registration (platform_id)", False),
    ("ix_strata_hotel_registration_strata_hotel_id", "ON strata_hotel_registration (strata_hotel_id)", False),
    # Exact/IN unique registration_number lookups (restoring uniqueness from model) & JWT user lookups
    ("ix_registrations_registration_number", "ON registrations (registration_number)", True),
    ("ix_users_idp_userid", "ON users (idp_userid)", False),
)


def _assert_no_duplicate_registration_numbers(conn) -> None:
    """Fail with an actionable error before creating a unique index if duplicates exist."""
    duplicates = conn.execute(sa.text("""
            SELECT registration_number, COUNT(*)
            FROM registrations
            WHERE registration_number IS NOT NULL
            GROUP BY registration_number
            HAVING COUNT(*) > 1
            LIMIT 5
            """)).fetchall()
    if duplicates:
        raise RuntimeError(
            f"Cannot create unique index ix_registrations_registration_number; duplicate values exist: {duplicates}"
        )


def _get_index_state(conn, index_name: str):
    """Return (indisvalid, indisunique) for index_name on visible schemas, or None if absent."""
    row = conn.execute(
        sa.text("""
            SELECT i.indisvalid, i.indisunique
            FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = ANY(current_schemas(false))
              AND c.relname = :name
            """),
        {"name": index_name},
    ).fetchone()
    return (bool(row[0]), bool(row[1])) if row is not None else None


def _drop_index_if_exists(conn, index_name: str) -> None:
    """Drop an index concurrently only when it exists in current_schema()."""
    if _get_index_state(conn, index_name) is not None:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}")


def _create_validated_concurrent_index(
    conn, target_name: str, definition: str, unique: bool, check_reg_dups: bool
) -> None:
    """Build target_name concurrently (dropping any invalid leftover first) and verify pg_index state."""
    state = _get_index_state(conn, target_name)
    if state == (True, unique):
        return
    if state is not None:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {target_name}")
    if check_reg_dups:
        _assert_no_duplicate_registration_numbers(conn)
    unique_sql = "UNIQUE " if unique else ""
    op.execute(f"CREATE {unique_sql}INDEX CONCURRENTLY {target_name} {definition}")
    if _get_index_state(conn, target_name) != (True, unique):
        raise RuntimeError(f"Concurrent index build did not produce a valid index: {target_name}")


def _recover_interrupted_swap(conn, index_name: str, temp_name: str, old_name: str, unique: bool) -> None:
    """Finish or roll back a rename swap if a previous run stopped with index_name absent and old_name present."""
    if _get_index_state(conn, index_name) is not None:
        return
    old_state = _get_index_state(conn, old_name)
    if old_state is None:
        return
    if _get_index_state(conn, temp_name) == (True, unique):
        op.execute(f"ALTER INDEX {temp_name} RENAME TO {index_name}")
        _drop_index_if_exists(conn, old_name)
        return
    if old_state[0]:
        op.execute(f"ALTER INDEX {old_name} RENAME TO {index_name}")
    else:
        _drop_index_if_exists(conn, old_name)


def _ensure_concurrent_index(conn, index_name: str, definition: str, unique: bool = False) -> None:
    """Create or replace a concurrent index without leaving the table unindexed during replacement."""
    temp_name = f"{index_name}__new"
    old_name = f"{index_name}__old"
    check_reg_dups = unique and index_name == "ix_registrations_registration_number"

    _recover_interrupted_swap(conn, index_name, temp_name, old_name, unique)
    existing = _get_index_state(conn, index_name)
    if existing == (True, unique):
        _drop_index_if_exists(conn, temp_name)
        _drop_index_if_exists(conn, old_name)
        return

    _drop_index_if_exists(conn, old_name)
    if existing is not None and existing[0]:
        # Valid index with mismatched uniqueness: build replacement under temp_name before swapping.
        _create_validated_concurrent_index(conn, temp_name, definition, unique, check_reg_dups)
        op.execute(f"ALTER INDEX {index_name} RENAME TO {old_name}")
        op.execute(f"ALTER INDEX {temp_name} RENAME TO {index_name}")
        _drop_index_if_exists(conn, old_name)
        return

    # No valid live index exists: promote an already-valid temp index if present, else build directly.
    if _get_index_state(conn, temp_name) == (True, unique):
        _drop_index_if_exists(conn, index_name)
        op.execute(f"ALTER INDEX {temp_name} RENAME TO {index_name}")
        return

    _drop_index_if_exists(conn, temp_name)
    _create_validated_concurrent_index(conn, index_name, definition, unique, check_reg_dups)


def upgrade():
    """Add missing unit_listings history column idempotently and valid concurrent CDC/lookup indexes."""
    op.execute("ALTER TABLE strata_hotels_history ADD COLUMN IF NOT EXISTS unit_listings JSON")

    if op.get_context().as_sql:
        for index_name, definition, unique in CONCURRENT_INDEXES:
            unique_sql = "UNIQUE " if unique else ""
            op.execute(f"CREATE {unique_sql}INDEX CONCURRENTLY IF NOT EXISTS {index_name} {definition}")
        return

    with op.get_context().autocommit_block():
        conn = op.get_bind()
        for index_name, definition, unique in CONCURRENT_INDEXES:
            _ensure_concurrent_index(conn, index_name, definition, unique)


def downgrade():
    """Drop concurrent CDC history/lookup indexes and remove unit_listings history column."""
    with op.get_context().autocommit_block():
        for index_name, _, _ in reversed(CONCURRENT_INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}__new")
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}__old")
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}")

    op.execute("ALTER TABLE strata_hotels_history DROP COLUMN IF EXISTS unit_listings")
