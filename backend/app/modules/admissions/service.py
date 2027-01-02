from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicYear, Program
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import AuthzAuditEvent
from app.modules.admissions.models import (
    AdmissionCycle,
    AdmissionCycleProgram,
    Applicant,
    Application,
    ApplicationStatusHistory,
)
from app.modules.admissions.schemas import (
    AdmissionCycleCreateRequest,
    AdmissionCycleDetailItem,
    AdmissionCycleStatusRequest,
    AdmissionCycleSummaryItem,
    AdmissionCycleUpdateRequest,
    ApplicantCreateRequest,
    ApplicantDetailItem,
    ApplicantSummaryItem,
    ApplicantUpdateRequest,
    ApplicationCreateRequest,
    ApplicationDecisionRequest,
    ApplicationDetailItem,
    ApplicationReviewRequest,
    ApplicationStatusHistoryItem,
    ApplicationSummaryItem,
    ApplicationUpdateDraftRequest,
    ApplicationWithdrawRequest,
    CycleProgramInput,
    CycleProgramItem,
    FormSchemaDefinition,
    validate_submitted_form_data,
)
from app.modules.sis.models import Student

_ALLOWED_CYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"scheduled", "open", "archived"}),
    "scheduled": frozenset({"open", "closed", "archived"}),
    "open": frozenset({"closed"}),
    "closed": frozenset({"archived"}),
    "archived": frozenset(),
}

_CYCLE_AUDIT_ACTIONS: dict[str, str] = {
    "scheduled": "admissions.cycle.scheduled",
    "open": "admissions.cycle.opened",
    "closed": "admissions.cycle.closed",
    "archived": "admissions.cycle.archived",
}

_ALLOWED_APPLICATION_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"submitted", "withdrawn"}),
    "submitted": frozenset({"under_review", "withdrawn"}),
    "under_review": frozenset({"approved", "rejected", "withdrawn"}),
    "approved": frozenset({"withdrawn"}),
    "rejected": frozenset(),
    "withdrawn": frozenset(),
}


def _extract_constraint_name(exc: IntegrityError) -> str:
    cause = getattr(exc.orig, "__cause__", None)
    name = getattr(cause, "constraint_name", None) or getattr(exc.orig, "constraint_name", None)
    if isinstance(name, str) and name:
        return name
    return str(exc.orig or exc)


def _raise_admissions_conflict(exc: IntegrityError, *, fallback_detail: str) -> NoReturn:
    constraint = _extract_constraint_name(exc)
    if "uq_admission_cycles_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ADMISSION_CYCLE_CODE_EXISTS",
            title="Duplicate Admission Cycle Code",
            detail="Admission cycle code already exists in this university.",
        ) from exc
    if "uq_applicants_tenant_email" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="APPLICANT_EMAIL_EXISTS",
            title="Duplicate Applicant Email",
            detail="An applicant with this normalized email already exists in this university.",
        ) from exc
    if "uq_applications_cycle_applicant_program" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="DUPLICATE_APPLICATION",
            title="Duplicate Application",
            detail=(
                "An application already exists for this applicant, cycle, and program combination."
            ),
        ) from exc
    if "uq_applications_tenant_number" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="DUPLICATE_APPLICATION_NUMBER",
            title="Duplicate Application Number",
            detail="Generated application reference number collided; retry the request.",
        ) from exc
    if "uq_cycle_programs_tenant_cycle_program" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="CYCLE_PROGRAM_EXISTS",
            title="Duplicate Cycle Program",
            detail="Program is already configured on this admission cycle.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="ADMISSIONS_INTEGRITY_CONFLICT",
        title="Admissions Integrity Conflict",
        detail=fallback_detail,
    ) from exc


def _normalize_code(raw: str) -> str:
    cleaned = raw.strip().upper()
    if not cleaned:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_CODE",
            title="Invalid Code",
            detail="Code must not be empty.",
        )
    return cleaned


def _normalize_text(raw: str, *, field_name: str, min_len: int = 2) -> str:
    cleaned = " ".join(raw.split())
    if len(cleaned) < min_len:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_INPUT",
            title="Invalid Input",
            detail=f"{field_name} must contain at least {min_len} non-whitespace characters.",
        )
    return cleaned


def _audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    membership_id: UUID | None,
    action: str,
    outcome: str = "success",
    resource_type: str,
    resource_id: str | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        AuthzAuditEvent(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            target_user_id=None,
            membership_id=membership_id,
            action=action,
            outcome=outcome,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason[:255] if reason else None,
            correlation_id=correlation_id_ctx.get("-"),
        )
    )


async def _record_denied_action(
    db_manager: DatabaseManager,
    *,
    identity: UserIdentity,
    tenant_id: UUID,
    action: str,
    resource_type: str,
    resource_id: str | None,
    reason: str,
) -> None:
    async with db_manager.unscoped_session() as audit_db:
        await audit_db.execute(
            text("SELECT set_config('app.current_tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
        _audit(
            audit_db,
            tenant_id=tenant_id,
            actor_user_id=identity.user_id,
            membership_id=identity.membership_id,
            action=action,
            outcome="denied",
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
        )


def _current_calendar_date() -> date:
    """Return the server's institutional calendar date."""
    return date.today()


def _assert_within_application_window(
    *,
    application_open_date: date,
    application_close_date: date,
    today: date,
    operation: str,
) -> None:
    """
    Enforce inclusive institutional calendar-date window
    `[application_open_date, application_close_date]`.
    """
    if today < application_open_date:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="APPLICATION_WINDOW_NOT_OPEN",
            title="Application Window Not Yet Open",
            detail=(
                f"Cannot {operation} before application_open_date "
                f"({application_open_date.isoformat()})."
            ),
        )
    if today > application_close_date:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="APPLICATION_WINDOW_CLOSED",
            title="Application Window Closed",
            detail=(
                f"Cannot {operation} after application_close_date "
                f"({application_close_date.isoformat()})."
            ),
        )


