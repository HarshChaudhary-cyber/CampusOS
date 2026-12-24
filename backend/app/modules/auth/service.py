import hashlib
import hmac
import ipaddress
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from fastapi import status
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import (
    Argon2PasswordService,
    PermissionScope,
    RoleBinding,
    RoleKey,
    UserIdentity,
)
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.access.models import (
    InstitutionalMembership,
    MembershipRoleAssignment,
    Permission,
    PlatformRoleAssignment,
    Role,
    RolePermission,
)
from app.modules.auth.models import AuthAuditEvent, User, UserCredential, UserSession
from app.modules.auth.schemas import (
    ActiveRoleDescriptor,
    AuthUserResponse,
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    SessionSummaryResponse,
)
from app.modules.tenants.models import Tenant

EMAIL_REGEX = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_PASSWORD_HASHER = Argon2PasswordService()
# Precomputed valid Argon2id digest used to equalize timing when a login email does not exist.
_DUMMY_ARGON2_HASH = _PASSWORD_HASHER.hash_password("CampusOS-Dummy-Timing-Equalizer-2026!")


class EmailVerificationProviderPort(Protocol):
    """
    Boundary for future outbound verification email delivery.
    CampusOS does not claim email verification works until an SMTP/SES provider is configured.
    """

    async def send_verification_email(self, *, email: str, token: str) -> None: ...


def normalize_email(raw_email: str) -> str:
    """Normalize email consistently (trim + lowercase) and validate basic format."""
    normalized = raw_email.strip().lower()
    if not normalized or len(normalized) > 320 or not EMAIL_REGEX.match(normalized):
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_EMAIL_FORMAT",
            title="Invalid Email Address",
            detail="Please provide a valid email address.",
        )
    return normalized


def hash_secret_token(raw_token: str, secret: str) -> str:
    """Compute a 64-character HMAC-SHA256 hex digest for session/CSRF token persistence."""
    return hmac.new(
        secret.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def summarize_ip_prefix(raw_ip: str | None) -> str | None:
    """Store only a coarse network prefix (/24 IPv4, /48 IPv6) for privacy-conscious auditing."""
    if not raw_ip:
        return None
    try:
        addr = ipaddress.ip_address(raw_ip.strip())
        if addr.version == 4:
            net = ipaddress.ip_network(f"{addr}/24", strict=False)
            return str(net)
        net = ipaddress.ip_network(f"{addr}/48", strict=False)
        return str(net)
    except ValueError:
        return None


def summarize_user_agent(user_agent: str | None) -> str | None:
    if not user_agent:
        return None
    cleaned = " ".join(user_agent.split())
    return cleaned[:256]


def _to_auth_user_response(user: User, session_id: UUID) -> AuthUserResponse:
    return AuthUserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        email_verified=user.email_verified,
        active_session_id=session_id,
        tenant_id=None,
        membership_status="none_assigned",
    )


