"""Shared scope, conflict mapping, sequence, and redaction helpers for Research."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, exists, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import PermissionScope, RoleKey, UserIdentity
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.research.models import (
    ResearchAuditEvent,
    ResearchFundingAllocation,
    ResearchFundingAward,
    ResearchMilestone,
    ResearchProject,
    ResearchProposal,
    ResearchPublication,
    ResearchTeamMember,
)

_ROLE_PERMS: dict[RoleKey, frozenset[str]] = {
    rk: frozenset(perms) for rk, perms in ROLE_PERMISSION_MATRIX.items()
}


def money_str(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01'))}"


def _extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)
    return (
        constraint if isinstance(constraint, str) else "",
        sqlstate if isinstance(sqlstate, str) else "",
        msg,
    )


def raise_research_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = _extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="RESEARCH_CONCURRENT_CONFLICT",
            title="Concurrent research update conflict",
            detail="A concurrent update is in progress; please retry cleanly.",
        ) from exc

    constraint_map: dict[str, tuple[int, str, str, str]] = {
        "uq_res_team_active_pi": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_PI",
            "Active Principal Investigator exists",
            "This project already has an active Principal Investigator.",
        ),
        "uq_res_team_active_user": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_TEAM_MEMBER",
            "Duplicate team member",
            "This user is already an active member of this research project.",
        ),
        "uq_res_team_active_ext_email": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_EXTERNAL_MEMBER",
            "Duplicate external collaborator",
            "An active external collaborator with this email is already on this project.",
        ),
        "uq_res_pub_tenant_doi": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_DOI",
            "Duplicate publication DOI",
            "A research output with this DOI already exists in this university.",
        ),
        "uq_res_pub_tenant_ext_id": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_EXTERNAL_ID",
            "Duplicate output identifier",
            "A research output with this identifier and type already exists in this university.",
        ),
        "uq_res_fund_tenant_norm_ref": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_AWARD_REF",
            "Duplicate award reference number",
            "A funding award with this reference number already exists in this university.",
        ),
        "uq_res_prop_ver_tenant_prop_ver": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_PROPOSAL_VERSION",
            "Duplicate proposal version",
            "This proposal version already exists.",
        ),
        "uq_res_pub_auth_active_order": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_DUPLICATE_AUTHOR_ORDER",
            "Duplicate author order",
            "Each active publication author must have a unique author_order.",
        ),
        "ck_res_prop_no_self_reviewer": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_SELF_REVIEW_FORBIDDEN",
            "Self-review forbidden",
            "The submitting researcher cannot be assigned as reviewer of their own proposal.",
        ),
        "ck_res_prop_no_self_decision": (
            status.HTTP_409_CONFLICT,
            "RESEARCH_SELF_DECISION_FORBIDDEN",
            "Self-approval forbidden",
            "The submitting researcher cannot approve or reject their own proposal.",
        ),
    }
    if constraint in constraint_map:
        st, code, title, detail = constraint_map[constraint]
        raise CampusOSError(status_code=st, code=code, title=title, detail=detail) from exc

    msg_prefixes: tuple[tuple[str, int, str, str], ...] = (
        (
            "RESEARCH_ACTOR_PERMISSION_DENIED:",
            status.HTTP_403_FORBIDDEN,
            "AUTHORIZATION_DENIED",
            "Access Denied",
        ),
        (
            "RESEARCH_PUBLICATION_LOCKED:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_PUBLICATION_LOCKED",
            "Verified publication locked",
        ),
        (
            "RESEARCH_ALLOCATION_EXCEEDS_AWARD:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_ALLOCATION_EXCEEDS_AWARD",
            "Allocation exceeds award",
        ),
        (
            "RESEARCH_PROJECT_INVALID_TRANSITION:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_INVALID_TRANSITION",
            "Invalid project lifecycle transition",
        ),
        (
            "RESEARCH_PROPOSAL_INVALID_TRANSITION:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_INVALID_TRANSITION",
            "Invalid proposal lifecycle transition",
        ),
        (
            "RESEARCH_FUNDING_INVALID_TRANSITION:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_INVALID_TRANSITION",
            "Invalid funding award transition",
        ),
        (
            "RESEARCH_PROJECT_TERMINAL:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_PROJECT_TERMINAL",
            "Project is in terminal state",
        ),
        (
            "RESEARCH_PROPOSAL_TERMINAL:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_PROPOSAL_TERMINAL",
            "Proposal cannot be modified in current status",
        ),
        (
            "RESEARCH_PROPOSAL_LOCKED:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_PROPOSAL_LOCKED",
            "Proposal is locked outside draft",
        ),
        (
            "RESEARCH_FUNDING_TERMINAL:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_FUNDING_TERMINAL",
            "Funding award is in terminal state",
        ),
        (
            "RESEARCH_MILESTONE_TERMINAL:",
            status.HTTP_409_CONFLICT,
            "RESEARCH_MILESTONE_TERMINAL",
            "Milestone is in terminal state",
        ),
        (
            "RESEARCH_INVALID_EVIDENCE_REF:",
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "RESEARCH_INVALID_EVIDENCE_REF",
            "Invalid evidence reference",
        ),
    )
    for prefix, st, code, title in msg_prefixes:
        if prefix in msg:
            detail = msg.split(prefix, 1)[-1].strip().splitlines()[0]
            raise CampusOSError(
                status_code=st, code=code, title=title, detail=detail or fallback_detail
            ) from exc

    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="RESEARCH_CONFLICT",
        title="Research operation conflict",
        detail=fallback_detail,
    ) from exc


@dataclass(frozen=True, slots=True)
class ResearchAccessScope:
    """Per-permission resolved access boundary without cross-binding privilege leakage."""

    has_access: bool
    institution_wide: bool
    department_ids: frozenset[UUID]
    faculty_own_only: bool
    faculty_create_dept_ids: frozenset[UUID]
    faculty_any_dept: bool
    student_own_only: bool

    def covers_staff_department(self, department_id: UUID) -> bool:
        return self.institution_wide or department_id in self.department_ids


def resolve_research_access(identity: UserIdentity, permission: str) -> ResearchAccessScope:
    """
    Evaluate each `RoleBinding` independently so permissions from one role never
    combine with broader scopes from another role.
    """
    if identity.tenant_id is None or identity.membership_status != "active":
        return ResearchAccessScope(
            has_access=False,
            institution_wide=False,
            department_ids=frozenset(),
            faculty_own_only=False,
            faculty_create_dept_ids=frozenset(),
            faculty_any_dept=False,
            student_own_only=False,
        )

    inst_wide = False
    dept_ids: set[UUID] = set()
    faculty_own = False
    faculty_depts: set[UUID] = set()
    faculty_any_dept = False
    student_own = False

    for binding in identity.roles:
        if binding.scope_type == PermissionScope.PLATFORM:
            continue
        perms = _ROLE_PERMS.get(binding.role, frozenset())
        if permission not in perms:
            continue

        if binding.role == RoleKey.STUDENT:
            if binding.scope_type in (PermissionScope.SELF, PermissionScope.INSTITUTION):
                student_own = True
            continue

        if binding.role == RoleKey.FACULTY:
            faculty_own = True
            if binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
                faculty_depts.add(binding.scope_id)
            elif binding.scope_type in (
                PermissionScope.INSTITUTION,
                PermissionScope.COURSE,
                PermissionScope.SELF,
            ):
                faculty_any_dept = True
            continue

        # Staff / Governance roles (`university_admin`, `research_coordinator`,
        # `department_head`, `finance_staff`)
        if binding.scope_type == PermissionScope.INSTITUTION:
            inst_wide = True
        elif binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
            dept_ids.add(binding.scope_id)

    has_access = inst_wide or bool(dept_ids) or faculty_own or student_own
    return ResearchAccessScope(
        has_access=has_access,
        institution_wide=inst_wide,
        department_ids=frozenset(dept_ids),
        faculty_own_only=faculty_own,
        faculty_create_dept_ids=frozenset(faculty_depts),
        faculty_any_dept=faculty_any_dept,
        student_own_only=student_own,
    )


def has_staff_research_permission(
    identity: UserIdentity, permission: str, department_id: UUID
) -> bool:
    """True only when a non-faculty/non-student binding grants `permission` on `department_id`."""
    scope = resolve_research_access(identity, permission)
    return scope.covers_staff_department(department_id)


def project_visibility_clauses(identity: UserIdentity, scope: ResearchAccessScope) -> list[Any]:
    """SQL WHERE predicates enforcing institution, department, faculty, and student visibility."""
    clauses: list[Any] = []
    if scope.institution_wide:
        return clauses
    if scope.department_ids:
        clauses.append(ResearchProject.department_id.in_(scope.department_ids))
    if scope.faculty_own_only:
        is_team = exists(
            select(ResearchTeamMember.id).where(
                ResearchTeamMember.tenant_id == ResearchProject.tenant_id,
                ResearchTeamMember.project_id == ResearchProject.id,
                ResearchTeamMember.user_id == identity.user_id,
                ResearchTeamMember.is_active.is_(True),
            )
        )
        clauses.append(
            or_(
                ResearchProject.pi_user_id == identity.user_id,
                ResearchProject.created_by_user_id == identity.user_id,
                is_team,
            )
        )
    if scope.student_own_only:
        is_student_member = exists(
            select(ResearchTeamMember.id).where(
                ResearchTeamMember.tenant_id == ResearchProject.tenant_id,
                ResearchTeamMember.project_id == ResearchProject.id,
                ResearchTeamMember.user_id == identity.user_id,
                ResearchTeamMember.is_active.is_(True),
            )
        )
        clauses.append(
            and_(
                is_student_member,
                ResearchProject.confidentiality_level != "restricted",
            )
        )
    if not clauses:
        return [text("1 = 0")]
    return [or_(*clauses)]


async def allocate_research_code(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    counter_type: str,
    prefix: str,
) -> str:
    """Concurrency-safe per-tenant, per-year sequence code allocator."""
    year_key = str(datetime.now(UTC).year)
    seq = (
        await db.execute(
            text(
                "INSERT INTO research_counters (id, tenant_id, counter_type, period_key, last_seq) "
                "VALUES (gen_random_uuid(), :tid, :ctype, :pkey, 1) "
                "ON CONFLICT (tenant_id, counter_type, period_key) "
                "DO UPDATE SET last_seq = research_counters.last_seq + 1, updated_at = now() "
                "RETURNING last_seq"
            ),
            {"tid": tenant_id, "ctype": counter_type, "pkey": year_key},
        )
    ).scalar_one()
    return f"{prefix}-{year_key}-{seq:06d}"


def project_audit_snapshot(proj: ResearchProject) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_projects`."""
    return {
        "project_code": proj.project_code,
        "title": proj.title,
        "abstract": proj.abstract,
        "detailed_description": proj.detailed_description,
        "internal_notes": proj.internal_notes,
        "research_area": proj.research_area,
        "research_category": proj.research_category,
        "department_id": str(proj.department_id),
        "academic_program_id": (
            str(proj.academic_program_id) if proj.academic_program_id is not None else None
        ),
        "academic_term_id": (
            str(proj.academic_term_id) if proj.academic_term_id is not None else None
        ),
        "pi_user_id": str(proj.pi_user_id),
        "pi_membership_id": str(proj.pi_membership_id),
        "pi_employee_id": (str(proj.pi_employee_id) if proj.pi_employee_id is not None else None),
        "pi_faculty_profile_id": (
            str(proj.pi_faculty_profile_id) if proj.pi_faculty_profile_id is not None else None
        ),
        "start_date": proj.start_date.isoformat(),
        "planned_end_date": proj.planned_end_date.isoformat(),
        "actual_completion_date": (
            proj.actual_completion_date.isoformat()
            if proj.actual_completion_date is not None
            else None
        ),
        "status": proj.status,
        "confidentiality_level": proj.confidentiality_level,
        "status_reason": proj.status_reason,
    }


