import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class Role(Base, TimestampMixin):
    """Canonical role definition catalog (`roles` table, migration-seeded, runtime SELECT-only)."""

    __tablename__ = "roles"
    __table_args__ = (
        CheckConstraint(
            "scope_category IN ('platform', 'institutional')",
            name="scope_category_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    scope_category: Mapped[str] = mapped_column(String(32), nullable=False)
    max_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)


class Permission(Base, TimestampMixin):
    """Explicit permission catalog (`permissions` table, migration-seeded, runtime SELECT-only)."""

    __tablename__ = "permissions"
    __table_args__ = (
        CheckConstraint(
            "scope_category IN ('platform', 'institutional')",
            name="scope_category_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    scope_category: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)


class RolePermission(Base):
    """Seeded baseline role-to-permission mappings (`role_permissions` table)."""

    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        primary_key=True,
    )


class Department(Base, TimestampMixin):
    """
    Lightweight tenant-owned organizational unit (`departments` table).

    Provides an RLS-enforced scope anchor for department-scoped RBAC checks without
    implementing full Academic Management (M3) business workflows.
    """

    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_departments_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_departments_tenant_code"),
        CheckConstraint(
            "status IN ('active', 'inactive')",
            name="status_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")


class InstitutionalMembership(Base, TimestampMixin):
    """
    User's relationship to a specific university tenant (`institutional_memberships` table).

    Enforces:
    - Single active/pending/suspended membership per `(tenant_id, user_id)` via partial index.
    - Composite unique `(tenant_id, id)` for cross-tenant-safe role assignment foreign keys.
    - PostgreSQL RLS with `FORCE ROW LEVEL SECURITY`.
    """

    __tablename__ = "institutional_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_institutional_memberships_tenant_id_id"),
        CheckConstraint(
            "status IN ('invited', 'pending_approval', 'active', 'suspended', 'revoked')",
            name="status_valid",
        ),
        Index(
            "uq_institutional_memberships_tenant_user_live",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text(
                "status IN ('invited', 'pending_approval', 'active', 'suspended')"
            ),
        ),
        Index("ix_institutional_memberships_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="invited")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class MembershipInvitation(Base, TimestampMixin):
    """
    Single-use, expiring institutional onboarding invitation (`membership_invitations`).

    Stores ONLY HMAC-SHA256 `token_hash`, never plaintext invitation tokens.
    """

    __tablename__ = "membership_invitations"
    __table_args__ = (
        CheckConstraint(
            "invited_email = lower(btrim(invited_email))",
            name="invited_email_normalized",
        ),
        CheckConstraint(
            "initial_scope_type IN ('INSTITUTION', 'DEPARTMENT', 'COURSE', 'SELF')",
            name="initial_scope_type_valid",
        ),
        CheckConstraint(
            "(initial_scope_type = 'INSTITUTION' AND initial_scope_id IS NULL) OR "
            "(initial_scope_type IN ('DEPARTMENT', 'COURSE', 'SELF') "
            "AND initial_scope_id IS NOT NULL)",
            name="initial_scope_binding_consistent",
        ),
        Index("ix_membership_invitations_tenant_email", "tenant_id", "invited_email"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invited_email: Mapped[str] = mapped_column(String(320), nullable=False)
    invited_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    initial_role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    initial_scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    initial_scope_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class MembershipRoleAssignment(Base, TimestampMixin):
    """
    Scoped institutional role assignment bound to `(tenant_id, membership_id)` via
    composite foreign key and enforced by PostgreSQL RLS (`membership_role_assignments`).
    """

    __tablename__ = "membership_role_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_mra_tenant_membership",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "scope_type IN ('INSTITUTION', 'DEPARTMENT', 'COURSE', 'SELF')",
            name="scope_type_valid",
        ),
        CheckConstraint(
            "(scope_type = 'INSTITUTION' AND scope_id IS NULL) OR "
            "(scope_type IN ('DEPARTMENT', 'COURSE', 'SELF') AND scope_id IS NOT NULL)",
            name="scope_binding_consistent",
        ),
        Index(
            "uq_mra_active_binding",
            "tenant_id",
            "membership_id",
            "role_id",
            "scope_type",
            text("COALESCE(scope_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_mra_tenant_membership", "tenant_id", "membership_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    revocation_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class PlatformRoleAssignment(Base, TimestampMixin):
    """
    Strictly non-tenant SaaS platform role assignment (`platform_role_assignments`).
    Completely isolated from institutional memberships and grants zero default tenant access.
    """

    __tablename__ = "platform_role_assignments"
    __table_args__ = (
        Index(
            "uq_platform_role_active",
            "user_id",
            "role_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revocation_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class AuthzAuditEvent(Base):
    """
    Append-only membership & authorization security audit log (`authz_audit_events`).

    `campusos_app` receives SELECT and INSERT only; UPDATE and DELETE are revoked and
    blocked by PostgreSQL RLS.
    """

    __tablename__ = "authz_audit_events"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('success', 'denied', 'failure')",
            name="outcome_valid",
        ),
        Index("ix_authz_audit_events_tenant_occurred", "tenant_id", "occurred_at"),
        Index("ix_authz_audit_events_occurred", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False, default="-")
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