class AuthService:
    """Global user identity, credential verification, and server-side session service."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    def _secret(self) -> str:
        return self._settings.SESSION_SECRET.get_secret_value()

    async def _record_audit(
        self,
        *,
        event_type: str,
        outcome: str,
        user_id: UUID | None = None,
        session_id: UUID | None = None,
        failure_reason: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        self._session.add(
            AuthAuditEvent(
                user_id=user_id,
                session_id=session_id,
                event_type=event_type,
                outcome=outcome,
                failure_reason=failure_reason,
                ip_prefix=summarize_ip_prefix(ip_address),
                user_agent_summary=summarize_user_agent(user_agent),
                correlation_id=correlation_id_ctx.get()[:64],
            )
        )

    async def _create_session(
        self,
        *,
        user_id: UUID,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[UserSession, str, str]:
        now = datetime.now(UTC)
        raw_session_token = secrets.token_urlsafe(32)
        raw_csrf_token = secrets.token_urlsafe(32)
        secret = self._secret()

        db_session = UserSession(
            user_id=user_id,
            token_hash=hash_secret_token(raw_session_token, secret),
            csrf_token_hash=hash_secret_token(raw_csrf_token, secret),
            expires_at=now + timedelta(seconds=self._settings.SESSION_TTL_SECONDS),
            idle_expires_at=now + timedelta(seconds=self._settings.SESSION_IDLE_TIMEOUT_SECONDS),
            last_seen_at=now,
            user_agent_summary=summarize_user_agent(user_agent),
            ip_prefix=summarize_ip_prefix(ip_address),
        )
        self._session.add(db_session)
        await self._session.flush()
        return db_session, raw_session_token, raw_csrf_token

    async def register_local_user(
        self,
        payload: RegisterRequest,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[AuthUserResponse, str, str]:
        if not self._settings.ALLOW_SELF_REGISTRATION:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="REGISTRATION_DISABLED",
                title="Self-Registration Disabled",
                detail="Account creation is controlled by institutional administrators.",
            )

        email = normalize_email(payload.email)
        full_name = " ".join(payload.full_name.split())
        if len(full_name) < 2:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_FULL_NAME",
                title="Invalid Full Name",
                detail="Full name must contain at least 2 non-whitespace characters.",
            )

        existing = (
            await self._session.execute(select(User.id).where(User.email == email))
        ).scalar_one_or_none()
        if existing is not None:
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="EMAIL_ALREADY_REGISTERED",
                title="Email Already Registered",
                detail="An account with this email address already exists.",
            )

        password_hash = _PASSWORD_HASHER.hash_password(payload.password)
        now = datetime.now(UTC)
        user_status = (
            "pending_verification" if self._settings.REQUIRE_EMAIL_VERIFICATION else "active"
        )

        user = User(
            email=email,
            full_name=full_name,
            status=user_status,
            email_verified=False,
        )
        self._session.add(user)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="EMAIL_ALREADY_REGISTERED",
                title="Email Already Registered",
                detail="An account with this email address already exists.",
            ) from exc

        cred = UserCredential(
            user_id=user.id,
            provider_type="local_password",
            password_hash=password_hash,
            password_updated_at=now,
            failed_attempts=0,
        )
        self._session.add(cred)
        await self._session.flush()

        db_session, raw_token, raw_csrf = await self._create_session(
            user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self._record_audit(
            event_type="register",
            outcome="success",
            user_id=user.id,
            session_id=db_session.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return _to_auth_user_response(user, db_session.id), raw_token, raw_csrf

    async def login_with_password(
        self,
        payload: LoginRequest,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[AuthUserResponse, str, str]:
        email = normalize_email(payload.email)
        now = datetime.now(UTC)

        row = (
            await self._session.execute(
                select(User, UserCredential)
                .join(UserCredential, UserCredential.user_id == User.id)
                .where(
                    User.email == email,
                    UserCredential.provider_type == "local_password",
                )
            )
        ).one_or_none()

        generic_error = CampusOSError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_CREDENTIALS",
            title="Authentication Failed",
            detail="Invalid email or password.",
            error_type="https://campusos.in/errors/invalid-credentials",
        )

        if row is None:
            _PASSWORD_HASHER.verify_password(payload.password, _DUMMY_ARGON2_HASH)
            await self._record_audit(
                event_type="login",
                outcome="failure",
                failure_reason="unknown_account",
                ip_address=ip_address,
                user_agent=user_agent,
            )
            raise generic_error

        user, cred = row
        if cred.locked_until is not None and cred.locked_until > now:
            _PASSWORD_HASHER.verify_password(payload.password, _DUMMY_ARGON2_HASH)
            await self._record_audit(
                event_type="login",
                outcome="failure",
                user_id=user.id,
                failure_reason="account_locked",
                ip_address=ip_address,
                user_agent=user_agent,
            )
            raise generic_error

        password_ok = bool(
            cred.password_hash
            and _PASSWORD_HASHER.verify_password(payload.password, cred.password_hash)
        )
        if not password_ok or user.status != "active":
            cred.failed_attempts += 1
            if cred.failed_attempts >= self._settings.AUTH_LOCKOUT_THRESHOLD:
                cred.locked_until = now + timedelta(seconds=self._settings.AUTH_LOCKOUT_SECONDS)
            await self._record_audit(
                event_type="login",
                outcome="failure",
                user_id=user.id,
                failure_reason="invalid_password" if not password_ok else f"status_{user.status}",
                ip_address=ip_address,
                user_agent=user_agent,
            )
            raise generic_error

        cred.failed_attempts = 0
        cred.locked_until = None

        # Always mint a brand-new server-side session token on login (prevents session fixation)
        db_session, raw_token, raw_csrf = await self._create_session(
            user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self._record_audit(
            event_type="login",
            outcome="success",
            user_id=user.id,
            session_id=db_session.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        identity, tenant_slug, tenant_name = await self.resolve_identity_context(
            user=user,
            session_row=db_session,
        )
        return (
            self.build_auth_user_response(
                user=user,
                session_id=db_session.id,
                identity=identity,
                tenant_slug=tenant_slug,
                tenant_name=tenant_name,
            ),
            raw_token,
            raw_csrf,
        )

    async def resolve_identity_context(
        self,
        *,
        user: User,
        session_row: UserSession,
    ) -> tuple[UserIdentity, str | None, str | None]:
        """
        Resolve verified platform roles and active institutional context for a validated
        session without trusting any client headers. Immediately clears context if the
        underlying membership or tenant is no longer active.
        """
        now = datetime.now(UTC)

        # 1. Load non-tenant platform roles (never grants tenant access)
        platform_rows = (
            (
                await self._session.execute(
                    select(Role.key)
                    .join(PlatformRoleAssignment, PlatformRoleAssignment.role_id == Role.id)
                    .where(
                        PlatformRoleAssignment.user_id == user.id,
                        PlatformRoleAssignment.revoked_at.is_(None),
                        Role.scope_category == "platform",
                    )
                )
            )
            .scalars()
            .all()
        )
        platform_roles = tuple(RoleKey(k) for k in platform_rows)
        platform_perms: set[str] = set()
        for pr in platform_roles:
            platform_perms.update(ROLE_PERMISSION_MATRIX.get(pr, ()))

        # 2. Check if user has any active institutional memberships (via user_id RLS)
        await self._session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": str(user.id)},
        )
        has_any_membership = (
            await self._session.execute(
                select(InstitutionalMembership.id)
                .where(
                    InstitutionalMembership.user_id == user.id,
                    InstitutionalMembership.status == "active",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        await self._session.execute(text("SELECT set_config('app.current_user_id', '', true)"))

        resolved_tenant_id: UUID | None = None
        resolved_tenant_slug: str | None = None
        resolved_tenant_name: str | None = None
        resolved_membership_id: UUID | None = None
        resolved_status = "none_selected" if has_any_membership is not None else "none_assigned"
        bindings: list[RoleBinding] = []
        inst_perms: set[str] = set()

        if (
            session_row.active_tenant_id is not None
            and session_row.active_membership_id is not None
        ):
            target_tid = session_row.active_tenant_id
            await self._session.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(target_tid)},
            )
            try:
                m_row = (
                    await self._session.execute(
                        select(InstitutionalMembership, Tenant)
                        .join(Tenant, Tenant.id == InstitutionalMembership.tenant_id)
                        .where(
                            InstitutionalMembership.id == session_row.active_membership_id,
                            InstitutionalMembership.tenant_id == target_tid,
                            InstitutionalMembership.user_id == user.id,
                        )
                    )
                ).one_or_none()

                membership_valid = False
                if m_row is not None:
                    membership_obj, tenant_obj = m_row
                    starts_ok = membership_obj.starts_at is None or membership_obj.starts_at <= now
                    ends_ok = membership_obj.ends_at is None or membership_obj.ends_at > now
                    membership_valid = (
                        membership_obj.status == "active"
                        and tenant_obj.status == "active"
                        and starts_ok
                        and ends_ok
                    )

                if membership_valid and m_row is not None:
                    membership_obj, tenant_obj = m_row
                    resolved_tenant_id = tenant_obj.id
                    resolved_tenant_slug = tenant_obj.slug
                    resolved_tenant_name = tenant_obj.name
                    resolved_membership_id = membership_obj.id
                    resolved_status = "active"

                    role_rows = (
                        await self._session.execute(
                            select(
                                Role.key,
                                MembershipRoleAssignment.scope_type,
                                MembershipRoleAssignment.scope_id,
                            )
                            .join(
                                MembershipRoleAssignment,
                                MembershipRoleAssignment.role_id == Role.id,
                            )
                            .where(
                                MembershipRoleAssignment.tenant_id == target_tid,
                                MembershipRoleAssignment.membership_id == membership_obj.id,
                                MembershipRoleAssignment.revoked_at.is_(None),
                                Role.scope_category == "institutional",
                            )
                        )
                    ).all()

                    perm_rows = (
                        (
                            await self._session.execute(
                                select(Permission.code)
                                .join(RolePermission, RolePermission.permission_id == Permission.id)
                                .join(Role, Role.id == RolePermission.role_id)
                                .join(
                                    MembershipRoleAssignment,
                                    MembershipRoleAssignment.role_id == Role.id,
                                )
                                .where(
                                    MembershipRoleAssignment.tenant_id == target_tid,
                                    MembershipRoleAssignment.membership_id == membership_obj.id,
                                    MembershipRoleAssignment.revoked_at.is_(None),
                                    Role.scope_category == "institutional",
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    inst_perms.update(perm_rows)

                    for rk, st, sid in role_rows:
                        bindings.append(
                            RoleBinding(
                                role=RoleKey(rk),
                                scope_type=PermissionScope(st),
                                scope_id=sid,
                            )
                        )
                else:
                    session_row.active_tenant_id = None
                    session_row.active_membership_id = None
                    session_row.context_selected_at = None
            finally:
                await self._session.execute(
                    text("SELECT set_config('app.current_tenant_id', '', true)")
                )

        identity = UserIdentity(
            user_id=user.id,
            tenant_id=resolved_tenant_id,
            email=user.email,
            roles=tuple(bindings),
            mfa_verified=False,
            membership_id=resolved_membership_id,
            membership_status=resolved_status,
            permissions=frozenset(inst_perms),
            platform_roles=platform_roles,
            platform_permissions=frozenset(platform_perms),
        )
        return identity, resolved_tenant_slug, resolved_tenant_name

    async def authenticate_session_token(
        self, raw_token: str | None, *, touch: bool = True
    ) -> tuple[UserIdentity, User, UserSession, str | None, str | None]:
        if not raw_token:
            raise CampusOSError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="AUTHENTICATION_REQUIRED",
                title="Authentication Required",
                detail="A valid authenticated session is required.",
                error_type="https://campusos.in/errors/authentication-required",
            )

        token_hash = hash_secret_token(raw_token, self._secret())
        now = datetime.now(UTC)

        row = (
            await self._session.execute(
                select(UserSession, User)
                .join(User, User.id == UserSession.user_id)
                .where(UserSession.token_hash == token_hash)
            )
        ).one_or_none()

        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="INVALID_SESSION",
                title="Invalid Session",
                detail="Your session is invalid or has expired.",
            )

        db_session, user = row
        if (
            db_session.revoked_at is not None
            or db_session.expires_at <= now
            or db_session.idle_expires_at <= now
            or user.status != "active"
        ):
            raise CampusOSError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="SESSION_EXPIRED_OR_REVOKED",
                title="Session Inactive",
                detail="Your session has expired or been revoked.",
            )

        if touch:
            db_session.last_seen_at = now
            new_idle = now + timedelta(seconds=self._settings.SESSION_IDLE_TIMEOUT_SECONDS)
            db_session.idle_expires_at = min(new_idle, db_session.expires_at)

        identity, tenant_slug, tenant_name = await self.resolve_identity_context(
            user=user,
            session_row=db_session,
        )
        return identity, user, db_session, tenant_slug, tenant_name

    @staticmethod
    def build_auth_user_response(
        *,
        user: User,
        session_id: UUID,
        identity: UserIdentity | None = None,
        tenant_slug: str | None = None,
        tenant_name: str | None = None,
    ) -> AuthUserResponse:
        if identity is None:
            return _to_auth_user_response(user, session_id)
        return AuthUserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            status=user.status,
            email_verified=user.email_verified,
            active_session_id=session_id,
            tenant_id=identity.tenant_id,
            tenant_slug=tenant_slug,
            tenant_name=tenant_name,
            active_membership_id=identity.membership_id,
            membership_status=identity.membership_status,
            active_roles=[
                ActiveRoleDescriptor(
                    role_key=str(r.role),
                    scope_type=str(r.scope_type),
                    scope_id=r.scope_id,
                )
                for r in identity.roles
            ],
            effective_permissions=sorted(identity.permissions),
            platform_roles=[str(r) for r in identity.platform_roles],
            platform_permissions=sorted(identity.platform_permissions),
        )

    def verify_csrf_tokens(
        self,
        *,
        db_session: UserSession,
        csrf_cookie: str | None,
        csrf_header: str | None,
    ) -> None:
        if not csrf_cookie or not csrf_header:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="CSRF_TOKEN_MISSING",
                title="CSRF Verification Failed",
                detail="Missing CSRF protection token.",
            )
        if not hmac.compare_digest(csrf_cookie, csrf_header):
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="CSRF_TOKEN_MISMATCH",
                title="CSRF Verification Failed",
                detail="CSRF token mismatch.",
            )
        expected_hash = hash_secret_token(csrf_header, self._secret())
        if not hmac.compare_digest(expected_hash, db_session.csrf_token_hash):
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="CSRF_TOKEN_INVALID",
                title="CSRF Verification Failed",
                detail="CSRF token is not bound to the active session.",
            )

    async def logout_current_session(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        await self._session.execute(
            update(UserSession)
            .where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason="user_logout")
        )
        await self._record_audit(
            event_type="logout",
            outcome="revoked",
            user_id=user_id,
            session_id=session_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )

    async def logout_all_sessions(
        self,
        *,
        user_id: UUID,
        current_session_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> int:
        now = datetime.now(UTC)
        result = await self._session.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revocation_reason="logout_all")
            .returning(UserSession.id)
        )
        revoked_ids = result.scalars().all()
        await self._record_audit(
            event_type="logout_all",
            outcome="revoked",
            user_id=user_id,
            session_id=current_session_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return len(revoked_ids)

    async def list_user_sessions(
        self, *, user_id: UUID, current_session_id: UUID
    ) -> list[SessionSummaryResponse]:
        rows = (
            (
                await self._session.execute(
                    select(UserSession)
                    .where(UserSession.user_id == user_id)
                    .order_by(UserSession.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [
            SessionSummaryResponse(
                id=row.id,
                created_at=row.created_at,
                last_seen_at=row.last_seen_at,
                expires_at=row.expires_at,
                idle_expires_at=row.idle_expires_at,
                revoked_at=row.revoked_at,
                revocation_reason=row.revocation_reason,
                user_agent_summary=row.user_agent_summary,
                is_current=(row.id == current_session_id),
            )
            for row in rows
        ]

    async def revoke_specific_session(
        self,
        *,
        user_id: UUID,
        target_session_id: UUID,
        current_session_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> bool:
        target = (
            await self._session.execute(
                select(UserSession).where(
                    UserSession.id == target_session_id,
                    UserSession.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if target is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="SESSION_NOT_FOUND",
                title="Session Not Found",
                detail="The specified session does not exist for the current user.",
            )
        if target.revoked_at is None:
            target.revoked_at = datetime.now(UTC)
            target.revocation_reason = "user_revoked"
            await self._record_audit(
                event_type="session_revoked",
                outcome="revoked",
                user_id=user_id,
                session_id=target.id,
                ip_address=ip_address,
                user_agent=user_agent,
            )
        return target.id == current_session_id

    async def change_password(
        self,
        *,
        user_id: UUID,
        current_session_id: UUID,
        payload: ChangePasswordRequest,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[AuthUserResponse, str, str]:
        row = (
            await self._session.execute(
                select(User, UserCredential)
                .join(UserCredential, UserCredential.user_id == User.id)
                .where(
                    User.id == user_id,
                    UserCredential.provider_type == "local_password",
                )
            )
        ).one_or_none()

        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="INVALID_CURRENT_PASSWORD",
                title="Current Password Incorrect",
                detail="The current password provided is incorrect.",
            )
        user, cred = row

        if not cred.password_hash or not _PASSWORD_HASHER.verify_password(
            payload.current_password, cred.password_hash
        ):
            await self._record_audit(
                event_type="password_change",
                outcome="failure",
                user_id=user.id,
                session_id=current_session_id,
                failure_reason="invalid_current_password",
                ip_address=ip_address,
                user_agent=user_agent,
            )
            raise CampusOSError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="INVALID_CURRENT_PASSWORD",
                title="Current Password Incorrect",
                detail="The current password provided is incorrect.",
            )

        now = datetime.now(UTC)
        cred.password_hash = _PASSWORD_HASHER.hash_password(payload.new_password)
        cred.password_updated_at = now
        cred.failed_attempts = 0
        cred.locked_until = None

        # Revoke ALL existing sessions on password change, then mint a fresh rotated session
        await self._session.execute(
            update(UserSession)
            .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revocation_reason="password_changed")
        )
        new_session, raw_token, raw_csrf = await self._create_session(
            user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self._record_audit(
            event_type="password_change",
            outcome="success",
            user_id=user.id,
            session_id=new_session.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return _to_auth_user_response(user, new_session.id), raw_token, raw_csrf
