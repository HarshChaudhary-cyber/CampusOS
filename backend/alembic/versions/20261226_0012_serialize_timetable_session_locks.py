"""Serialize child session writes with parent timetable row locks.

Revision ID: 20261226_0012
Revises: 20261226_0011
Create Date: 2026-12-26 11:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261226_0012"
down_revision: str | None = "20261226_0011"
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
          id_first UUID;
          id_second UUID;
          st_first TEXT;
          st_second TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            SELECT status INTO src_status
            FROM timetables
            WHERE id = OLD.timetable_id
              AND tenant_id = OLD.tenant_id
            FOR UPDATE;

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

            IF OLD.timetable_id = NEW.timetable_id THEN
              SELECT status INTO src_status
              FROM timetables
              WHERE id = OLD.timetable_id
                AND tenant_id = OLD.tenant_id
              FOR UPDATE;
              dest_status := src_status;
            ELSE
              -- Acquire parent locks in deterministic ascending UUID order to avoid
              -- cross-timetable AB-BA deadlocks when concurrent moves occur.
              id_first := LEAST(OLD.timetable_id, NEW.timetable_id);
              id_second := GREATEST(OLD.timetable_id, NEW.timetable_id);

              SELECT status INTO st_first
              FROM timetables
              WHERE id = id_first
                AND tenant_id = OLD.tenant_id
              FOR UPDATE;

              SELECT status INTO st_second
              FROM timetables
              WHERE id = id_second
                AND tenant_id = OLD.tenant_id
              FOR UPDATE;

              IF OLD.timetable_id = id_first THEN
                src_status := st_first;
                dest_status := st_second;
              ELSE
                src_status := st_second;
                dest_status := st_first;
              END IF;
            END IF;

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
          END IF;

          -- INSERT
          SELECT status INTO dest_status
          FROM timetables
          WHERE id = NEW.timetable_id
            AND tenant_id = NEW.tenant_id
          FOR UPDATE;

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
