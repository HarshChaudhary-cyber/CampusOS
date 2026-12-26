"""Harden timetable session trigger against published-session reparenting.

Revision ID: 20261226_0011
Revises: 20261225_0010
Create Date: 2026-12-26 10:15:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261226_0011"
down_revision: str | None = "20261225_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_draft_timetable_session_write()
        RETURNS TRIGGER AS $$
        DECLARE
          src_status TEXT;
          dest_status TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            SELECT status INTO src_status
            FROM timetables
            WHERE id = OLD.timetable_id
              AND tenant_id = OLD.tenant_id;

            IF src_status IS NULL THEN
              RAISE EXCEPTION
                'TIMETABLE_NOT_DRAFT: original parent timetable not found for delete';
            END IF;
            IF src_status = 'published' THEN
              RAISE EXCEPTION
                'TIMETABLE_PUBLISHED_IMMUTABLE: published sessions cannot be deleted';
            END IF;
            IF src_status <> 'draft' THEN
              RAISE EXCEPTION
                'TIMETABLE_NOT_DRAFT: sessions may only be deleted from draft timetables';
            END IF;
            RETURN OLD;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
              RAISE EXCEPTION
                'TIMETABLE_SESSION_TENANT_IMMUTABLE: session tenant cannot change';
            END IF;

            SELECT status INTO src_status
            FROM timetables
            WHERE id = OLD.timetable_id
              AND tenant_id = OLD.tenant_id;

            IF src_status IS NULL THEN
              RAISE EXCEPTION
                'TIMETABLE_NOT_DRAFT: original parent timetable not found for update';
            END IF;
            IF src_status = 'published' THEN
              RAISE EXCEPTION
                'TIMETABLE_PUBLISHED_IMMUTABLE: published sessions cannot change or move';
            END IF;
            IF src_status <> 'draft' THEN
              RAISE EXCEPTION
                'TIMETABLE_NOT_DRAFT: original timetable must be draft to change or move';
            END IF;
          END IF;

          SELECT status INTO dest_status
          FROM timetables
          WHERE id = NEW.timetable_id
            AND tenant_id = NEW.tenant_id;

          IF dest_status IS NULL THEN
            RAISE EXCEPTION
              'TIMETABLE_NOT_DRAFT: destination timetable not found in same tenant';
          END IF;
          IF dest_status = 'published' THEN
            RAISE EXCEPTION
              'TIMETABLE_PUBLISHED_IMMUTABLE: sessions cannot target a published timetable';
          END IF;
          IF dest_status <> 'draft' THEN
            RAISE EXCEPTION
              'TIMETABLE_NOT_DRAFT: destination timetable must be in draft status';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_draft_timetable_session_write()
        RETURNS TRIGGER AS $$
        DECLARE
          parent_status TEXT;
          target_tt_id UUID;
          target_tenant_id UUID;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            target_tt_id := OLD.timetable_id;
            target_tenant_id := OLD.tenant_id;
          ELSE
            target_tt_id := NEW.timetable_id;
            target_tenant_id := NEW.tenant_id;
          END IF;

          SELECT status INTO parent_status
          FROM timetables
          WHERE id = target_tt_id
            AND tenant_id = target_tenant_id;

          IF parent_status IS NULL OR parent_status <> 'draft' THEN
            RAISE EXCEPTION 'TIMETABLE_NOT_DRAFT: sessions may only be changed on draft timetables';
          END IF;

          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
