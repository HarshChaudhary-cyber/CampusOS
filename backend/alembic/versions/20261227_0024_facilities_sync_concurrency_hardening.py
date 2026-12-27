"""Harden canonical facility room synchronization and building rename propagation.

Revision ID: 20261227_0024
Revises: 20261227_0023
Create Date: 2026-12-27 17:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261227_0024"
down_revision: str | None = "20261227_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Replace facility_rooms -> academic_rooms sync function & trigger to synchronize
    #    all canonical fields: room_name, building, capacity, room_type, department_id, status.
    op.execute("DROP TRIGGER IF EXISTS trg_sync_facility_room_to_academic_room ON facility_rooms;")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_sync_facility_room_to_academic_room()
        RETURNS TRIGGER AS $$
        DECLARE
          mapped_status TEXT;
          mapped_type TEXT;
          bldg_name TEXT;
        BEGIN
          IF pg_trigger_depth() > 4 THEN
            RETURN NEW;
          END IF;

          IF OLD.room_name IS NOT DISTINCT FROM NEW.room_name
             AND OLD.capacity IS NOT DISTINCT FROM NEW.capacity
             AND OLD.room_type IS NOT DISTINCT FROM NEW.room_type
             AND OLD.department_id IS NOT DISTINCT FROM NEW.department_id
             AND OLD.operational_status IS NOT DISTINCT FROM NEW.operational_status THEN
            RETURN NEW;
          END IF;

          mapped_status := CASE NEW.operational_status
            WHEN 'operational' THEN 'active'
            WHEN 'maintenance' THEN 'maintenance'
            WHEN 'closed' THEN 'inactive'
            ELSE 'archived'
          END;

          mapped_type := CASE NEW.room_type
            WHEN 'classroom' THEN 'classroom'
            WHEN 'lecture_hall' THEN 'lecture_hall'
            WHEN 'laboratory' THEN 'laboratory'
            WHEN 'computer_lab' THEN 'laboratory'
            WHEN 'seminar_room' THEN 'seminar_room'
            WHEN 'auditorium' THEN 'auditorium'
            WHEN 'meeting_room' THEN 'seminar_room'
            WHEN 'library_space' THEN 'seminar_room'
            WHEN 'sports_facility' THEN 'auditorium'
            WHEN 'office' THEN 'seminar_room'
            ELSE 'classroom'
          END;

          SELECT b.name INTO bldg_name
          FROM facility_buildings b
          WHERE b.tenant_id = NEW.tenant_id AND b.id = NEW.building_id;

          UPDATE academic_rooms
             SET status = mapped_status,
                 capacity = NEW.capacity,
                 room_name = NEW.room_name,
                 room_type = mapped_type,
                 department_id = NEW.department_id,
                 building = COALESCE(left(bldg_name, 120), building),
                 updated_at = now()
           WHERE tenant_id = NEW.tenant_id
             AND facility_room_id = NEW.id
             AND (
               status IS DISTINCT FROM mapped_status
               OR capacity IS DISTINCT FROM NEW.capacity
               OR room_name IS DISTINCT FROM NEW.room_name
               OR room_type IS DISTINCT FROM mapped_type
               OR department_id IS DISTINCT FROM NEW.department_id
               OR building IS DISTINCT FROM COALESCE(left(bldg_name, 120), building)
             );

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_sync_facility_room_to_academic_room
          AFTER UPDATE OF operational_status, capacity, room_name, room_type, department_id
          ON facility_rooms
          FOR EACH ROW
          EXECUTE FUNCTION campusos_sync_facility_room_to_academic_room();
        """
    )

    # 2. Propagate building rename to all linked academic_rooms cleanly in canonical lock order
    #    (facility_buildings -> facility_rooms FOR UPDATE -> academic_rooms).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_sync_facility_building_to_academic_room()
        RETURNS TRIGGER AS $$
        BEGIN
          IF pg_trigger_depth() > 4 THEN
            RETURN NEW;
          END IF;

          IF OLD.name IS NOT DISTINCT FROM NEW.name THEN
            RETURN NEW;
          END IF;

          -- Lock child facility_rooms in deterministic ascending ID order so concurrent room edits
          -- serialize safely without deadlocks or stale building-name overwrites.
          PERFORM fr.id
          FROM facility_rooms fr
          WHERE fr.tenant_id = NEW.tenant_id
            AND fr.building_id = NEW.id
          ORDER BY fr.id
          FOR UPDATE;

          UPDATE academic_rooms ar
             SET building = left(NEW.name, 120),
                 updated_at = now()
            FROM facility_rooms fr
           WHERE ar.tenant_id = NEW.tenant_id
             AND fr.tenant_id = NEW.tenant_id
             AND fr.building_id = NEW.id
             AND ar.facility_room_id = fr.id
             AND ar.building IS DISTINCT FROM left(NEW.name, 120);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_sync_facility_building_to_academic_room
          AFTER UPDATE OF name ON facility_buildings
          FOR EACH ROW
          WHEN (OLD.name IS DISTINCT FROM NEW.name)
          EXECUTE FUNCTION campusos_sync_facility_building_to_academic_room();
        """
    )

    # 3. Synchronize all canonical attributes immediately whenever an academic_room is linked
    #    to a facility_room via API or direct SQL.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_sync_academic_room_on_facility_link()
        RETURNS TRIGGER AS $$
        DECLARE
          fac_row RECORD;
          mapped_status TEXT;
          mapped_type TEXT;
        BEGIN
          IF NEW.facility_room_id IS NULL THEN
            RETURN NEW;
          END IF;

          IF pg_trigger_depth() > 4 THEN
            RETURN NEW;
          END IF;

          IF TG_OP = 'UPDATE'
             AND OLD.facility_room_id IS NOT DISTINCT FROM NEW.facility_room_id THEN
            RETURN NEW;
          END IF;

          SELECT
            fr.room_name,
            fr.capacity,
            fr.room_type,
            fr.department_id,
            fr.operational_status,
            b.name AS building_name
          INTO fac_row
          FROM facility_rooms fr
          JOIN facility_buildings b
            ON b.tenant_id = fr.tenant_id
           AND b.id = fr.building_id
          WHERE fr.tenant_id = NEW.tenant_id
            AND fr.id = NEW.facility_room_id;

          IF NOT FOUND THEN
            RAISE EXCEPTION
              'FACILITIES_HIERARCHY_MISMATCH: referenced facility_room_id not found in tenant';
          END IF;

          IF fac_row.capacity > 5000 THEN
            RAISE EXCEPTION
              'FACILITIES_ACADEMIC_CAPACITY_EXCEEDED: linked academic room capacity max 5000';
          END IF;

          mapped_status := CASE fac_row.operational_status
            WHEN 'operational' THEN 'active'
            WHEN 'maintenance' THEN 'maintenance'
            WHEN 'closed' THEN 'inactive'
            ELSE 'archived'
          END;

          mapped_type := CASE fac_row.room_type
            WHEN 'classroom' THEN 'classroom'
            WHEN 'lecture_hall' THEN 'lecture_hall'
            WHEN 'laboratory' THEN 'laboratory'
            WHEN 'computer_lab' THEN 'laboratory'
            WHEN 'seminar_room' THEN 'seminar_room'
            WHEN 'auditorium' THEN 'auditorium'
            WHEN 'meeting_room' THEN 'seminar_room'
            WHEN 'library_space' THEN 'seminar_room'
            WHEN 'sports_facility' THEN 'auditorium'
            WHEN 'office' THEN 'seminar_room'
            ELSE 'classroom'
          END;

          NEW.room_name := fac_row.room_name;
          NEW.building := left(fac_row.building_name, 120);
          NEW.capacity := fac_row.capacity;
          NEW.room_type := mapped_type;
          NEW.department_id := fac_row.department_id;
          NEW.status := mapped_status;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_sync_academic_room_on_facility_link
          BEFORE INSERT OR UPDATE OF facility_room_id ON academic_rooms
          FOR EACH ROW
          WHEN (NEW.facility_room_id IS NOT NULL)
          EXECUTE FUNCTION campusos_sync_academic_room_on_facility_link();
        """
    )

    # 4. Idempotently align any already-linked academic_rooms on upgrade without touching history.
    op.execute(
        """
        UPDATE academic_rooms ar
           SET room_name = fr.room_name,
               building = left(b.name, 120),
               capacity = fr.capacity,
               department_id = fr.department_id,
               room_type = CASE fr.room_type
                 WHEN 'classroom' THEN 'classroom'
                 WHEN 'lecture_hall' THEN 'lecture_hall'
                 WHEN 'laboratory' THEN 'laboratory'
                 WHEN 'computer_lab' THEN 'laboratory'
                 WHEN 'seminar_room' THEN 'seminar_room'
                 WHEN 'auditorium' THEN 'auditorium'
                 WHEN 'meeting_room' THEN 'seminar_room'
                 WHEN 'library_space' THEN 'seminar_room'
                 WHEN 'sports_facility' THEN 'auditorium'
                 WHEN 'office' THEN 'seminar_room'
                 ELSE 'classroom'
               END,
               status = CASE fr.operational_status
                 WHEN 'operational' THEN 'active'
                 WHEN 'maintenance' THEN 'maintenance'
                 WHEN 'closed' THEN 'inactive'
                 ELSE 'archived'
               END,
               updated_at = now()
          FROM facility_rooms fr
          JOIN facility_buildings b
            ON b.tenant_id = fr.tenant_id
           AND b.id = fr.building_id
         WHERE ar.tenant_id = fr.tenant_id
           AND ar.facility_room_id = fr.id
           AND (
             ar.room_name IS DISTINCT FROM fr.room_name
             OR ar.building IS DISTINCT FROM left(b.name, 120)
             OR ar.capacity IS DISTINCT FROM fr.capacity
             OR ar.department_id IS DISTINCT FROM fr.department_id
             OR ar.room_type IS DISTINCT FROM (
               CASE fr.room_type
                 WHEN 'classroom' THEN 'classroom'
                 WHEN 'lecture_hall' THEN 'lecture_hall'
                 WHEN 'laboratory' THEN 'laboratory'
                 WHEN 'computer_lab' THEN 'laboratory'
                 WHEN 'seminar_room' THEN 'seminar_room'
                 WHEN 'auditorium' THEN 'auditorium'
                 WHEN 'meeting_room' THEN 'seminar_room'
                 WHEN 'library_space' THEN 'seminar_room'
                 WHEN 'sports_facility' THEN 'auditorium'
                 WHEN 'office' THEN 'seminar_room'
                 ELSE 'classroom'
               END
             )
             OR ar.status IS DISTINCT FROM (
               CASE fr.operational_status
                 WHEN 'operational' THEN 'active'
                 WHEN 'maintenance' THEN 'maintenance'
                 WHEN 'closed' THEN 'inactive'
                 ELSE 'archived'
               END
             )
           );
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_sync_academic_room_on_facility_link ON academic_rooms;")
    op.execute("DROP FUNCTION IF EXISTS campusos_sync_academic_room_on_facility_link();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_sync_facility_building_to_academic_room ON facility_buildings;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_sync_facility_building_to_academic_room();")

    op.execute("DROP TRIGGER IF EXISTS trg_sync_facility_room_to_academic_room ON facility_rooms;")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_sync_facility_room_to_academic_room()
        RETURNS TRIGGER AS $$
        DECLARE
          mapped_status TEXT;
          bldg_name TEXT;
        BEGIN
          mapped_status := CASE NEW.operational_status
            WHEN 'operational' THEN 'active'
            WHEN 'maintenance' THEN 'maintenance'
            WHEN 'closed' THEN 'inactive'
            ELSE 'archived'
          END;

          SELECT b.name INTO bldg_name
          FROM facility_buildings b
          WHERE b.tenant_id = NEW.tenant_id AND b.id = NEW.building_id;

          UPDATE academic_rooms
             SET status = mapped_status,
                 capacity = NEW.capacity,
                 room_name = NEW.room_name,
                 building = COALESCE(bldg_name, building),
                 updated_at = now()
           WHERE tenant_id = NEW.tenant_id
             AND facility_room_id = NEW.id;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_sync_facility_room_to_academic_room
          AFTER UPDATE OF operational_status, capacity, room_name ON facility_rooms
          FOR EACH ROW
          EXECUTE FUNCTION campusos_sync_facility_room_to_academic_room();
        """
    )