class AdmissionsService:
    """
    Tenant-isolated Admissions domain service for Cycles, Applicants, and Applications.

    All database access runs inside transaction-local PostgreSQL RLS (`tenant_session`),
    enforces department/institution RBAC scope, validates cycle form schemas, enforces
    application lifecycles and maker-checker approvals, and writes append-only audit logs.
    """

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        today_provider: Callable[[], date] | None = None,
    ) -> None:
        self._db = db_manager
        self._today_provider = today_provider

    def _today(self) -> date:
        if self._today_provider is not None:
            return self._today_provider()
        return _current_calendar_date()

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    async def _assert_department_scope(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        permission: str,
        department_id: UUID,
        resource_type: str,
        resource_id: str | None,
    ) -> None:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(
                tenant_id=tenant_ctx.tenant_id,
                department_id=department_id,
            ),
        )
        if not decision.allowed:
            await _record_denied_action(
                self._db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                action="authz.denied",
                resource_type=resource_type,
                resource_id=resource_id,
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="AUTHORIZATION_DENIED",
                title="Access Denied",
                detail=decision.reason,
            )

    async def _validate_academic_year(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        academic_year_id: UUID | None,
    ) -> AcademicYear | None:
        if academic_year_id is None:
            return None
        year = (
            await db.execute(
                select(AcademicYear).where(
                    AcademicYear.tenant_id == tenant_id,
                    AcademicYear.id == academic_year_id,
                )
            )
        ).scalar_one_or_none()
        if year is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="ACADEMIC_YEAR_NOT_FOUND",
                title="Academic Year Not Found",
                detail="Referenced academic year does not exist in this university.",
            )
        if year.status == "archived":
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="ACADEMIC_YEAR_ARCHIVED",
                title="Archived Academic Year",
                detail="Cannot link an admission cycle to an archived academic year.",
            )
        return year

    async def _validate_programs_for_cycle(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        programs: list[CycleProgramInput],
    ) -> dict[UUID, Program]:
        if not programs:
            return {}
        prog_ids = [p.program_id for p in programs]
        rows = (
            (
                await db.execute(
                    select(Program).where(
                        Program.tenant_id == tenant_id,
                        Program.id.in_(prog_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        found = {p.id: p for p in rows}
        missing = [str(pid) for pid in prog_ids if pid not in found]
        if missing:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="PROGRAM_NOT_FOUND",
                title="Program Not Found",
                detail=f"Referenced program(s) not found in this university: {', '.join(missing)}.",
            )
        inactive = [p.code for p in rows if p.status != "active"]
        if inactive:
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="PROGRAM_NOT_ACTIVE",
                title="Program Not Active",
                detail=(
                    f"Only active programs may be configured on an admission cycle "
                    f"(non-active: {', '.join(sorted(inactive))})."
                ),
            )
        return found

    async def _load_cycle_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        cycle_id: UUID,
    ) -> AdmissionCycleDetailItem:
        row = (
            await db.execute(
                select(AdmissionCycle, AcademicYear.code, AcademicYear.name)
                .outerjoin(
                    AcademicYear,
                    (AcademicYear.tenant_id == AdmissionCycle.tenant_id)
                    & (AcademicYear.id == AdmissionCycle.academic_year_id),
                )
                .where(
                    AdmissionCycle.tenant_id == tenant_id,
                    AdmissionCycle.id == cycle_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="ADMISSION_CYCLE_NOT_FOUND",
                title="Admission Cycle Not Found",
                detail="Admission cycle not found in this university.",
            )
        cycle, year_code, year_name = row

        prog_rows = (
            await db.execute(
                select(AdmissionCycleProgram, Program)
                .join(
                    Program,
                    (Program.tenant_id == AdmissionCycleProgram.tenant_id)
                    & (Program.id == AdmissionCycleProgram.program_id),
                )
                .where(
                    AdmissionCycleProgram.tenant_id == tenant_id,
                    AdmissionCycleProgram.cycle_id == cycle.id,
                )
                .order_by(Program.code.asc())
            )
        ).all()

        programs = [
            CycleProgramItem(
                program_id=cp.program_id,
                program_code=prog.code,
                program_name=prog.name,
                department_id=prog.department_id,
                intake_capacity=cp.intake_capacity,
                is_active=cp.is_active,
            )
            for cp, prog in prog_rows
        ]
        return AdmissionCycleDetailItem(
            id=cycle.id,
            tenant_id=cycle.tenant_id,
            academic_year_id=cycle.academic_year_id,
            academic_year_code=year_code,
            academic_year_name=year_name,
            name=cycle.name,
            code=cycle.code,
            start_date=cycle.start_date,
            end_date=cycle.end_date,
            application_open_date=cycle.application_open_date,
            application_close_date=cycle.application_close_date,
            status=cycle.status,
            program_count=len(programs),
            description=cycle.description,
            admin_notes=cycle.admin_notes,
            form_schema=FormSchemaDefinition.model_validate(cycle.form_schema),
            programs=programs,
            opened_at=cycle.opened_at,
            closed_at=cycle.closed_at,
            archived_at=cycle.archived_at,
            created_at=cycle.created_at,
            updated_at=cycle.updated_at,
        )

    async def _load_application_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        application_id: UUID,
    ) -> tuple[ApplicationDetailItem, UUID]:
        row = (
            await db.execute(
                select(
                    Application,
                    AdmissionCycle.code,
                    AdmissionCycle.name,
                    Applicant.full_name,
                    Applicant.normalized_email,
                    Program.code,
                    Program.name,
                    Program.department_id,
                    Student.id,
                    Student.student_number,
                )
                .join(
                    AdmissionCycle,
                    (AdmissionCycle.tenant_id == Application.tenant_id)
                    & (AdmissionCycle.id == Application.cycle_id),
                )
                .join(
                    Applicant,
                    (Applicant.tenant_id == Application.tenant_id)
                    & (Applicant.id == Application.applicant_id),
                )
                .join(
                    Program,
                    (Program.tenant_id == Application.tenant_id)
                    & (Program.id == Application.program_id),
                )
                .outerjoin(
                    Student,
                    (Student.tenant_id == Application.tenant_id)
                    & (Student.admission_application_id == Application.id),
                )
                .where(
                    Application.tenant_id == tenant_id,
                    Application.id == application_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="APPLICATION_NOT_FOUND",
                title="Application Not Found",
                detail="Application not found in this university.",
            )
        (
            app_obj,
            cycle_code,
            cycle_name,
            applicant_name,
            applicant_email,
            program_code,
            program_name,
            department_id,
            converted_student_id,
            converted_student_number,
        ) = row

        history_rows = (
            (
                await db.execute(
                    select(ApplicationStatusHistory)
                    .where(
                        ApplicationStatusHistory.tenant_id == tenant_id,
                        ApplicationStatusHistory.application_id == app_obj.id,
                    )
                    .order_by(ApplicationStatusHistory.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

        detail = ApplicationDetailItem(
            id=app_obj.id,
            tenant_id=app_obj.tenant_id,
            application_number=app_obj.application_number,
            cycle_id=app_obj.cycle_id,
            cycle_code=cycle_code,
            cycle_name=cycle_name,
            applicant_id=app_obj.applicant_id,
            applicant_name=applicant_name,
            applicant_email=applicant_email,
            program_id=app_obj.program_id,
            program_code=program_code,
            program_name=program_name,
            department_id=department_id,
            status=app_obj.status,
            converted_student_id=converted_student_id,
            converted_student_number=converted_student_number,
            submitted_at=app_obj.submitted_at,
            reviewed_at=app_obj.reviewed_at,
            decision_at=app_obj.decision_at,
            withdrawn_at=app_obj.withdrawn_at,
            created_at=app_obj.created_at,
            updated_at=app_obj.updated_at,
            submitted_data=dict(app_obj.submitted_data),
            submitted_by_user_id=app_obj.submitted_by_user_id,
            reviewed_by_user_id=app_obj.reviewed_by_user_id,
            review_notes=app_obj.review_notes,
            decision_by_user_id=app_obj.decision_by_user_id,
            decision_notes=app_obj.decision_notes,
            withdrawn_by_user_id=app_obj.withdrawn_by_user_id,
            withdrawal_reason=app_obj.withdrawal_reason,
            created_by_user_id=app_obj.created_by_user_id,
            updated_by_user_id=app_obj.updated_by_user_id,
            status_history=[
                ApplicationStatusHistoryItem(
                    id=h.id,
                    from_status=h.from_status,
                    to_status=h.to_status,
                    changed_by_user_id=h.changed_by_user_id,
                    notes=h.notes,
                    correlation_id=h.correlation_id,
                    created_at=h.created_at,
                )
                for h in history_rows
            ],
        )
        return detail, department_id

    # ------------------------------------------------------------------
    # Admission Cycles
    # ------------------------------------------------------------------

    async def list_cycles(
        self,
        *,
        tenant_ctx: TenantContext,
        status_filter: str | None = None,
        academic_year_id: UUID | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[AdmissionCycleSummaryItem], int]:
        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(AdmissionCycle, AcademicYear.code, AcademicYear.name)
                .outerjoin(
                    AcademicYear,
                    (AcademicYear.tenant_id == AdmissionCycle.tenant_id)
                    & (AcademicYear.id == AdmissionCycle.academic_year_id),
                )
                .where(AdmissionCycle.tenant_id == tenant_ctx.tenant_id)
            )
            if status_filter:
                base = base.where(AdmissionCycle.status == status_filter)
            if academic_year_id is not None:
                base = base.where(AdmissionCycle.academic_year_id == academic_year_id)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(
                    AdmissionCycle.name.ilike(pattern) | AdmissionCycle.code.ilike(pattern)
                )

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base.order_by(AdmissionCycle.start_date.desc(), AdmissionCycle.code.asc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            cycle_ids = [c.id for c, _, _ in rows]
            prog_counts: dict[UUID, int] = {}
            if cycle_ids:
                cnt_rows = (
                    await db.execute(
                        select(
                            AdmissionCycleProgram.cycle_id,
                            func.count(AdmissionCycleProgram.id),
                        )
                        .where(
                            AdmissionCycleProgram.tenant_id == tenant_ctx.tenant_id,
                            AdmissionCycleProgram.cycle_id.in_(cycle_ids),
                        )
                        .group_by(AdmissionCycleProgram.cycle_id)
                    )
                ).all()
                prog_counts = {cid: int(cnt) for cid, cnt in cnt_rows}

            return [
                AdmissionCycleSummaryItem(
                    id=c.id,
                    tenant_id=c.tenant_id,
                    academic_year_id=c.academic_year_id,
                    academic_year_code=year_code,
                    academic_year_name=year_name,
                    name=c.name,
                    code=c.code,
                    start_date=c.start_date,
                    end_date=c.end_date,
                    application_open_date=c.application_open_date,
                    application_close_date=c.application_close_date,
                    status=c.status,
                    program_count=prog_counts.get(c.id, 0),
                    created_at=c.created_at,
                    updated_at=c.updated_at,
                )
                for c, year_code, year_name in rows
            ], int(total)

    async def get_cycle(
        self,
        *,
        tenant_ctx: TenantContext,
        cycle_id: UUID,
    ) -> AdmissionCycleDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            return await self._load_cycle_detail(
                db,
                tenant_id=tenant_ctx.tenant_id,
                cycle_id=cycle_id,
            )

    async def create_cycle(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: AdmissionCycleCreateRequest,
    ) -> AdmissionCycleDetailItem:
        code = _normalize_code(payload.code)
        name = _normalize_text(payload.name, field_name="name")
        async with self._db.tenant_session(tenant_ctx) as db:
            await self._validate_academic_year(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=payload.academic_year_id,
            )
            await self._validate_programs_for_cycle(
                db,
                tenant_id=tenant_ctx.tenant_id,
                programs=payload.programs,
            )

            cycle = AdmissionCycle(
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=payload.academic_year_id,
                name=name,
                code=code,
                description=payload.description.strip() if payload.description else None,
                admin_notes=payload.admin_notes.strip() if payload.admin_notes else None,
                start_date=payload.start_date,
                end_date=payload.end_date,
                application_open_date=payload.application_open_date,
                application_close_date=payload.application_close_date,
                status="draft",
                form_schema=payload.form_schema.model_dump(),
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(cycle)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_admissions_conflict(exc, fallback_detail="Failed to create admission cycle.")

            for prog_in in payload.programs:
                db.add(
                    AdmissionCycleProgram(
                        tenant_id=tenant_ctx.tenant_id,
                        cycle_id=cycle.id,
                        program_id=prog_in.program_id,
                        intake_capacity=prog_in.intake_capacity,
                        is_active=prog_in.is_active,
                        created_by_user_id=identity.user_id,
                    )
                )
            await db.flush()
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.cycle.created",
                resource_type="admission_cycle",
                resource_id=str(cycle.id),
                reason=f"Created draft admission cycle {code}",
            )
            return await self._load_cycle_detail(
                db,
                tenant_id=tenant_ctx.tenant_id,
                cycle_id=cycle.id,
            )

    async def update_cycle(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID,
        payload: AdmissionCycleUpdateRequest,
    ) -> AdmissionCycleDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            cycle = (
                await db.execute(
                    select(AdmissionCycle)
                    .where(
                        AdmissionCycle.tenant_id == tenant_ctx.tenant_id,
                        AdmissionCycle.id == cycle_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cycle is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ADMISSION_CYCLE_NOT_FOUND",
                    title="Admission Cycle Not Found",
                    detail="Admission cycle not found in this university.",
                )

            if cycle.status in ("closed", "archived"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ADMISSION_CYCLE_IMMUTABLE",
                    title="Admission Cycle Finalized",
                    detail=f"Cannot modify an admission cycle in '{cycle.status}' status.",
                )

            if cycle.status == "open":
                if (
                    "academic_year_id" in payload.model_fields_set
                    and payload.academic_year_id != cycle.academic_year_id
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="OPEN_CYCLE_FIELD_LOCKED",
                        title="Open Cycle Field Locked",
                        detail="Cannot change academic_year_id while cycle is open.",
                    )
                if payload.form_schema is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="OPEN_CYCLE_SCHEMA_LOCKED",
                        title="Open Cycle Form Schema Locked",
                        detail="Cannot modify form_schema after an admission cycle is open.",
                    )

            if "academic_year_id" in payload.model_fields_set:
                await self._validate_academic_year(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    academic_year_id=payload.academic_year_id,
                )
                cycle.academic_year_id = payload.academic_year_id

            if payload.name is not None:
                cycle.name = _normalize_text(payload.name, field_name="name")
            if "description" in payload.model_fields_set:
                cycle.description = payload.description.strip() if payload.description else None
            if "admin_notes" in payload.model_fields_set:
                cycle.admin_notes = payload.admin_notes.strip() if payload.admin_notes else None

            new_start = payload.start_date or cycle.start_date
            new_end = payload.end_date or cycle.end_date
            new_open = payload.application_open_date or cycle.application_open_date
            new_close = payload.application_close_date or cycle.application_close_date
            if new_start >= new_end:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="INVALID_CYCLE_DATES",
                    title="Invalid Cycle Dates",
                    detail="start_date must be strictly before end_date.",
                )
            if new_open > new_close:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="INVALID_APPLICATION_WINDOW",
                    title="Invalid Application Window",
                    detail="application_open_date must be on or before application_close_date.",
                )
            if new_open < new_start or new_close > new_end:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="APPLICATION_WINDOW_OUT_OF_RANGE",
                    title="Application Window Out Of Range",
                    detail=(
                        "application_open_date and application_close_date must fall within "
                        "[start_date, end_date]."
                    ),
                )
            cycle.start_date = new_start
            cycle.end_date = new_end
            cycle.application_open_date = new_open
            cycle.application_close_date = new_close
            if cycle.status == "open":
                _assert_within_application_window(
                    application_open_date=cycle.application_open_date,
                    application_close_date=cycle.application_close_date,
                    today=self._today(),
                    operation="keep an admission cycle open",
                )

            if payload.form_schema is not None:
                cycle.form_schema = payload.form_schema.model_dump()

            if payload.programs is not None:
                await self._validate_programs_for_cycle(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    programs=payload.programs,
                )
                existing_links = (
                    (
                        await db.execute(
                            select(AdmissionCycleProgram).where(
                                AdmissionCycleProgram.tenant_id == tenant_ctx.tenant_id,
                                AdmissionCycleProgram.cycle_id == cycle.id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                existing_map = {link.program_id: link for link in existing_links}
                desired_map = {item.program_id: item for item in payload.programs}

                removed_prog_ids = set(existing_map.keys()) - set(desired_map.keys())
                if removed_prog_ids:
                    in_use = (
                        await db.execute(
                            select(Application.program_id)
                            .where(
                                Application.tenant_id == tenant_ctx.tenant_id,
                                Application.cycle_id == cycle.id,
                                Application.program_id.in_(removed_prog_ids),
                            )
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if in_use is not None:
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="CYCLE_PROGRAM_IN_USE",
                            title="Cycle Program In Use",
                            detail=(
                                "Cannot remove a program that already has applications; "
                                "deactivate it instead."
                            ),
                        )
                    await db.execute(
                        delete(AdmissionCycleProgram).where(
                            AdmissionCycleProgram.tenant_id == tenant_ctx.tenant_id,
                            AdmissionCycleProgram.cycle_id == cycle.id,
                            AdmissionCycleProgram.program_id.in_(removed_prog_ids),
                        )
                    )

                for pid, prog_in in desired_map.items():
                    if pid in existing_map:
                        existing_map[pid].intake_capacity = prog_in.intake_capacity
                        existing_map[pid].is_active = prog_in.is_active
                    else:
                        db.add(
                            AdmissionCycleProgram(
                                tenant_id=tenant_ctx.tenant_id,
                                cycle_id=cycle.id,
                                program_id=pid,
                                intake_capacity=prog_in.intake_capacity,
                                is_active=prog_in.is_active,
                                created_by_user_id=identity.user_id,
                            )
                        )

            cycle.updated_by_user_id = identity.user_id
            await db.flush()
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.cycle.updated",
                resource_type="admission_cycle",
                resource_id=str(cycle.id),
                reason=f"Updated admission cycle {cycle.code}",
            )
            return await self._load_cycle_detail(
                db,
                tenant_id=tenant_ctx.tenant_id,
                cycle_id=cycle.id,
            )

    async def transition_cycle_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID,
        payload: AdmissionCycleStatusRequest,
    ) -> AdmissionCycleDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            cycle = (
                await db.execute(
                    select(AdmissionCycle)
                    .where(
                        AdmissionCycle.tenant_id == tenant_ctx.tenant_id,
                        AdmissionCycle.id == cycle_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cycle is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ADMISSION_CYCLE_NOT_FOUND",
                    title="Admission Cycle Not Found",
                    detail="Admission cycle not found in this university.",
                )

            if payload.status == cycle.status:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_CYCLE_TRANSITION",
                    title="Invalid Admission Cycle Transition",
                    detail=f"Admission cycle is already in '{cycle.status}' status.",
                )
            allowed = _ALLOWED_CYCLE_TRANSITIONS.get(cycle.status, frozenset())
            if payload.status not in allowed:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_CYCLE_TRANSITION",
                    title="Invalid Admission Cycle Transition",
                    detail=(
                        f"Cannot transition admission cycle from '{cycle.status}' "
                        f"to '{payload.status}'."
                    ),
                )

            if payload.status in ("scheduled", "open"):
                active_progs = (
                    await db.execute(
                        select(func.count(AdmissionCycleProgram.id))
                        .join(
                            Program,
                            (Program.tenant_id == AdmissionCycleProgram.tenant_id)
                            & (Program.id == AdmissionCycleProgram.program_id),
                        )
                        .where(
                            AdmissionCycleProgram.tenant_id == tenant_ctx.tenant_id,
                            AdmissionCycleProgram.cycle_id == cycle.id,
                            AdmissionCycleProgram.is_active.is_(True),
                            Program.status == "active",
                        )
                    )
                ).scalar_one()
                if int(active_progs) < 1:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="INCOMPLETE_ADMISSION_CYCLE",
                        title="Incomplete Admission Cycle",
                        detail=(
                            "Admission cycle must have at least one active supported program "
                            "before it can be scheduled or opened."
                        ),
                    )
            if payload.status == "open":
                _assert_within_application_window(
                    application_open_date=cycle.application_open_date,
                    application_close_date=cycle.application_close_date,
                    today=self._today(),
                    operation="open admission cycle",
                )

            now = datetime.now(UTC)
            previous_status = cycle.status
            cycle.status = payload.status
            if payload.status == "open" and cycle.opened_at is None:
                cycle.opened_at = now
            elif payload.status == "closed":
                cycle.closed_at = now
            elif payload.status == "archived":
                cycle.archived_at = now
            cycle.updated_by_user_id = identity.user_id

            await db.flush()
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action=_CYCLE_AUDIT_ACTIONS[payload.status],
                resource_type="admission_cycle",
                resource_id=str(cycle.id),
                reason=f"Cycle {cycle.code}: {previous_status} -> {payload.status}",
            )
            return await self._load_cycle_detail(
                db,
                tenant_id=tenant_ctx.tenant_id,
                cycle_id=cycle.id,
            )

    # ------------------------------------------------------------------
    # Applicants
    # ------------------------------------------------------------------

    async def list_applicants(
        self,
        *,
        tenant_ctx: TenantContext,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[ApplicantSummaryItem], int]:
        async with self._db.tenant_session(tenant_ctx) as db:
            base = select(Applicant).where(Applicant.tenant_id == tenant_ctx.tenant_id)
            if status_filter:
                base = base.where(Applicant.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(
                    Applicant.full_name.ilike(pattern) | Applicant.normalized_email.ilike(pattern)
                )

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        base.order_by(Applicant.created_at.desc()).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            # List endpoint deliberately omits sensitive contact/DOB/guardian attributes.
            return [
                ApplicantSummaryItem(
                    id=a.id,
                    tenant_id=a.tenant_id,
                    full_name=a.full_name,
                    normalized_email=a.normalized_email,
                    status=a.status,
                    created_at=a.created_at,
                    updated_at=a.updated_at,
                )
                for a in rows
            ], int(total)

    async def get_applicant(
        self,
        *,
        tenant_ctx: TenantContext,
        applicant_id: UUID,
    ) -> ApplicantDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            a = (
                await db.execute(
                    select(Applicant).where(
                        Applicant.tenant_id == tenant_ctx.tenant_id,
                        Applicant.id == applicant_id,
                    )
                )
            ).scalar_one_or_none()
            if a is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICANT_NOT_FOUND",
                    title="Applicant Not Found",
                    detail="Applicant not found in this university.",
                )
            return self._to_applicant_detail(a)

    async def create_applicant(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: ApplicantCreateRequest,
    ) -> ApplicantDetailItem:
        full_name = _normalize_text(payload.full_name, field_name="full_name")
        async with self._db.tenant_session(tenant_ctx) as db:
            applicant = Applicant(
                tenant_id=tenant_ctx.tenant_id,
                full_name=full_name,
                normalized_email=payload.email,
                phone_number=payload.phone_number,
                date_of_birth=payload.date_of_birth,
                contact_address=(
                    payload.contact_address.strip() if payload.contact_address else None
                ),
                city=payload.city.strip() if payload.city else None,
                state=payload.state.strip() if payload.state else None,
                country_code=payload.country_code,
                guardian_name=payload.guardian_name.strip() if payload.guardian_name else None,
                guardian_phone=payload.guardian_phone,
                status="active",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(applicant)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_admissions_conflict(
                    exc, fallback_detail="Failed to create applicant record."
                )

            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.applicant.created",
                resource_type="applicant",
                resource_id=str(applicant.id),
                reason="Created institutional applicant record",
            )
            return self._to_applicant_detail(applicant)

    async def update_applicant(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        applicant_id: UUID,
        payload: ApplicantUpdateRequest,
    ) -> ApplicantDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            applicant = (
                await db.execute(
                    select(Applicant)
                    .where(
                        Applicant.tenant_id == tenant_ctx.tenant_id,
                        Applicant.id == applicant_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if applicant is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICANT_NOT_FOUND",
                    title="Applicant Not Found",
                    detail="Applicant not found in this university.",
                )
            if applicant.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="APPLICANT_ARCHIVED",
                    title="Applicant Archived",
                    detail="Archived applicant records are read-only.",
                )

            changed_fields: list[str] = []
            if payload.full_name is not None:
                applicant.full_name = _normalize_text(payload.full_name, field_name="full_name")
                changed_fields.append("full_name")
            if payload.email is not None:
                applicant.normalized_email = payload.email
                changed_fields.append("email")
            for attr in (
                "phone_number",
                "date_of_birth",
                "contact_address",
                "city",
                "state",
                "country_code",
                "guardian_name",
                "guardian_phone",
            ):
                if attr in payload.model_fields_set:
                    val = getattr(payload, attr)
                    setattr(applicant, attr, val.strip() if isinstance(val, str) else val)
                    changed_fields.append(attr)
            if payload.status is not None:
                applicant.status = payload.status
                changed_fields.append("status")

            applicant.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_admissions_conflict(
                    exc, fallback_detail="Failed to update applicant record."
                )

            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.applicant.updated",
                resource_type="applicant",
                resource_id=str(applicant.id),
                reason=f"Updated applicant fields: {', '.join(changed_fields) or 'none'}",
            )
            return self._to_applicant_detail(applicant)

    @staticmethod
    def _to_applicant_detail(a: Applicant) -> ApplicantDetailItem:
        return ApplicantDetailItem(
            id=a.id,
            tenant_id=a.tenant_id,
            full_name=a.full_name,
            normalized_email=a.normalized_email,
            status=a.status,
            phone_number=a.phone_number,
            date_of_birth=a.date_of_birth,
            contact_address=a.contact_address,
            city=a.city,
            state=a.state,
            country_code=a.country_code,
            guardian_name=a.guardian_name,
            guardian_phone=a.guardian_phone,
            created_at=a.created_at,
            updated_at=a.updated_at,
        )

    # ------------------------------------------------------------------
    # Applications
    # ------------------------------------------------------------------

    async def list_applications(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID | None = None,
        program_id: UUID | None = None,
        applicant_id: UUID | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[ApplicationSummaryItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="admissions.application.view",
        )
        if not scope.has_access:
            return [], 0

        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(
                    Application,
                    AdmissionCycle.code,
                    AdmissionCycle.name,
                    Applicant.full_name,
                    Applicant.normalized_email,
                    Program.code,
                    Program.name,
                    Program.department_id,
                    Student.id,
                    Student.student_number,
                )
                .join(
                    AdmissionCycle,
                    (AdmissionCycle.tenant_id == Application.tenant_id)
                    & (AdmissionCycle.id == Application.cycle_id),
                )
                .join(
                    Applicant,
                    (Applicant.tenant_id == Application.tenant_id)
                    & (Applicant.id == Application.applicant_id),
                )
                .join(
                    Program,
                    (Program.tenant_id == Application.tenant_id)
                    & (Program.id == Application.program_id),
                )
                .outerjoin(
                    Student,
                    (Student.tenant_id == Application.tenant_id)
                    & (Student.admission_application_id == Application.id),
                )
                .where(Application.tenant_id == tenant_ctx.tenant_id)
            )
            if not scope.institution_wide:
                if not scope.department_ids:
                    return [], 0
                base = base.where(Program.department_id.in_(scope.department_ids))

            if cycle_id is not None:
                base = base.where(Application.cycle_id == cycle_id)
            if program_id is not None:
                base = base.where(Application.program_id == program_id)
            if applicant_id is not None:
                base = base.where(Application.applicant_id == applicant_id)
            if status_filter:
                base = base.where(Application.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(
                    Application.application_number.ilike(pattern)
                    | Applicant.full_name.ilike(pattern)
                )

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base.order_by(Application.created_at.desc()).limit(limit).offset(offset)
                )
            ).all()

            items = [
                ApplicationSummaryItem(
                    id=app_obj.id,
                    tenant_id=app_obj.tenant_id,
                    application_number=app_obj.application_number,
                    cycle_id=app_obj.cycle_id,
                    cycle_code=c_code,
                    cycle_name=c_name,
                    applicant_id=app_obj.applicant_id,
                    applicant_name=a_name,
                    applicant_email=a_email,
                    program_id=app_obj.program_id,
                    program_code=p_code,
                    program_name=p_name,
                    department_id=dept_id,
                    status=app_obj.status,
                    converted_student_id=student_id,
                    converted_student_number=student_number,
                    submitted_at=app_obj.submitted_at,
                    reviewed_at=app_obj.reviewed_at,
                    decision_at=app_obj.decision_at,
                    withdrawn_at=app_obj.withdrawn_at,
                    created_at=app_obj.created_at,
                    updated_at=app_obj.updated_at,
                )
                for (
                    app_obj,
                    c_code,
                    c_name,
                    a_name,
                    a_email,
                    p_code,
                    p_name,
                    dept_id,
                    student_id,
                    student_number,
                ) in rows
            ]
            return items, int(total)

    async def get_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        application_id: UUID,
    ) -> ApplicationDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            detail, dept_id = await self._load_application_detail(
                db,
                tenant_id=tenant_ctx.tenant_id,
                application_id=application_id,
            )
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.view",
                department_id=dept_id,
                resource_type="application",
                resource_id=str(application_id),
            )
            return detail

    async def create_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: ApplicationCreateRequest,
    ) -> ApplicationDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            program = (
                await db.execute(
                    select(Program).where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == payload.program_id,
                    )
                )
            ).scalar_one_or_none()
            if program is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PROGRAM_NOT_FOUND",
                    title="Program Not Found",
                    detail="Program not found in this university.",
                )
            dept_id = program.department_id
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.create",
                department_id=dept_id,
                resource_type="program",
                resource_id=str(payload.program_id),
            )

            # Lock parent cycle within the same transaction so close/window/program checks
            # and number allocation are atomic.
            cycle_row = (
                await db.execute(
                    select(AdmissionCycle)
                    .where(
                        AdmissionCycle.tenant_id == tenant_ctx.tenant_id,
                        AdmissionCycle.id == payload.cycle_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cycle_row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ADMISSION_CYCLE_NOT_FOUND",
                    title="Admission Cycle Not Found",
                    detail="Admission cycle not found in this university.",
                )

            current_dept_id = (
                await db.execute(
                    select(Program.department_id).where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == payload.program_id,
                    )
                )
            ).scalar_one_or_none()
            if current_dept_id is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PROGRAM_NOT_FOUND",
                    title="Program Not Found",
                    detail="Program not found in this university.",
                )
            if current_dept_id != dept_id:
                await self._assert_department_scope(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="admissions.application.create",
                    department_id=current_dept_id,
                    resource_type="program",
                    resource_id=str(payload.program_id),
                )

            if cycle_row.status != "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ADMISSION_CYCLE_NOT_OPEN",
                    title="Admission Cycle Not Open",
                    detail=f"Cannot create applications when cycle status is '{cycle_row.status}'.",
                )
            _assert_within_application_window(
                application_open_date=cycle_row.application_open_date,
                application_close_date=cycle_row.application_close_date,
                today=self._today(),
                operation="create applications",
            )

            applicant = (
                await db.execute(
                    select(Applicant).where(
                        Applicant.tenant_id == tenant_ctx.tenant_id,
                        Applicant.id == payload.applicant_id,
                    )
                )
            ).scalar_one_or_none()
            if applicant is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICANT_NOT_FOUND",
                    title="Applicant Not Found",
                    detail="Applicant not found in this university.",
                )
            if applicant.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="APPLICANT_NOT_ACTIVE",
                    title="Applicant Not Active",
                    detail=f"Cannot create application for '{applicant.status}' applicant.",
                )

            cycle_link = (
                await db.execute(
                    select(AdmissionCycleProgram).where(
                        AdmissionCycleProgram.tenant_id == tenant_ctx.tenant_id,
                        AdmissionCycleProgram.cycle_id == payload.cycle_id,
                        AdmissionCycleProgram.program_id == payload.program_id,
                    )
                )
            ).scalar_one_or_none()
            if cycle_link is None or not cycle_link.is_active:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="PROGRAM_NOT_IN_CYCLE",
                    title="Program Not Available in Cycle",
                    detail="Selected program is not active for this admission cycle.",
                )

            normalized_data, form_errors = validate_submitted_form_data(
                cycle_row.form_schema,
                payload.submitted_data,
                require_required=False,
            )
            if form_errors:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="APPLICATION_FORM_INVALID",
                    title="Application Form Validation Failed",
                    detail="; ".join(form_errors),
                )

            existing_app = (
                await db.execute(
                    select(Application.id).where(
                        Application.tenant_id == tenant_ctx.tenant_id,
                        Application.cycle_id == payload.cycle_id,
                        Application.applicant_id == payload.applicant_id,
                        Application.program_id == payload.program_id,
                    )
                )
            ).scalar_one_or_none()
            if existing_app is not None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="DUPLICATE_APPLICATION",
                    title="Duplicate Application",
                    detail=(
                        "An application already exists for this applicant, cycle, and program "
                        "combination."
                    ),
                )

            # Atomically mint sequential application number under held cycle row lock
            next_seq = (
                await db.execute(
                    update(AdmissionCycle)
                    .where(
                        AdmissionCycle.tenant_id == tenant_ctx.tenant_id,
                        AdmissionCycle.id == payload.cycle_id,
                        AdmissionCycle.status == "open",
                    )
                    .values(application_seq=AdmissionCycle.application_seq + 1)
                    .returning(AdmissionCycle.application_seq)
                )
            ).scalar_one_or_none()
            if next_seq is None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ADMISSION_CYCLE_NOT_OPEN",
                    title="Admission Cycle Not Open",
                    detail="Admission cycle is no longer open for applications.",
                )

            app_number = f"ADM-{cycle_row.code}-{int(next_seq):06d}"
            application = Application(
                tenant_id=tenant_ctx.tenant_id,
                cycle_id=payload.cycle_id,
                applicant_id=payload.applicant_id,
                program_id=payload.program_id,
                application_number=app_number,
                submitted_data=normalized_data,
                status="draft",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(application)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_admissions_conflict(
                    exc, fallback_detail="Failed to create admission application."
                )

            db.add(
                ApplicationStatusHistory(
                    tenant_id=tenant_ctx.tenant_id,
                    application_id=application.id,
                    from_status=None,
                    to_status="draft",
                    changed_by_user_id=identity.user_id,
                    notes="Draft application created",
                    correlation_id=correlation_id_ctx.get("-"),
                )
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.application.created",
                resource_type="application",
                resource_id=str(application.id),
                reason=f"Created draft application {app_number}",
            )
            detail, _ = await self._load_application_detail(
                db,
                tenant_id=tenant_ctx.tenant_id,
                application_id=application.id,
            )
            return detail

    async def _lock_application_with_dept(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        application_id: UUID,
    ) -> tuple[Application, AdmissionCycle, UUID]:
        row = (
            await db.execute(
                select(Application, AdmissionCycle, Program.department_id)
                .join(
                    AdmissionCycle,
                    (AdmissionCycle.tenant_id == Application.tenant_id)
                    & (AdmissionCycle.id == Application.cycle_id),
                )
                .join(
                    Program,
                    (Program.tenant_id == Application.tenant_id)
                    & (Program.id == Application.program_id),
                )
                .where(
                    Application.tenant_id == tenant_id,
                    Application.id == application_id,
                )
                .with_for_update(of=Application)
            )
        ).one_or_none()
        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="APPLICATION_NOT_FOUND",
                title="Application Not Found",
                detail="Application not found in this university.",
            )
        return row[0], row[1], row[2]

    async def update_application_draft(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        application_id: UUID,
        payload: ApplicationUpdateDraftRequest,
    ) -> ApplicationDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            pre_row = (
                await db.execute(
                    select(Application.cycle_id, Program.department_id)
                    .join(
                        Program,
                        (Program.tenant_id == Application.tenant_id)
                        & (Program.id == Application.program_id),
                    )
                    .where(
                        Application.tenant_id == tenant_ctx.tenant_id,
                        Application.id == application_id,
                    )
                )
            ).one_or_none()
            if pre_row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICATION_NOT_FOUND",
                    title="Application Not Found",
                    detail="Application not found in this university.",
                )
            pre_cycle_id, pre_dept_id = pre_row
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.create",
                department_id=pre_dept_id,
                resource_type="application",
                resource_id=str(application_id),
            )

            # Maintain hierarchical lock order within the same transaction: lock cycle
            # before locking application.
            await db.execute(
                select(AdmissionCycle)
                .where(
                    AdmissionCycle.tenant_id == tenant_ctx.tenant_id,
                    AdmissionCycle.id == pre_cycle_id,
                )
                .with_for_update()
            )
            app_obj, cycle, dept_id = await self._lock_application_with_dept(
                db, tenant_id=tenant_ctx.tenant_id, application_id=application_id
            )
            if dept_id != pre_dept_id:
                await self._assert_department_scope(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="admissions.application.create",
                    department_id=dept_id,
                    resource_type="application",
                    resource_id=str(application_id),
                )
            if app_obj.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="APPLICATION_NOT_EDITABLE",
                    title="Application Not Editable",
                    detail=f"Cannot edit application data in '{app_obj.status}' status.",
                )
            if cycle.status != "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ADMISSION_CYCLE_NOT_OPEN",
                    title="Admission Cycle Not Open",
                    detail=f"Cannot edit draft applications when cycle status is '{cycle.status}'.",
                )
            _assert_within_application_window(
                application_open_date=cycle.application_open_date,
                application_close_date=cycle.application_close_date,
                today=self._today(),
                operation="update draft applications",
            )

            normalized_data, form_errors = validate_submitted_form_data(
                cycle.form_schema,
                payload.submitted_data,
                require_required=False,
            )
            if form_errors:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="APPLICATION_FORM_INVALID",
                    title="Application Form Validation Failed",
                    detail="; ".join(form_errors),
                )

            app_obj.submitted_data = normalized_data
            app_obj.updated_by_user_id = identity.user_id
            await db.flush()
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.application.draft_updated",
                resource_type="application",
                resource_id=str(app_obj.id),
                reason=f"Updated draft application {app_obj.application_number}",
            )
            detail, _ = await self._load_application_detail(
                db, tenant_id=tenant_ctx.tenant_id, application_id=app_obj.id
            )
            return detail

    async def submit_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        application_id: UUID,
    ) -> ApplicationDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            pre_row = (
                await db.execute(
                    select(Application.cycle_id, Program.department_id)
                    .join(
                        Program,
                        (Program.tenant_id == Application.tenant_id)
                        & (Program.id == Application.program_id),
                    )
                    .where(
                        Application.tenant_id == tenant_ctx.tenant_id,
                        Application.id == application_id,
                    )
                )
            ).one_or_none()
            if pre_row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICATION_NOT_FOUND",
                    title="Application Not Found",
                    detail="Application not found in this university.",
                )
            pre_cycle_id, pre_dept_id = pre_row
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.create",
                department_id=pre_dept_id,
                resource_type="application",
                resource_id=str(application_id),
            )

            # Maintain hierarchical lock order within the same transaction: lock cycle
            # before locking application.
            await db.execute(
                select(AdmissionCycle)
                .where(
                    AdmissionCycle.tenant_id == tenant_ctx.tenant_id,
                    AdmissionCycle.id == pre_cycle_id,
                )
                .with_for_update()
            )
            app_obj, cycle, dept_id = await self._lock_application_with_dept(
                db, tenant_id=tenant_ctx.tenant_id, application_id=application_id
            )
            if dept_id != pre_dept_id:
                await self._assert_department_scope(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="admissions.application.create",
                    department_id=dept_id,
                    resource_type="application",
                    resource_id=str(application_id),
                )
            if "submitted" not in _ALLOWED_APPLICATION_TRANSITIONS[app_obj.status]:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_APPLICATION_TRANSITION",
                    title="Invalid Application Transition",
                    detail=f"Cannot submit application from '{app_obj.status}' status.",
                )
            if cycle.status != "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ADMISSION_CYCLE_NOT_OPEN",
                    title="Admission Cycle Not Open",
                    detail=f"Cannot submit application when cycle status is '{cycle.status}'.",
                )
            _assert_within_application_window(
                application_open_date=cycle.application_open_date,
                application_close_date=cycle.application_close_date,
                today=self._today(),
                operation="submit applications",
            )

            normalized_data, form_errors = validate_submitted_form_data(
                cycle.form_schema,
                app_obj.submitted_data,
                require_required=True,
            )
            if form_errors:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="APPLICATION_FORM_INVALID",
                    title="Application Form Incomplete or Invalid",
                    detail="; ".join(form_errors),
                )

            prev = app_obj.status
            app_obj.submitted_data = normalized_data
            app_obj.status = "submitted"
            app_obj.submitted_at = datetime.now(UTC)
            app_obj.submitted_by_user_id = identity.user_id
            app_obj.updated_by_user_id = identity.user_id

            db.add(
                ApplicationStatusHistory(
                    tenant_id=tenant_ctx.tenant_id,
                    application_id=app_obj.id,
                    from_status=prev,
                    to_status="submitted",
                    changed_by_user_id=identity.user_id,
                    notes="Application submitted",
                    correlation_id=correlation_id_ctx.get("-"),
                )
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.application.submitted",
                resource_type="application",
                resource_id=str(app_obj.id),
                reason=f"Submitted application {app_obj.application_number}",
            )
            await db.flush()
            detail, _ = await self._load_application_detail(
                db, tenant_id=tenant_ctx.tenant_id, application_id=app_obj.id
            )
            return detail

    async def review_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        application_id: UUID,
        payload: ApplicationReviewRequest,
    ) -> ApplicationDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            app_obj, _, dept_id = await self._lock_application_with_dept(
                db, tenant_id=tenant_ctx.tenant_id, application_id=application_id
            )
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.review",
                department_id=dept_id,
                resource_type="application",
                resource_id=str(application_id),
            )
            if "under_review" not in _ALLOWED_APPLICATION_TRANSITIONS[app_obj.status]:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_APPLICATION_TRANSITION",
                    title="Invalid Application Transition",
                    detail=(f"Cannot move application into review from '{app_obj.status}' status."),
                )

            prev = app_obj.status
            notes = payload.notes.strip() if payload.notes else None
            app_obj.status = "under_review"
            app_obj.reviewed_at = datetime.now(UTC)
            app_obj.reviewed_by_user_id = identity.user_id
            app_obj.review_notes = notes
            app_obj.updated_by_user_id = identity.user_id

            db.add(
                ApplicationStatusHistory(
                    tenant_id=tenant_ctx.tenant_id,
                    application_id=app_obj.id,
                    from_status=prev,
                    to_status="under_review",
                    changed_by_user_id=identity.user_id,
                    notes=notes or "Application moved to review",
                    correlation_id=correlation_id_ctx.get("-"),
                )
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.application.reviewed",
                resource_type="application",
                resource_id=str(app_obj.id),
                reason=f"Application {app_obj.application_number} moved to under_review",
            )
            await db.flush()
            detail, _ = await self._load_application_detail(
                db, tenant_id=tenant_ctx.tenant_id, application_id=app_obj.id
            )
            return detail

    async def decide_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        application_id: UUID,
        payload: ApplicationDecisionRequest,
        session: AsyncSession | None = None,
    ) -> ApplicationDetailItem:
        cm = nullcontext(session) if session is not None else self._db.tenant_session(tenant_ctx)
        async with cm as db:
            app_obj, _, dept_id = await self._lock_application_with_dept(
                db, tenant_id=tenant_ctx.tenant_id, application_id=application_id
            )
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.decide",
                department_id=dept_id,
                resource_type="application",
                resource_id=str(application_id),
            )
            if payload.decision not in _ALLOWED_APPLICATION_TRANSITIONS[app_obj.status]:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_APPLICATION_TRANSITION",
                    title="Invalid Application Transition",
                    detail=(
                        f"Cannot record '{payload.decision}' decision when application status "
                        f"is '{app_obj.status}'."
                    ),
                )
            if payload.decision == "approved" and identity.user_id in (
                app_obj.created_by_user_id,
                app_obj.submitted_by_user_id,
            ):
                await _record_denied_action(
                    self._db,
                    identity=identity,
                    tenant_id=tenant_ctx.tenant_id,
                    action="admissions.application.approve_self_denied",
                    resource_type="application",
                    resource_id=str(app_obj.id),
                    reason="Maker-checker violation: actor created or submitted this application.",
                )
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="MAKER_CHECKER_VIOLATION",
                    title="Maker-Checker Violation",
                    detail="Users cannot approve applications they created or submitted.",
                )

            prev = app_obj.status
            notes = payload.notes.strip() if payload.notes else None
            app_obj.status = payload.decision
            app_obj.decision_at = datetime.now(UTC)
            app_obj.decision_by_user_id = identity.user_id
            app_obj.decision_notes = notes
            app_obj.updated_by_user_id = identity.user_id

            db.add(
                ApplicationStatusHistory(
                    tenant_id=tenant_ctx.tenant_id,
                    application_id=app_obj.id,
                    from_status=prev,
                    to_status=payload.decision,
                    changed_by_user_id=identity.user_id,
                    notes=notes or f"Application {payload.decision}",
                    correlation_id=correlation_id_ctx.get("-"),
                )
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action=f"admissions.application.{payload.decision}",
                resource_type="application",
                resource_id=str(app_obj.id),
                reason=f"Application {app_obj.application_number}: {prev} -> {payload.decision}",
            )
            await db.flush()
            detail, _ = await self._load_application_detail(
                db, tenant_id=tenant_ctx.tenant_id, application_id=app_obj.id
            )
            return detail

    async def withdraw_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        application_id: UUID,
        payload: ApplicationWithdrawRequest,
    ) -> ApplicationDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            app_obj, _, dept_id = await self._lock_application_with_dept(
                db, tenant_id=tenant_ctx.tenant_id, application_id=application_id
            )
            await self._assert_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="admissions.application.create",
                department_id=dept_id,
                resource_type="application",
                resource_id=str(application_id),
            )
            converted_student = (
                await db.execute(
                    select(Student.student_number).where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.admission_application_id == app_obj.id,
                    )
                )
            ).scalar_one_or_none()
            if converted_student is not None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="APPLICATION_ALREADY_CONVERTED",
                    title="Application Already Converted",
                    detail=(
                        f"Cannot withdraw application {app_obj.application_number} because it has "
                        f"already been converted to student {converted_student}."
                    ),
                )
            if "withdrawn" not in _ALLOWED_APPLICATION_TRANSITIONS[app_obj.status]:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_APPLICATION_TRANSITION",
                    title="Invalid Application Transition",
                    detail=f"Cannot withdraw application from '{app_obj.status}' status.",
                )

            prev = app_obj.status
            reason = _normalize_text(payload.reason, field_name="reason", min_len=3)
            app_obj.status = "withdrawn"
            app_obj.withdrawn_at = datetime.now(UTC)
            app_obj.withdrawn_by_user_id = identity.user_id
            app_obj.withdrawal_reason = reason
            app_obj.updated_by_user_id = identity.user_id

            db.add(
                ApplicationStatusHistory(
                    tenant_id=tenant_ctx.tenant_id,
                    application_id=app_obj.id,
                    from_status=prev,
                    to_status="withdrawn",
                    changed_by_user_id=identity.user_id,
                    notes=reason,
                    correlation_id=correlation_id_ctx.get("-"),
                )
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="admissions.application.withdrawn",
                resource_type="application",
                resource_id=str(app_obj.id),
                reason=f"Withdrew application {app_obj.application_number}",
            )
            await db.flush()
            detail, _ = await self._load_application_detail(
                db, tenant_id=tenant_ctx.tenant_id, application_id=app_obj.id
            )
            return detail
