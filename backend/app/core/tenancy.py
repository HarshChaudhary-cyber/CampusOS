from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from fastapi import status

from app.core.errors import CampusOSError


@dataclass(frozen=True, slots=True)
class TenantContext:
    """
    Immutable tenant execution context bound to a single request or background job.

    Security Note:
    This dataclass establishes the architectural boundary only. Full PostgreSQL Row-Level
    Security (RLS) and `SET LOCAL app.current_tenant_id` enforcement require dedicated
    migration, database role (`NOBYPASSRLS`), and negative isolation test milestones.
    """

    tenant_id: UUID
    tenant_slug: str
    source: str  # "verified_session" | "host_domain" | "worker_payload"


class TenantResolutionPort(Protocol):
    """Port implemented in upcoming milestones to resolve tenants from host/session."""

    async def resolve_by_host(self, host: str) -> TenantContext | None: ...


def validate_tenant_header_against_session(
    *,
    session_tenant_id: UUID | None,
    untrusted_header_tenant_id: str | None,
) -> TenantContext:
    """
    Enforce fail-closed tenant resolution boundary:
    - A client-supplied header (`X-Tenant-ID`) NEVER establishes trusted tenant context alone.
    - If a session exists and an untrusted header disagrees, reject immediately.
    """
    if session_tenant_id is None:
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="TENANT_CONTEXT_REQUIRED",
            title="Trusted Tenant Context Required",
            detail=(
                "Untrusted client headers cannot establish tenant context without a verified "
                "session or domain resolution."
            ),
            error_type="https://campusos.in/errors/tenant-context-required",
        )

    if untrusted_header_tenant_id is not None:
        try:
            header_uuid = UUID(untrusted_header_tenant_id.strip())
        except ValueError as exc:
            raise CampusOSError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="INVALID_TENANT_HEADER",
                title="Malformed Tenant Header",
                detail="Provided tenant header is not a valid UUID.",
            ) from exc

        if header_uuid != session_tenant_id:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="TENANT_MISMATCH",
                title="Tenant Context Mismatch",
                detail="Client-supplied tenant identifier does not match verified session tenant.",
                error_type="https://campusos.in/errors/tenant-mismatch",
            )

    return TenantContext(
        tenant_id=session_tenant_id,
        tenant_slug="verified-session",
        source="verified_session",
    )
