"""Campus Facilities Management foundation: schema, room link, RLS, triggers, and RBAC.

Revision ID: 20261227_0023
Revises: 20261227_0022
Create Date: 2026-12-27 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    FACILITIES_PERMISSION_CATALOG,
    FACILITIES_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

# revision identifiers, used by Alembic.
revision: str = "20261227_0023"
down_revision: str | Sequence[str] | None = "20261227_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Seed facilities.* permissions and role assignments idempotently
    for perm in FACILITIES_PERMISSION_CATALOG:
        conn.execute(
            sa.text(
                "INSERT INTO permissions (id, code, scope_category, description) "
                "VALUES (:id, :code, :scope_category, :description) "
                "ON CONFLICT (id) DO UPDATE SET "
                "code = EXCLUDED.code, "
                "scope_category = EXCLUDED.scope_category, "
                "description = EXCLUDED.description"
            ),
            {
                "id": perm.id,
                "code": perm.code,
                "scope_category": perm.scope_category,
                "description": perm.description,
            },
        )

    insert_rp = sa.text(
        "INSERT INTO role_permissions (role_id, permission_id) "
        "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
    )
    seen_pairs: set[tuple[str, str]] = set()
    for role_key, perm_codes in FACILITIES_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            pair_key = (str(role_def.id), str(perm_def.id))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            conn.execute(insert_rp, {"role_id": role_def.id, "permission_id": perm_def.id})

    # 2. facility_counters
    op.create_table(
        "facility_counters",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("counter_type", sa.String(length=24), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("last_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_counters_tenant", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_facility_counters_tenant_type_period",
        ),
        sa.CheckConstraint("counter_type IN ('asset', 'maintenance')", name="ck_fac_counters_type"),
        sa.CheckConstraint("last_seq >= 0", name="ck_fac_counters_nonneg"),
    )

    # 3. facility_campuses
    op.create_table(
        "facility_campuses",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("state_region", sa.String(length=120), nullable=True),
        sa.Column("country_code", sa.String(length=8), nullable=True),
        sa.Column("postal_code", sa.String(length=24), nullable=True),
        sa.Column("location_description", sa.Text(), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Kolkata"),
        sa.Column(
            "operational_status",
            sa.String(length=32),
            nullable=False,
            server_default="active",
        ),
        sa.Column("contact_name", sa.String(length=160), nullable=True),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("contact_phone", sa.String(length=32), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_campuses"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_campuses_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fac_campuses_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fac_campuses_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fac_campuses_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_fac_campuses_tenant_code"),
        sa.CheckConstraint("char_length(btrim(code)) >= 1", name="ck_fac_campuses_code"),
        sa.CheckConstraint("char_length(btrim(name)) >= 2", name="ck_fac_campuses_name"),
        sa.CheckConstraint(
            "operational_status IN ('active', 'inactive', 'maintenance', 'closed')",
            name="ck_fac_campuses_status",
        ),
    )
    op.create_index(
        "ix_fac_campuses_tenant_status",
        "facility_campuses",
        ["tenant_id", "operational_status"],
    )

    # 4. facility_buildings
    op.create_table(
        "facility_buildings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("campus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("total_floors", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("building_type", sa.String(length=40), nullable=False, server_default="academic"),
        sa.Column(
            "operational_status",
            sa.String(length=32),
            nullable=False,
            server_default="active",
        ),
        sa.Column("contact_name", sa.String(length=160), nullable=True),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("contact_phone", sa.String(length=32), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_buildings"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_bldgs_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id"],
            ["facility_campuses.tenant_id", "facility_campuses.id"],
            name="fk_fac_bldgs_tenant_campus",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fac_bldgs_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fac_bldgs_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fac_bldgs_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "campus_id", "id", name="uq_fac_bldgs_tenant_campus_id"),
        sa.UniqueConstraint(
            "tenant_id", "campus_id", "code", name="uq_fac_bldgs_tenant_campus_code"
        ),
        sa.CheckConstraint("char_length(btrim(code)) >= 1", name="ck_fac_bldgs_code"),
        sa.CheckConstraint("char_length(btrim(name)) >= 2", name="ck_fac_bldgs_name"),
        sa.CheckConstraint("total_floors >= 1 AND total_floors <= 200", name="ck_fac_bldgs_floors"),
        sa.CheckConstraint(
            "building_type IN ('academic', 'administrative', 'laboratory', 'library', "
            "'auditorium_complex', 'sports_complex', 'mixed_use', 'utility', 'other')",
            name="ck_fac_bldgs_type",
        ),
        sa.CheckConstraint(
            "operational_status IN ('active', 'inactive', 'maintenance', 'closed')",
            name="ck_fac_bldgs_status",
        ),
    )
    op.create_index("ix_fac_bldgs_tenant_campus", "facility_buildings", ["tenant_id", "campus_id"])
    op.create_index(
        "ix_fac_bldgs_tenant_status", "facility_buildings", ["tenant_id", "operational_status"]
    )

    # 5. facility_floors
    op.create_table(
        "facility_floors",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("campus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("building_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("floor_code", sa.String(length=24), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "operational_status",
            sa.String(length=32),
            nullable=False,
            server_default="active",
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_floors"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_floors_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id"],
            [
                "facility_buildings.tenant_id",
                "facility_buildings.campus_id",
                "facility_buildings.id",
            ],
            name="fk_fac_floors_tenant_bldg_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fac_floors_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fac_floors_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fac_floors_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "campus_id", "building_id", "id", name="uq_fac_floors_tenant_ctx"
        ),
        sa.UniqueConstraint(
            "tenant_id", "building_id", "floor_code", name="uq_fac_floors_tenant_bldg_code"
        ),
        sa.CheckConstraint("char_length(btrim(floor_code)) >= 1", name="ck_fac_floors_code"),
        sa.CheckConstraint("char_length(btrim(display_name)) >= 1", name="ck_fac_floors_name"),
        sa.CheckConstraint("sort_order >= -50 AND sort_order <= 300", name="ck_fac_floors_sort"),
        sa.CheckConstraint(
            "operational_status IN ('active', 'inactive', 'maintenance', 'closed')",
            name="ck_fac_floors_status",
        ),
    )
    op.create_index("ix_fac_floors_tenant_bldg", "facility_floors", ["tenant_id", "building_id"])

    # 6. facility_rooms
    op.create_table(
        "facility_rooms",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("campus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("building_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("floor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("room_code", sa.String(length=32), nullable=False),
        sa.Column("room_name", sa.String(length=160), nullable=False),
        sa.Column("room_type", sa.String(length=32), nullable=False, server_default="classroom"),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column(
            "operational_status",
            sa.String(length=32),
            nullable=False,
            server_default="operational",
        ),
        sa.Column("is_accessible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("accessibility_notes", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_rooms"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_rooms_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id", "floor_id"],
            [
                "facility_floors.tenant_id",
                "facility_floors.campus_id",
                "facility_floors.building_id",
                "facility_floors.id",
            ],
            name="fk_fac_rooms_tenant_floor_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_fac_rooms_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fac_rooms_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fac_rooms_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fac_rooms_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "campus_id", "id", name="uq_fac_rooms_tenant_campus_id"),
        sa.UniqueConstraint(
            "tenant_id", "building_id", "room_code", name="uq_fac_rooms_tenant_bldg_code"
        ),
        sa.CheckConstraint("char_length(btrim(room_code)) >= 1", name="ck_fac_rooms_code"),
        sa.CheckConstraint("char_length(btrim(room_name)) >= 1", name="ck_fac_rooms_name"),
        sa.CheckConstraint("capacity > 0 AND capacity <= 10000", name="ck_fac_rooms_capacity"),
        sa.CheckConstraint(
            "room_type IN ("
            "'classroom', 'lecture_hall', 'laboratory', 'computer_lab', 'seminar_room', "
            "'auditorium', 'meeting_room', 'library_space', 'sports_facility', 'office', 'other'"
            ")",
            name="ck_fac_rooms_type",
        ),
        sa.CheckConstraint(
            "operational_status IN ('operational', 'maintenance', 'closed', 'decommissioned')",
            name="ck_fac_rooms_status",
        ),
    )
    op.create_index("ix_fac_rooms_tenant_campus", "facility_rooms", ["tenant_id", "campus_id"])
    op.create_index("ix_fac_rooms_tenant_bldg", "facility_rooms", ["tenant_id", "building_id"])
    op.create_index("ix_fac_rooms_tenant_dept", "facility_rooms", ["tenant_id", "department_id"])
    op.create_index(
        "ix_fac_rooms_tenant_status", "facility_rooms", ["tenant_id", "operational_status"]
    )

    # 7. Link academic_rooms to canonical facility_rooms (nullable, composite FK, 1:1 unique)
    op.add_column(
        "academic_rooms",
        sa.Column("facility_room_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_academic_rooms_tenant_facility_room",
        "academic_rooms",
        "facility_rooms",
        ["tenant_id", "facility_room_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_academic_rooms_tenant_facility_room",
        "academic_rooms",
        ["tenant_id", "facility_room_id"],
        unique=True,
        postgresql_where=sa.text("facility_room_id IS NOT NULL"),
    )

    # 8. facility_assets
    op.create_table(
        "facility_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("campus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("building_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("asset_code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("model_number", sa.String(length=120), nullable=True),
        sa.Column("serial_number", sa.String(length=120), nullable=True),
        sa.Column("installation_date", sa.Date(), nullable=True),
        sa.Column(
            "operational_status",
            sa.String(length=32),
            nullable=False,
            server_default="operational",
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_assets"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_assets_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id"],
            ["facility_campuses.tenant_id", "facility_campuses.id"],
            name="fk_fac_assets_tenant_campus",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id"],
            [
                "facility_buildings.tenant_id",
                "facility_buildings.campus_id",
                "facility_buildings.id",
            ],
            name="fk_fac_assets_tenant_bldg_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "room_id"],
            ["facility_rooms.tenant_id", "facility_rooms.campus_id", "facility_rooms.id"],
            name="fk_fac_assets_tenant_room_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fac_assets_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fac_assets_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fac_assets_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "campus_id", "id", name="uq_fac_assets_tenant_campus_id"),
        sa.UniqueConstraint("tenant_id", "asset_code", name="uq_fac_assets_tenant_code"),
        sa.CheckConstraint("char_length(btrim(asset_code)) >= 1", name="ck_fac_assets_code"),
        sa.CheckConstraint("char_length(btrim(name)) >= 2", name="ck_fac_assets_name"),
        sa.CheckConstraint(
            "room_id IS NULL OR building_id IS NOT NULL", name="ck_fac_assets_room_bldg"
        ),
        sa.CheckConstraint(
            "category IN ("
            "'av_equipment', 'it_hardware', 'lab_instrument', 'hvac', "
            "'electrical', 'furniture', 'safety_equipment', 'sports_gear', 'other'"
            ")",
            name="ck_fac_assets_category",
        ),
        sa.CheckConstraint(
            "operational_status IN ('operational', 'maintenance', 'out_of_service', 'retired')",
            name="ck_fac_assets_status",
        ),
    )
    op.create_index("ix_fac_assets_tenant_room", "facility_assets", ["tenant_id", "room_id"])
    op.create_index(
        "ix_fac_assets_tenant_status", "facility_assets", ["tenant_id", "operational_status"]
    )

    # 9. facility_maintenance_requests
    op.create_table(
        "facility_maintenance_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_number", sa.String(length=40), nullable=False),
        sa.Column("campus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("building_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("priority", sa.String(length=24), nullable=False, server_default="medium"),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("blocks_scheduling", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("maintenance_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("maintenance_end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="submitted"),
        sa.Column("reported_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assigned_to_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_maintenance_requests"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_mnt_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id"],
            ["facility_campuses.tenant_id", "facility_campuses.id"],
            name="fk_fac_mnt_tenant_campus",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id"],
            [
                "facility_buildings.tenant_id",
                "facility_buildings.campus_id",
                "facility_buildings.id",
            ],
            name="fk_fac_mnt_tenant_bldg_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "room_id"],
            ["facility_rooms.tenant_id", "facility_rooms.campus_id", "facility_rooms.id"],
            name="fk_fac_mnt_tenant_room_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "campus_id", "asset_id"],
            ["facility_assets.tenant_id", "facility_assets.campus_id", "facility_assets.id"],
            name="fk_fac_mnt_tenant_asset_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reported_by_user_id"],
            ["users.id"],
            name="fk_fac_mnt_reporter",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to_user_id"],
            ["users.id"],
            name="fk_fac_mnt_assignee",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fac_mnt_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "request_number", name="uq_fac_mnt_tenant_req_number"),
        sa.CheckConstraint("char_length(btrim(request_number)) >= 1", name="ck_fac_mnt_req_no"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_fac_mnt_title"),
        sa.CheckConstraint(
            "room_id IS NULL OR building_id IS NOT NULL", name="ck_fac_mnt_room_bldg"
        ),
        sa.CheckConstraint(
            "category IN ("
            "'electrical', 'plumbing', 'hvac', 'civil_structural', 'it_av', "
            "'lab_equipment', 'cleaning_sanitation', 'safety_security', 'furniture', 'other'"
            ")",
            name="ck_fac_mnt_category",
        ),
        sa.CheckConstraint(
            "priority IN ('low', 'medium', 'high', 'critical')",
            name="ck_fac_mnt_priority",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'submitted', 'acknowledged', 'assigned', 'in_progress', "
            "'resolved', 'closed', 'cancelled'"
            ")",
            name="ck_fac_mnt_status",
        ),
        sa.CheckConstraint(
            "maintenance_end_at IS NULL OR maintenance_start_at IS NULL "
            "OR maintenance_end_at > maintenance_start_at",
            name="ck_fac_mnt_window",
        ),
    )
    op.create_index(
        "ix_fac_mnt_tenant_status", "facility_maintenance_requests", ["tenant_id", "status"]
    )
    op.create_index(
        "ix_fac_mnt_tenant_room", "facility_maintenance_requests", ["tenant_id", "room_id"]
    )
    op.create_index(
        "ix_fac_mnt_tenant_assigned",
        "facility_maintenance_requests",
        ["tenant_id", "assigned_to_user_id"],
    )

    # 10. facility_maintenance_history (append-only + xid8)
    op.create_table(
        "facility_maintenance_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("maintenance_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=True),
        sa.Column("assigned_to_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_txid", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_maintenance_history"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_mnt_hist_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "maintenance_request_id"],
            ["facility_maintenance_requests.tenant_id", "facility_maintenance_requests.id"],
            name="fk_fac_mnt_hist_tenant_req",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to_user_id"],
            ["users.id"],
            name="fk_fac_mnt_hist_assignee",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_fac_mnt_hist_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "event_type IN ("
            "'created', 'acknowledged', 'assigned', 'started', "
            "'resolved', 'reopened', 'closed', 'cancelled', 'note_added'"
            ")",
            name="ck_fac_mnt_hist_event_type",
        ),
    )
    op.execute(
        "ALTER TABLE facility_maintenance_history "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_fac_mnt_hist_tenant_req_created",
        "facility_maintenance_history",
        ["tenant_id", "maintenance_request_id", "created_at"],
    )
    op.create_index(
        "ix_fac_mnt_hist_tenant_req_txid",
        "facility_maintenance_history",
        ["tenant_id", "maintenance_request_id", "created_txid"],
    )

    # 11. facility_audit_events (append-only + xid8)
    op.create_table(
        "facility_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("previous_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("created_txid", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_audit_events"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_audit_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_fac_audit_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "entity_type IN ("
            "'campus', 'building', 'floor', 'room', 'asset', "
            "'maintenance_request', 'academic_room_link'"
            ")",
            name="ck_fac_audit_entity_type",
        ),
    )
    op.execute(
        "ALTER TABLE facility_audit_events "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_fac_audit_tenant_entity",
        "facility_audit_events",
        ["tenant_id", "entity_type", "entity_id", "created_at"],
    )

    # 12. Database integrity, sync, and append-only triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_facility_campus_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FACILITIES_CAMPUS_DELETE_FORBIDDEN: campus records cannot be deleted';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.code IS DISTINCT FROM NEW.code THEN
              RAISE EXCEPTION
                'FACILITIES_KEY_IMMUTABLE: campus tenant_id and code cannot be changed';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_facility_campus_rules
          BEFORE UPDATE OR DELETE ON facility_campuses
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_facility_campus_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_facility_building_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FACILITIES_BUILDING_DELETE_FORBIDDEN: building records cannot be deleted';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.campus_id IS DISTINCT FROM NEW.campus_id
               OR OLD.code IS DISTINCT FROM NEW.code THEN
              RAISE EXCEPTION
                'FACILITIES_KEY_IMMUTABLE: building tenant, campus, and code cannot be changed';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_facility_building_rules
          BEFORE UPDATE OR DELETE ON facility_buildings
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_facility_building_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_facility_floor_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FACILITIES_FLOOR_DELETE_FORBIDDEN: floor records cannot be deleted';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.campus_id IS DISTINCT FROM NEW.campus_id
               OR OLD.building_id IS DISTINCT FROM NEW.building_id
               OR OLD.floor_code IS DISTINCT FROM NEW.floor_code THEN
              RAISE EXCEPTION
                'FACILITIES_KEY_IMMUTABLE: floor identity keys cannot be changed';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_facility_floor_rules
          BEFORE UPDATE OR DELETE ON facility_floors
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_facility_floor_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_facility_room_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          has_acad_link BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FACILITIES_ROOM_DELETE_FORBIDDEN: facility room records cannot be deleted';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.campus_id IS DISTINCT FROM NEW.campus_id
               OR OLD.building_id IS DISTINCT FROM NEW.building_id
               OR OLD.floor_id IS DISTINCT FROM NEW.floor_id
               OR OLD.room_code IS DISTINCT FROM NEW.room_code THEN
              RAISE EXCEPTION
                'FACILITIES_KEY_IMMUTABLE: room hierarchy and room_code cannot be changed';
            END IF;
            IF NEW.capacity > 5000 THEN
              SELECT EXISTS (
                SELECT 1 FROM academic_rooms ar
                WHERE ar.tenant_id = NEW.tenant_id AND ar.facility_room_id = NEW.id
              ) INTO has_acad_link;
              IF COALESCE(has_acad_link, FALSE) THEN
                RAISE EXCEPTION
                  'FACILITIES_ACADEMIC_CAPACITY_EXCEEDED: linked academic room capacity max 5000';
              END IF;
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_facility_room_rules
          BEFORE UPDATE OR DELETE ON facility_rooms
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_facility_room_rules();
        """
    )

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

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_facility_asset_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          rm_bldg_id UUID;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FACILITIES_ASSET_DELETE_FORBIDDEN: facility asset records cannot be deleted';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.asset_code IS DISTINCT FROM NEW.asset_code THEN
              RAISE EXCEPTION
                'FACILITIES_KEY_IMMUTABLE: asset tenant_id and asset_code cannot be changed';
            END IF;
          END IF;
          IF NEW.room_id IS NOT NULL THEN
            SELECT fr.building_id INTO rm_bldg_id
            FROM facility_rooms fr
            WHERE fr.tenant_id = NEW.tenant_id
              AND fr.campus_id = NEW.campus_id
              AND fr.id = NEW.room_id;
            IF rm_bldg_id IS NULL OR rm_bldg_id IS DISTINCT FROM NEW.building_id THEN
              RAISE EXCEPTION
                'FACILITIES_HIERARCHY_MISMATCH: asset room_id must belong to matching building_id';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_facility_asset_rules
          BEFORE INSERT OR UPDATE OR DELETE ON facility_assets
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_facility_asset_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_maintenance_request_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          rm_bldg_id UUID;
          asset_bldg_id UUID;
          asset_room_id UUID;
          transition_allowed BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FACILITIES_MAINTENANCE_DELETE_FORBIDDEN: maintenance requests cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.request_number IS DISTINCT FROM NEW.request_number THEN
              RAISE EXCEPTION
                'FACILITIES_MAINTENANCE_KEY_IMMUTABLE: request tenant and number cannot change';
            END IF;
            IF OLD.status IS DISTINCT FROM NEW.status THEN
              transition_allowed := CASE OLD.status
                WHEN 'submitted' THEN NEW.status IN ('acknowledged', 'assigned', 'cancelled')
                WHEN 'acknowledged' THEN NEW.status IN ('assigned', 'in_progress', 'cancelled')
                WHEN 'assigned' THEN NEW.status IN ('in_progress', 'cancelled')
                WHEN 'in_progress' THEN NEW.status IN ('resolved', 'cancelled')
                WHEN 'resolved' THEN NEW.status IN ('closed', 'in_progress')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_allowed, FALSE) THEN
                RAISE EXCEPTION
                  'FACILITIES_INVALID_MAINTENANCE_TRANSITION: cannot transition status from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;
          END IF;

          IF NEW.room_id IS NOT NULL THEN
            SELECT fr.building_id INTO rm_bldg_id
            FROM facility_rooms fr
            WHERE fr.tenant_id = NEW.tenant_id
              AND fr.campus_id = NEW.campus_id
              AND fr.id = NEW.room_id;
            IF rm_bldg_id IS NULL OR rm_bldg_id IS DISTINCT FROM NEW.building_id THEN
              RAISE EXCEPTION
                'FACILITIES_HIERARCHY_MISMATCH: request room_id must match building_id';
            END IF;
          END IF;

          IF NEW.asset_id IS NOT NULL THEN
            SELECT fa.building_id, fa.room_id INTO asset_bldg_id, asset_room_id
            FROM facility_assets fa
            WHERE fa.tenant_id = NEW.tenant_id
              AND fa.campus_id = NEW.campus_id
              AND fa.id = NEW.asset_id;
            IF NOT FOUND THEN
              RAISE EXCEPTION
                'FACILITIES_HIERARCHY_MISMATCH: referenced asset does not match campus';
            END IF;
            IF NEW.building_id IS NOT NULL AND asset_bldg_id IS NOT NULL
               AND asset_bldg_id IS DISTINCT FROM NEW.building_id THEN
              RAISE EXCEPTION
                'FACILITIES_HIERARCHY_MISMATCH: asset does not belong to specified building';
            END IF;
            IF NEW.room_id IS NOT NULL AND asset_room_id IS NOT NULL
               AND asset_room_id IS DISTINCT FROM NEW.room_id THEN
              RAISE EXCEPTION
                'FACILITIES_HIERARCHY_MISMATCH: asset is assigned to a different room';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_maintenance_request_rules
          BEFORE INSERT OR UPDATE OR DELETE ON facility_maintenance_requests
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_maintenance_request_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_facility_mnt_history_created_txid()
        RETURNS TRIGGER AS $$
        BEGIN
          NEW.created_txid := pg_current_xact_id();
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_set_facility_mnt_history_created_txid
          BEFORE INSERT ON facility_maintenance_history
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_facility_mnt_history_created_txid();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_facility_mnt_history_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'FACILITIES_HISTORY_APPEND_ONLY: maintenance history cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_facility_mnt_history_mutation
          BEFORE UPDATE OR DELETE ON facility_maintenance_history
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_facility_mnt_history_mutation();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_maintenance_transition_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_hist BOOLEAN;
        BEGIN
          IF OLD.status IS NOT DISTINCT FROM NEW.status THEN
            RETURN NEW;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM facility_maintenance_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.maintenance_request_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_current_xact_id()
              AND h.from_status = OLD.status
              AND h.to_status = NEW.status
          ) INTO has_hist;

          IF NOT COALESCE(has_hist, FALSE) THEN
            RAISE EXCEPTION
              'FACILITIES_HISTORY_REQUIRED: transition requires same-tx history entry';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_maintenance_transition_history
          AFTER UPDATE OF status ON facility_maintenance_requests
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          WHEN (OLD.status IS DISTINCT FROM NEW.status)
          EXECUTE FUNCTION campusos_verify_maintenance_transition_history();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_facility_audit_created_txid()
        RETURNS TRIGGER AS $$
        BEGIN
          NEW.created_txid := pg_current_xact_id();
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_set_facility_audit_created_txid
          BEFORE INSERT ON facility_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_facility_audit_created_txid();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_facility_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'FACILITIES_AUDIT_APPEND_ONLY: facility audit events cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_facility_audit_mutation
          BEFORE UPDATE OR DELETE ON facility_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_facility_audit_mutation();
        """
    )

    # 13. ENABLE + FORCE ROW LEVEL SECURITY across all 9 facility tables
    fac_tables = (
        "facility_counters",
        "facility_campuses",
        "facility_buildings",
        "facility_floors",
        "facility_rooms",
        "facility_assets",
        "facility_maintenance_requests",
        "facility_maintenance_history",
        "facility_audit_events",
    )
    for tbl in fac_tables:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_allow_app_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO PUBLIC
              USING (true)
              WITH CHECK (true);
            """
        )
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{tbl} ON {tbl}
              AS RESTRICTIVE
              FOR ALL
              TO PUBLIC
              USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              )
              WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              );
            """
        )

    # 14. Least-privilege grants for campusos_app (no DELETE; append-only history & audit)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              facility_counters,
              facility_campuses,
              facility_buildings,
              facility_floors,
              facility_rooms,
              facility_assets,
              facility_maintenance_requests,
              facility_maintenance_history,
              facility_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              facility_counters,
              facility_campuses,
              facility_buildings,
              facility_floors,
              facility_rooms,
              facility_assets,
              facility_maintenance_requests
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              facility_maintenance_history,
              facility_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_facility_audit_mutation ON facility_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_facility_audit_mutation();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_set_facility_audit_created_txid ON facility_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_set_facility_audit_created_txid();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_maintenance_transition_history "
        "ON facility_maintenance_requests;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_maintenance_transition_history();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_facility_mnt_history_mutation "
        "ON facility_maintenance_history;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_facility_mnt_history_mutation();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_set_facility_mnt_history_created_txid "
        "ON facility_maintenance_history;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_set_facility_mnt_history_created_txid();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_maintenance_request_rules "
        "ON facility_maintenance_requests;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_maintenance_request_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_facility_asset_rules ON facility_assets;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_facility_asset_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_sync_facility_room_to_academic_room ON facility_rooms;")
    op.execute("DROP FUNCTION IF EXISTS campusos_sync_facility_room_to_academic_room();")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_facility_room_rules ON facility_rooms;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_facility_room_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_facility_floor_rules ON facility_floors;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_facility_floor_rules();")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_facility_building_rules ON facility_buildings;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_facility_building_rules();")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_facility_campus_rules ON facility_campuses;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_facility_campus_rules();")

    op.drop_index("uq_academic_rooms_tenant_facility_room", table_name="academic_rooms")
    op.drop_constraint(
        "fk_academic_rooms_tenant_facility_room", "academic_rooms", type_="foreignkey"
    )
    op.drop_column("academic_rooms", "facility_room_id")

    fac_tables_rev = (
        "facility_audit_events",
        "facility_maintenance_history",
        "facility_maintenance_requests",
        "facility_assets",
        "facility_rooms",
        "facility_floors",
        "facility_buildings",
        "facility_campuses",
        "facility_counters",
    )
    for tbl in fac_tables_rev:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.drop_table(tbl)

    conn = op.get_bind()
    fac_perm_ids = [p.id for p in FACILITIES_PERMISSION_CATALOG]
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": fac_perm_ids},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)"),
        {"ids": fac_perm_ids},
    )
