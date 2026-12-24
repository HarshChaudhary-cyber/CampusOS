"""Harden academic foundation concurrency, exclusion constraints, and active year uniqueness.

Revision ID: 20261224_0006
Revises: 20261224_0005
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261224_0006"
down_revision: str | Sequence[str] | None = "20261224_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Install btree_gist only if not already present (safe when pre-provisioned by a DBA
    # or already shared by other database objects; trusted in PostgreSQL 16+).
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'btree_gist') THEN
            CREATE EXTENSION btree_gist;
          END IF;
        END
        $$;
        """
    )

    # Prevent concurrent overlapping non-archived academic years within a tenant.
    op.execute(
        """
        ALTER TABLE academic_years
          ADD CONSTRAINT excl_academic_years_no_overlap
          EXCLUDE USING gist (
            tenant_id WITH =,
            daterange(start_date, end_date, '[]') WITH &&
          )
          WHERE (status <> 'archived');
        """
    )

    # Enforce at most one active academic year per tenant under concurrent activations.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_academic_years_one_active_per_tenant
          ON academic_years (tenant_id)
          WHERE (status = 'active');
        """
    )

    # Prevent concurrent overlapping non-archived academic terms within a tenant's academic year.
    op.execute(
        """
        ALTER TABLE academic_terms
          ADD CONSTRAINT excl_academic_terms_no_overlap
          EXCLUDE USING gist (
            tenant_id WITH =,
            academic_year_id WITH =,
            daterange(start_date, end_date, '[]') WITH &&
          )
          WHERE (status <> 'archived');
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE academic_terms DROP CONSTRAINT IF EXISTS excl_academic_terms_no_overlap;"
    )
    op.execute("DROP INDEX IF EXISTS uq_academic_years_one_active_per_tenant;")
    op.execute(
        "ALTER TABLE academic_years DROP CONSTRAINT IF EXISTS excl_academic_years_no_overlap;"
    )
    # Intentionally retain `btree_gist` on downgrade: dropping a shared extension
    # could break pre-existing objects or fail ownership checks if pre-installed by a DBA.
