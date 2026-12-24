import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class Tenant(Base, TimestampMixin):
    """
    Foundational university tenant registry (`tenants` table).

    Note: `slug` has `unique=True` without a redundant `index=True` because PostgreSQL
    automatically backs a UNIQUE constraint with a unique B-tree index (`uq_tenants_slug`).
    """

    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint(
            "char_length(country_code) = 2 AND country_code = upper(country_code)",
            name="country_code_iso2",
        ),
        CheckConstraint(
            "status IN ('provisioning', 'active', 'suspended', 'archived')",
            name="status_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="IN")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="provisioning")


class TenantProfile(Base, TimestampMixin):
    """
    Foundational tenant-owned institutional configuration profile (`tenant_profiles`).
    Protected by PostgreSQL Row-Level Security (`tenant_id`).
    """

    __tablename__ = "tenant_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_tenant_profiles_tenant_id"),
        UniqueConstraint("tenant_id", "id", name="uq_tenant_profiles_tenant_id_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    default_timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata"
    )
    academic_year_start_month: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=7)


class TenantSetting(Base, TimestampMixin):
    """
    Foundational tenant-owned key/value settings (`tenant_settings`).

    Demonstrates:
    - Tenant ownership & RLS isolation (`tenant_id`)
    - Tenant-scoped uniqueness (`uq_tenant_settings_tenant_key`)
    - Composite `(tenant_id, profile_id)` foreign key preventing cross-tenant parent links
    """

    __tablename__ = "tenant_settings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "setting_key", name="uq_tenant_settings_tenant_key"),
        ForeignKeyConstraint(
            ["tenant_id", "profile_id"],
            ["tenant_profiles.tenant_id", "tenant_profiles.id"],
            name="fk_tenant_settings_tenant_profile",
            ondelete="CASCADE",
        ),
        Index("ix_tenant_settings_tenant_profile", "tenant_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    setting_key: Mapped[str] = mapped_column(String(120), nullable=False)
    setting_value: Mapped[str] = mapped_column(String(1000), nullable=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