def team_member_audit_snapshot(member: ResearchTeamMember) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_team_members`."""
    return {
        "project_id": str(member.project_id),
        "participant_type": member.participant_type,
        "role_in_project": member.role_in_project,
        "user_id": str(member.user_id) if member.user_id is not None else None,
        "membership_id": (str(member.membership_id) if member.membership_id is not None else None),
        "employee_id": str(member.employee_id) if member.employee_id is not None else None,
        "faculty_profile_id": (
            str(member.faculty_profile_id) if member.faculty_profile_id is not None else None
        ),
        "student_id": str(member.student_id) if member.student_id is not None else None,
        "external_name": member.external_name,
        "external_email": member.external_email,
        "external_affiliation": member.external_affiliation,
        "external_orcid": member.external_orcid,
        "start_date": member.start_date.isoformat(),
        "end_date": member.end_date.isoformat() if member.end_date is not None else None,
        "is_active": member.is_active,
        "notes": member.notes,
    }


def proposal_audit_snapshot(prop: ResearchProposal) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_proposals`."""
    return {
        "proposal_code": prop.proposal_code,
        "project_id": str(prop.project_id) if prop.project_id is not None else None,
        "department_id": str(prop.department_id),
        "submitted_by_user_id": str(prop.submitted_by_user_id),
        "title": prop.title,
        "abstract": prop.abstract,
        "research_area": prop.research_area,
        "estimated_budget": money_str(prop.estimated_budget),
        "requested_funding_amount": money_str(prop.requested_funding_amount),
        "currency": prop.currency,
        "version_number": prop.version_number,
        "status": prop.status,
        "assigned_reviewer_user_id": (
            str(prop.assigned_reviewer_user_id)
            if prop.assigned_reviewer_user_id is not None
            else None
        ),
        "assigned_reviewer_membership_id": (
            str(prop.assigned_reviewer_membership_id)
            if prop.assigned_reviewer_membership_id is not None
            else None
        ),
        "review_decision": prop.review_decision,
        "decision_reason": prop.decision_reason,
        "applicant_feedback": prop.applicant_feedback,
        "internal_reviewer_notes": prop.internal_reviewer_notes,
        "decided_by_user_id": (
            str(prop.decided_by_user_id) if prop.decided_by_user_id is not None else None
        ),
    }


def award_audit_snapshot(award: ResearchFundingAward) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_funding_awards`."""
    return {
        "award_code": award.award_code,
        "project_id": str(award.project_id),
        "proposal_id": str(award.proposal_id) if award.proposal_id is not None else None,
        "department_id": str(award.department_id),
        "funding_source": award.funding_source,
        "funding_type": award.funding_type,
        "sponsor_name": award.sponsor_name,
        "award_reference_number": award.award_reference_number,
        "awarded_amount": money_str(award.awarded_amount),
        "currency": award.currency,
        "start_date": award.start_date.isoformat(),
        "end_date": award.end_date.isoformat(),
        "status": award.status,
        "finance_cost_center_code": award.finance_cost_center_code,
        "notes": award.notes,
    }


