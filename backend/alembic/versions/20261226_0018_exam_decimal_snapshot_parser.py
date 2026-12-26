"""Correct decimal snapshot parsing in campusos_jsonb_to_numeric.

Revision ID: 20261226_0018
Revises: 20261226_0017
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261226_0018"
down_revision: str | Sequence[str] | None = "20261226_0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Replace campusos_jsonb_to_numeric(JSONB) with a backslash-free decimal character class
    # `[.]` and result-domain-aligned bounds:
    # - `examination_results.total_marks_obtained`: Numeric(8, 2) >= 0 (<= 6 int digits, <= 2 dp)
    # - `examination_results.percentage`: Numeric(6, 2) >= 0 (0..100, <= 2 dp)
    # Negative/signed strings, scientific notation, excessive precision (>2 dp),
    # excessive integer length (>6 digits), malformed inputs, and unsupported JSON types
    # return NULL.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_jsonb_to_numeric(val JSONB)
        RETURNS NUMERIC AS $$
        DECLARE
          vtype TEXT;
          raw_txt TEXT;
        BEGIN
          IF val IS NULL THEN
            RETURN NULL;
          END IF;
          vtype := jsonb_typeof(val);
          IF vtype = 'string' THEN
            raw_txt := val #>> '{}';
          ELSIF vtype = 'number' THEN
            raw_txt := val::text;
          ELSE
            RETURN NULL;
          END IF;

          IF raw_txt !~ '^[0-9]{1,6}([.][0-9]{1,2})?$' THEN
            RETURN NULL;
          END IF;

          RETURN raw_txt::numeric;
        EXCEPTION
          WHEN OTHERS THEN
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )


def downgrade() -> None:
    # Restore the exact parser implementation from migration 20261226_0017 without
    # modifying created_txid, xid8 triggers, indexes, or snapshot verification triggers.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_jsonb_to_numeric(val JSONB)
        RETURNS NUMERIC AS $$
        DECLARE
          vtype TEXT;
          raw_txt TEXT;
        BEGIN
          IF val IS NULL THEN
            RETURN NULL;
          END IF;
          vtype := jsonb_typeof(val);
          IF vtype = 'string' THEN
            raw_txt := val #>> '{}';
          ELSIF vtype = 'number' THEN
            raw_txt := val::text;
          ELSE
            RETURN NULL;
          END IF;

          IF raw_txt !~ '^[+-]?[0-9]{1,10}(\\.[0-9]{1,4})?$' THEN
            RETURN NULL;
          END IF;

          RETURN raw_txt::numeric;
        EXCEPTION
          WHEN OTHERS THEN
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )
