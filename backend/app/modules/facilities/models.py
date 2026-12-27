import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.database.base import Base, TimestampMixin


class _PgXid8(UserDefinedType):
    """PostgreSQL 64-bit transaction ID type (`xid8`) for facilities provenance."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


class FacilityCounter(Base, TimestampMixin):
    """Per-tenant, per-year sequence allocator for `AST-YYYY-NNNNNN` and `MNT-YYYY-NNNNNN`."""

    __tablename__ = "facility_counters"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_facility_counters_tenant_type_period",
        ),
        CheckConstraint("counter_type IN ('asset', 'maintenance')", name="ck_fac_counters_type"),
        CheckConstraint("last_seq >= 0", name="ck_fac_counters_nonneg"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    counter_type: Mapped[str] = mapped_column(String(24), nullable=False)
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class FacilityCampus(Base, TimestampMixin):
    """University campus or physical site (`facility_campuses` table)."""

    __tablename__ = "facility_campuses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fac_campuses_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_fac_campuses_tenant_code"),
        CheckConstraint("char_length(btrim(code)) >= 1", name="ck_fac_campuses_code"),
        CheckConstraint("char_length(btrim(name)) >= 2", name="ck_fac_campuses_name"),
        CheckConstraint(
            "operational_status IN ('active', 'inactive', 'maintenance', 'closed')",
            name="ck_fac_campuses_status",
        ),
        Index("ix_fac_campuses_tenant_status", "tenant_id", "operational_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    state_region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    location_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    operational_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    contact_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FacilityBuilding(Base, TimestampMixin):
    """Building anchored to a campus (`facility_buildings` table)."""

    __tablename__ = "facility_buildings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fac_bldgs_tenant_id_id"),
        UniqueConstraint("tenant_id", "campus_id", "id", name="uq_fac_bldgs_tenant_campus_id"),
        UniqueConstraint("tenant_id", "campus_id", "code", name="uq_fac_bldgs_tenant_campus_code"),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id"],
            ["facility_campuses.tenant_id", "facility_campuses.id"],
            name="fk_fac_bldgs_tenant_campus",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(code)) >= 1", name="ck_fac_bldgs_code"),
        CheckConstraint("char_length(btrim(name)) >= 2", name="ck_fac_bldgs_name"),
        CheckConstraint("total_floors >= 1 AND total_floors <= 200", name="ck_fac_bldgs_floors"),
        CheckConstraint(
            "building_type IN ('academic', 'administrative', 'laboratory', 'library', "
            "'auditorium_complex', 'sports_complex', 'mixed_use', 'utility', 'other')",
            name="ck_fac_bldgs_type",
        ),
        CheckConstraint(
            "operational_status IN ('active', 'inactive', 'maintenance', 'closed')",
            name="ck_fac_bldgs_status",
        ),
        Index("ix_fac_bldgs_tenant_campus", "tenant_id", "campus_id"),
        Index("ix_fac_bldgs_tenant_status", "tenant_id", "operational_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    campus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_floors: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    building_type: Mapped[str] = mapped_column(String(40), nullable=False, default="academic")
    operational_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    contact_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FacilityFloor(Base, TimestampMixin):
    """Floor within a building supporting basement/ground/mezzanine labels (`facility_floors`)."""

    __tablename__ = "facility_floors"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fac_floors_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "campus_id", "building_id", "id", name="uq_fac_floors_tenant_ctx"
        ),
        UniqueConstraint(
            "tenant_id", "building_id", "floor_code", name="uq_fac_floors_tenant_bldg_code"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id"],
            [
                "facility_buildings.tenant_id",
                "facility_buildings.campus_id",
                "facility_buildings.id",
            ],
            name="fk_fac_floors_tenant_bldg_ctx",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(floor_code)) >= 1", name="ck_fac_floors_code"),
        CheckConstraint("char_length(btrim(display_name)) >= 1", name="ck_fac_floors_name"),
        CheckConstraint("sort_order >= -50 AND sort_order <= 300", name="ck_fac_floors_sort"),
        CheckConstraint(
            "operational_status IN ('active', 'inactive', 'maintenance', 'closed')",
            name="ck_fac_floors_status",
        ),
        Index("ix_fac_floors_tenant_bldg", "tenant_id", "building_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    campus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    building_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    floor_code: Mapped[str] = mapped_column(String(24), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    operational_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FacilityRoom(Base, TimestampMixin):
    """Canonical physical facility room (`facility_rooms` table)."""

    __tablename__ = "facility_rooms"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fac_rooms_tenant_id_id"),
        UniqueConstraint("tenant_id", "campus_id", "id", name="uq_fac_rooms_tenant_campus_id"),
        UniqueConstraint(
            "tenant_id", "building_id", "room_code", name="uq_fac_rooms_tenant_bldg_code"
        ),
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_fac_rooms_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(room_code)) >= 1", name="ck_fac_rooms_code"),
        CheckConstraint("char_length(btrim(room_name)) >= 1", name="ck_fac_rooms_name"),
        CheckConstraint("capacity > 0 AND capacity <= 10000", name="ck_fac_rooms_capacity"),
        CheckConstraint(
            "room_type IN ("
            "'classroom', 'lecture_hall', 'laboratory', 'computer_lab', 'seminar_room', "
            "'auditorium', 'meeting_room', 'library_space', 'sports_facility', 'office', 'other'"
            ")",
            name="ck_fac_rooms_type",
        ),
        CheckConstraint(
            "operational_status IN ('operational', 'maintenance', 'closed', 'decommissioned')",
            name="ck_fac_rooms_status",
        ),
        Index("ix_fac_rooms_tenant_campus", "tenant_id", "campus_id"),
        Index("ix_fac_rooms_tenant_bldg", "tenant_id", "building_id"),
        Index("ix_fac_rooms_tenant_dept", "tenant_id", "department_id"),
        Index("ix_fac_rooms_tenant_status", "tenant_id", "operational_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    campus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    building_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    floor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    room_code: Mapped[str] = mapped_column(String(32), nullable=False)
    room_name: Mapped[str] = mapped_column(String(160), nullable=False)
    room_type: Mapped[str] = mapped_column(String(32), nullable=False, default="classroom")
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    operational_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="operational"
    )
    is_accessible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    accessibility_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FacilityAsset(Base, TimestampMixin):
    """Physical equipment or facility asset anchored to campus/building/room (`facility_assets`)."""

    __tablename__ = "facility_assets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fac_assets_tenant_id_id"),
        UniqueConstraint("tenant_id", "campus_id", "id", name="uq_fac_assets_tenant_campus_id"),
        UniqueConstraint("tenant_id", "asset_code", name="uq_fac_assets_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id"],
            ["facility_campuses.tenant_id", "facility_campuses.id"],
            name="fk_fac_assets_tenant_campus",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id"],
            [
                "facility_buildings.tenant_id",
                "facility_buildings.campus_id",
                "facility_buildings.id",
            ],
            name="fk_fac_assets_tenant_bldg_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id", "room_id"],
            ["facility_rooms.tenant_id", "facility_rooms.campus_id", "facility_rooms.id"],
            name="fk_fac_assets_tenant_room_ctx",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(asset_code)) >= 1", name="ck_fac_assets_code"),
        CheckConstraint("char_length(btrim(name)) >= 2", name="ck_fac_assets_name"),
        CheckConstraint(
            "room_id IS NULL OR building_id IS NOT NULL", name="ck_fac_assets_room_bldg"
        ),
        CheckConstraint(
            "category IN ("
            "'av_equipment', 'it_hardware', 'lab_instrument', 'hvac', "
            "'electrical', 'furniture', 'safety_equipment', 'sports_gear', 'other'"
            ")",
            name="ck_fac_assets_category",
        ),
        CheckConstraint(
            "operational_status IN ('operational', 'maintenance', 'out_of_service', 'retired')",
            name="ck_fac_assets_status",
        ),
        Index("ix_fac_assets_tenant_room", "tenant_id", "room_id"),
        Index("ix_fac_assets_tenant_status", "tenant_id", "operational_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    campus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    building_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    room_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    asset_code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    installation_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    operational_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="operational"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FacilityMaintenanceRequest(Base, TimestampMixin):
    """Maintenance request and work order (`facility_maintenance_requests` table)."""

    __tablename__ = "facility_maintenance_requests"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fac_mnt_tenant_id_id"),
        UniqueConstraint("tenant_id", "request_number", name="uq_fac_mnt_tenant_req_number"),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id"],
            ["facility_campuses.tenant_id", "facility_campuses.id"],
            name="fk_fac_mnt_tenant_campus",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id", "building_id"],
            [
                "facility_buildings.tenant_id",
                "facility_buildings.campus_id",
                "facility_buildings.id",
            ],
            name="fk_fac_mnt_tenant_bldg_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id", "room_id"],
            ["facility_rooms.tenant_id", "facility_rooms.campus_id", "facility_rooms.id"],
            name="fk_fac_mnt_tenant_room_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "campus_id", "asset_id"],
            ["facility_assets.tenant_id", "facility_assets.campus_id", "facility_assets.id"],
            name="fk_fac_mnt_tenant_asset_ctx",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(request_number)) >= 1", name="ck_fac_mnt_req_no"),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_fac_mnt_title"),
        CheckConstraint("room_id IS NULL OR building_id IS NOT NULL", name="ck_fac_mnt_room_bldg"),
        CheckConstraint(
            "category IN ("
            "'electrical', 'plumbing', 'hvac', 'civil_structural', 'it_av', "
            "'lab_equipment', 'cleaning_sanitation', 'safety_security', 'furniture', 'other'"
            ")",
            name="ck_fac_mnt_category",
        ),
        CheckConstraint(
            "priority IN ('low', 'medium', 'high', 'critical')",
            name="ck_fac_mnt_priority",
        ),
        CheckConstraint(
            "status IN ("
            "'submitted', 'acknowledged', 'assigned', 'in_progress', "
            "'resolved', 'closed', 'cancelled'"
            ")",
            name="ck_fac_mnt_status",
        ),
        CheckConstraint(
            "maintenance_end_at IS NULL OR maintenance_start_at IS NULL "
            "OR maintenance_end_at > maintenance_start_at",
            name="ck_fac_mnt_window",
        ),
        Index("ix_fac_mnt_tenant_status", "tenant_id", "status"),
        Index("ix_fac_mnt_tenant_room", "tenant_id", "room_id"),
        Index("ix_fac_mnt_tenant_assigned", "tenant_id", "assigned_to_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    request_number: Mapped[str] = mapped_column(String(40), nullable=False)
    campus_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    building_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    room_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    priority: Mapped[str] = mapped_column(String(24), nullable=False, default="medium")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    blocks_scheduling: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    maintenance_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    maintenance_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="submitted")
    reported_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class FacilityMaintenanceHistory(Base):
    """Append-only maintenance lifecycle log (`facility_maintenance_history` table)."""

    __tablename__ = "facility_maintenance_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "maintenance_request_id"],
            ["facility_maintenance_requests.tenant_id", "facility_maintenance_requests.id"],
            name="fk_fac_mnt_hist_tenant_req",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_type IN ("
            "'created', 'acknowledged', 'assigned', 'started', "
            "'resolved', 'reopened', 'closed', 'cancelled', 'note_added'"
            ")",
            name="ck_fac_mnt_hist_event_type",
        ),
        Index(
            "ix_fac_mnt_hist_tenant_req_created",
            "tenant_id",
            "maintenance_request_id",
            "created_at",
        ),
        Index(
            "ix_fac_mnt_hist_tenant_req_txid",
            "tenant_id",
            "maintenance_request_id",
            "created_txid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    maintenance_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    assigned_to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(),
        nullable=True,
        server_default=text("pg_current_xact_id()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class FacilityAuditEvent(Base):
    """Append-only facilities governance audit log (`facility_audit_events`)."""

    __tablename__ = "facility_audit_events"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ("
            "'campus', 'building', 'floor', 'room', 'asset', "
            "'maintenance_request', 'academic_room_link'"
            ")",
            name="ck_fac_audit_entity_type",
        ),
        Index(
            "ix_fac_audit_tenant_entity",
            "tenant_id",
            "entity_type",
            "entity_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_value_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(),
        nullable=True,
        server_default=text("pg_current_xact_id()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
