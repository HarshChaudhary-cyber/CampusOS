"""
Restricted operational CLI for bootstrapping initial university tenants and
explicit initial administrator assignments without open HTTP endpoints or
hardcoded credentials.

Run using MIGRATION_DATABASE_URL (never expose via public API):
  python -m app.cli.bootstrap create-tenant --slug sample-uni --name "Sample University"
  python -m app.cli.bootstrap grant-university-admin --email admin@sample.edu --slug sample-uni
  python -m app.cli.bootstrap grant-platform-super-admin --email ops@campusos.in
"""

import argparse
import asyncio
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.security import PermissionScope, RoleKey
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.models import (
    AuthzAuditEvent,
    InstitutionalMembership,
    MembershipRoleAssignment,
    PlatformRoleAssignment,
    Role,
)
from app.modules.auth.models import User
from app.modules.auth.service import normalize_email
from app.modules.tenants.models import Tenant


def _migrator_db(settings: Settings) -> DatabaseManager:
    mig_url = settings.require_migration_url()
    mig_settings = Settings(
        APP_ENV="test" if settings.APP_ENV == "test" else "development",
        DATABASE_URL=mig_url,
        TEST_DATABASE_URL=mig_url,
        TEST_MIGRATION_DATABASE_URL=None,
        MIGRATION_DATABASE_URL=None,
    )
    return DatabaseManager(mig_settings)


async def create_tenant(*, slug: str, name: str, country_code: str = "IN") -> None:
    settings = get_settings()
    mig_db = _migrator_db(settings)
    app_db = DatabaseManager(settings)
    try:
        async with mig_db.unscoped_session() as db:
            tenant = Tenant(
                slug=slug.strip().lower(),
                name=" ".join(name.split()),
                country_code=country_code.strip().upper(),
                status="active",
            )
            db.add(tenant)
            await db.flush()
            tenant_id = tenant.id
            tenant_slug = tenant.slug

        if app_db.is_configured:
            async with app_db.unscoped_session() as app_sess:
                app_sess.add(
                    AuthzAuditEvent(
                        tenant_id=tenant_id,
                        action="platform.tenant_created",
                        outcome="success",
                        resource_type="tenant",
                        resource_id=str(tenant_id),
                        reason=f"Bootstrapped active tenant '{tenant_slug}' via operator CLI.",
                        correlation_id="cli-bootstrap",
                    )
                )
        print(f"Created tenant id={tenant_id} slug={tenant_slug}")
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def grant_university_admin(*, email_raw: str, tenant_slug: str) -> None:
    settings = get_settings()
    db_manager = DatabaseManager(settings)
    if not db_manager.is_configured:
        raise RuntimeError("DATABASE_URL must be configured to write tenant-scoped memberships.")
    email = normalize_email(email_raw)
    now = datetime.now(UTC)
    try:
        async with db_manager.unscoped_session() as db:
            user = (await db.execute(select(User).where(User.email == email))).scalar_one()
            tenant = (
                await db.execute(select(Tenant).where(Tenant.slug == tenant_slug.strip().lower()))
            ).scalar_one()
            role = (
                await db.execute(select(Role).where(Role.key == RoleKey.UNIVERSITY_ADMIN))
            ).scalar_one()

        ctx = TenantContext(tenant_id=tenant.id, tenant_slug=tenant.slug, source="cli_bootstrap")
        async with db_manager.tenant_session(ctx) as db:
            existing = (
                await db.execute(
                    select(InstitutionalMembership).where(
                        InstitutionalMembership.tenant_id == tenant.id,
                        InstitutionalMembership.user_id == user.id,
                        InstitutionalMembership.status.in_(
                            ["invited", "pending_approval", "active", "suspended"]
                        ),
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                membership = InstitutionalMembership(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    status="active",
                    starts_at=now,
                    approved_at=now,
                    status_reason="Explicit operator CLI bootstrap",
                )
                db.add(membership)
                await db.flush()
            else:
                existing.status = "active"
                existing.approved_at = now
                membership = existing

            binding = MembershipRoleAssignment(
                tenant_id=tenant.id,
                membership_id=membership.id,
                role_id=role.id,
                scope_type=PermissionScope.INSTITUTION,
                scope_id=None,
            )
            db.add(binding)
            db.add(
                AuthzAuditEvent(
                    tenant_id=tenant.id,
                    target_user_id=user.id,
                    membership_id=membership.id,
                    action="role.assigned",
                    outcome="success",
                    resource_type="institutional_membership",
                    resource_id=str(membership.id),
                    reason="Initial university_admin assigned via operator CLI.",
                    correlation_id="cli-bootstrap",
                )
            )
            print(f"Granted university_admin to {email} for tenant={tenant.slug}")
    finally:
        await db_manager.dispose()


async def grant_platform_super_admin(*, email_raw: str) -> None:
    settings = get_settings()
    db_manager = DatabaseManager(settings)
    if not db_manager.is_configured:
        raise RuntimeError("DATABASE_URL must be configured to grant platform_super_admin.")
    email = normalize_email(email_raw)
    try:
        async with db_manager.unscoped_session() as db:
            user = (await db.execute(select(User).where(User.email == email))).scalar_one()
            role = (
                await db.execute(select(Role).where(Role.key == RoleKey.PLATFORM_SUPER_ADMIN))
            ).scalar_one()
            db.add(PlatformRoleAssignment(user_id=user.id, role_id=role.id))
            db.add(
                AuthzAuditEvent(
                    tenant_id=None,
                    target_user_id=user.id,
                    action="platform.role_assigned",
                    outcome="success",
                    resource_type="platform_role_assignment",
                    resource_id=str(user.id),
                    reason="Granted platform_super_admin via operator CLI.",
                    correlation_id="cli-bootstrap",
                )
            )
            print(f"Granted platform_super_admin to {email}")
    finally:
        await db_manager.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="CampusOS explicit tenant & admin bootstrap CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_tenant = sub.add_parser("create-tenant", help="Create an active university tenant")
    p_tenant.add_argument("--slug", required=True)
    p_tenant.add_argument("--name", required=True)
    p_tenant.add_argument("--country-code", default="IN")

    p_uadmin = sub.add_parser(
        "grant-university-admin", help="Grant university_admin to an existing verified user"
    )
    p_uadmin.add_argument("--email", required=True)
    p_uadmin.add_argument("--slug", required=True)

    p_padmin = sub.add_parser(
        "grant-platform-super-admin", help="Grant platform_super_admin to an existing user"
    )
    p_padmin.add_argument("--email", required=True)

    args = parser.parse_args()
    if args.cmd == "create-tenant":
        asyncio.run(create_tenant(slug=args.slug, name=args.name, country_code=args.country_code))
    elif args.cmd == "grant-university-admin":
        asyncio.run(grant_university_admin(email_raw=args.email, tenant_slug=args.slug))
    elif args.cmd == "grant-platform-super-admin":
        asyncio.run(grant_platform_super_admin(email_raw=args.email))


if __name__ == "__main__":
    main()