def allocation_audit_snapshot(alloc: ResearchFundingAllocation) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_funding_allocations`."""
    return {
        "award_id": str(alloc.award_id),
        "budget_head": alloc.budget_head,
        "description": alloc.description,
        "fiscal_year": alloc.fiscal_year,
        "allocated_amount": money_str(alloc.allocated_amount),
        "utilized_amount": money_str(alloc.utilized_amount),
        "currency": alloc.currency,
        "status": alloc.status,
    }


def milestone_audit_snapshot(mile: ResearchMilestone) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_milestones`."""
    return {
        "project_id": str(mile.project_id),
        "title": mile.title,
        "description": mile.description,
        "responsible_member_id": (
            str(mile.responsible_member_id) if mile.responsible_member_id is not None else None
        ),
        "planned_due_date": mile.planned_due_date.isoformat(),
        "actual_completion_date": (
            mile.actual_completion_date.isoformat()
            if mile.actual_completion_date is not None
            else None
        ),
        "status": mile.status,
        "submission_state": mile.submission_state,
        "deliverable_description": mile.deliverable_description,
        "evidence_reference_code": mile.evidence_reference_code,
        "evidence_summary": mile.evidence_summary,
        "review_feedback": mile.review_feedback,
        "submitted_by_user_id": (
            str(mile.submitted_by_user_id) if mile.submitted_by_user_id is not None else None
        ),
        "reviewed_by_user_id": (
            str(mile.reviewed_by_user_id) if mile.reviewed_by_user_id is not None else None
        ),
    }


def publication_audit_snapshot(pub: ResearchPublication) -> dict[str, Any]:
    """Canonical full-field JSONB audit snapshot for `research_publications`."""
    return {
        "output_code": pub.output_code,
        "project_id": str(pub.project_id) if pub.project_id is not None else None,
        "department_id": str(pub.department_id),
        "title": pub.title,
        "output_type": pub.output_type,
        "publication_date": (
            pub.publication_date.isoformat() if pub.publication_date is not None else None
        ),
        "publication_year": pub.publication_year,
        "doi": pub.doi,
        "external_identifier": pub.external_identifier,
        "venue_name": pub.venue_name,
        "publisher": pub.publisher,
        "volume_issue_pages": pub.volume_issue_pages,
        "public_summary": pub.public_summary,
        "is_public_metadata": pub.is_public_metadata,
        "internal_notes": pub.internal_notes,
        "verification_status": pub.verification_status,
        "verification_notes": pub.verification_notes,
        "verified_by_user_id": (
            str(pub.verified_by_user_id) if pub.verified_by_user_id is not None else None
        ),
    }


def add_research_audit_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    entity_type: str,
    entity_id: UUID,
    actor_user_id: UUID,
    action: str,
    previous_value: dict[str, Any] | None = None,
    new_value: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        ResearchAuditEvent(
            tenant_id=tenant_id,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_user_id=actor_user_id,
            action=action,
            previous_value_json=previous_value,
            new_value_json=new_value,
            reason=reason,
            correlation_id=correlation_id_ctx.get("-"),
        )
    )
