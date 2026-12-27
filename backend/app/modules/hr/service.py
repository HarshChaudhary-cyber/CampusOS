from datetime import UTC, date, datetime
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import resolve_institutional_scope_filter
from app.modules.access.models import (
    Department,
    InstitutionalMembership,
    MembershipRoleAssignment,
    Role,
)
from app.modules.auth.models import User
from app.modules.hr.eligibility import acquire_hr_roster_advisory_lock
from app.modules.hr.models import (
    Employee,
    EmployeeEmploymentHistory,
    FacultyProfile,
    HrAuditEvent,
)
from app.modules.hr.schemas import (
    DepartmentHeadcountItem,
    EligibleFacultyHrItem,
    EmployeeCreateRequest,
    EmployeeDepartmentTransferRequest,
    EmployeeDetailItem,
    EmployeeItem,
    EmployeeStatusTransitionRequest,
    EmployeeUpdateRequest,
    EmploymentHistoryItem,
    FacultyProfileCreateRequest,
    FacultyProfileItem,
    FacultyProfileSummary,
    FacultyProfileUpdateRequest,
    HrAuditEventItem,
    HrReportSummaryResponse,
    HrSortField,
    LinkableUserItem,
    MyHrProfileResponse,
)

_ALLOWED_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"active", "terminated"}),
    "active": frozenset({"on_leave", "suspended", "terminated"}),
    "on_leave": frozenset({"active", "suspended", "terminated"}),
    "suspended": frozenset({"active", "terminated"}),
    "terminated": frozenset(),
}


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


def _raise_hr_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = _extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="HR_CONCURRENCY_CONFLICT",
            title="Concurrent HR Modification",
            detail="A concurrent HR update conflicted with this request. Please retry.",
        ) from exc
    if "uq_employees_tenant_emp_number" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="HR_EMPLOYEE_NUMBER_EXISTS",
            title="Duplicate Employee Number",
            detail="An employee with this employee number already exists in this institution.",
        ) from exc
    if "uq_employees_tenant_user" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="HR_USER_ALREADY_LINKED",
            title="User Already Linked to Employee",
            detail="This university user account is already linked to another employee record.",
        ) from exc
    if "uq_employees_tenant_work_email" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="HR_WORK_EMAIL_EXISTS",
            title="Duplicate Work Email",
            detail="An employee with this work email already exists in this institution.",
        ) from exc
    if "uq_faculty_profiles_tenant_employee" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="HR_FACULTY_PROFILE_EXISTS",
            title="Faculty Profile Already Exists",
            detail="This employee already has a faculty profile.",
        ) from exc
    if "HR_INVALID_STATUS_TRANSITION" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="HR_INVALID_STATUS_TRANSITION",
            title="Invalid Employment Status Transition",
            detail=fallback_detail,
        ) from exc
    if (
        "HR_MEMBERSHIP_USER_MISMATCH" in msg
        or "HR_FACULTY_REQUIRES_FACULTY_EMPLOYEE" in msg
        or "HR_FACULTY_PARENT_NOT_ACTIVE" in msg
        or "HR_FACULTY_TEACHING_INELIGIBLE" in msg
        or "HR_STATUS_AUDIT_REQUIRED" in msg
        or constraint
        in {
            "ck_employees_dates",
            "ck_employees_end_date_lifecycle",
            "ck_fac_prof_teaching_requires_active",
        }
    ):
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="HR_INVARIANT_VIOLATION",
            title="HR Integrity Rule Violated",
            detail=fallback_detail,
        ) from exc
    if sqlstate == "23503":
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="HR_INVALID_REFERENCE",
            title="Invalid Institutional Reference",
            detail=fallback_detail,
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="HR_CONSTRAINT_CONFLICT",
        title="HR Constraint Conflict",
        detail=fallback_detail,
    ) from exc


async def _allocate_next_employee_number(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    year: int,
) -> str:
    period_key = str(year)
    seq = (
        await db.execute(
            text(
                "INSERT INTO hr_employee_number_counters (id, tenant_id, period_key, last_seq) "
                "VALUES (gen_random_uuid(), :tid, :pkey, 1) "
                "ON CONFLICT (tenant_id, period_key) DO UPDATE "
                "SET last_seq = hr_employee_number_counters.last_seq + 1, updated_at = now() "
                "RETURNING last_seq"
            ),
            {"tid": tenant_id, "pkey": period_key},
        )
    ).scalar_one()
    return f"EMP-{period_key}-{int(seq):06d}"


def _add_hr_audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID | None,
    entity_type: str,
    entity_id: UUID,
    action: str,
    previous_value: dict[str, object] | None = None,
    new_value: dict[str, object] | None = None,
    reason: str | None = None,
) -> None:
    corr = correlation_id_ctx.get()
    db.add(
        HrAuditEvent(
            tenant_id=tenant_id,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_user_id=actor_user_id,
            action=action,
            previous_value_json=previous_value,
            new_value_json=new_value,
            reason=reason,
            correlation_id=corr if corr != "-" else None,
        )
    )


class HrService:
    """Institutional Faculty & HR Management service anchored to CampusOS RBAC & RLS."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # -----------------------------------------------------------------------
    # Scope & Validation Helpers
    # -----------------------------------------------------------------------

    async def _require_scope(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        permission: str,
        department_id: UUID | None = None,
        resource_type: str = "employee",
        resource_id: UUID | None = None,
    ) -> tuple[bool, frozenset[UUID]]:
        scope = resolve_institutional_scope_filter(identity=identity, permission=permission)
        if not scope.has_access:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action=permission,
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id else None,
                reason="Missing HR institutional permission.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INSTITUTIONAL_ACCESS_DENIED",
                title="Institutional Access Denied",
                detail="You do not hold permission to access this HR resource.",
            )
        if (
            department_id is not None
            and not scope.institution_wide
            and department_id not in scope.department_ids
        ):
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action=permission,
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id else None,
                reason="Department scope excludes target employee or faculty profile.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="HR_DEPARTMENT_SCOPE_DENIED",
                title="Department Scope Denied",
                detail="You may only access HR records within your assigned department.",
            )
        return scope.institution_wide, scope.department_ids

    async def _validate_department(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        department_id: UUID,
    ) -> Department:
        dept = (
            await db.execute(
                select(Department).where(
                    Department.tenant_id == tenant_id,
                    Department.id == department_id,
                )
            )
        ).scalar_one_or_none()
        if dept is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="DEPARTMENT_NOT_FOUND",
                title="Department Not Found",
                detail="Referenced department was not found in this institution.",
            )
        if dept.status != "active":
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="DEPARTMENT_INACTIVE",
                title="Inactive Department",
                detail="Employees cannot be assigned to an inactive department.",
            )
        return dept

    async def _resolve_user_and_membership(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        user_id: UUID | None,
        membership_id: UUID | None,
    ) -> tuple[UUID | None, UUID | None]:
        if user_id is None and membership_id is None:
            return None, None

        if membership_id is not None:
            mem = (
                await db.execute(
                    select(InstitutionalMembership).where(
                        InstitutionalMembership.tenant_id == tenant_id,
                        InstitutionalMembership.id == membership_id,
                    )
                )
            ).scalar_one_or_none()
            if mem is None:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_MEMBERSHIP_NOT_FOUND",
                    title="Invalid Membership Reference",
                    detail="Institutional membership does not exist in this university.",
                )
            if mem.status not in ("active", "invited", "pending_approval"):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_MEMBERSHIP_INACTIVE",
                    title="Inactive Membership",
                    detail=f"Cannot link an employee to a '{mem.status}' membership.",
                )
            if user_id is not None and mem.user_id != user_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_MEMBERSHIP_USER_MISMATCH",
                    title="Identity Link Mismatch",
                    detail="Supplied user_id and membership_id refer to different accounts.",
                )
            user_id = mem.user_id

        assert user_id is not None
        user_obj = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user_obj is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="USER_NOT_FOUND",
                title="User Not Found",
                detail="Referenced global user account does not exist.",
            )
        if membership_id is None:
            mem_auto = (
                await db.execute(
                    select(InstitutionalMembership).where(
                        InstitutionalMembership.tenant_id == tenant_id,
                        InstitutionalMembership.user_id == user_id,
                        InstitutionalMembership.status.in_(
                            ("active", "invited", "pending_approval")
                        ),
                    )
                )
            ).scalar_one_or_none()
            if mem_auto is None:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_USER_NOT_MEMBER",
                    title="No Institutional Membership",
                    detail=(
                        "Global user must hold an active or pending institutional membership in "
                        "this university before linking an employee record."
                    ),
                )
            membership_id = mem_auto.id

        return user_id, membership_id

    async def _validate_manager(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        manager_id: UUID | None,
        self_employee_id: UUID | None = None,
    ) -> None:
        if manager_id is None:
            return
        if self_employee_id is not None and manager_id == self_employee_id:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="HR_SELF_MANAGER_INVALID",
                title="Invalid Reporting Manager",
                detail="An employee cannot be their own reporting manager.",
            )
        mgr = (
            await db.execute(
                select(Employee).where(
                    Employee.tenant_id == tenant_id,
                    Employee.id == manager_id,
                )
            )
        ).scalar_one_or_none()
        if mgr is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="HR_MANAGER_NOT_FOUND",
                title="Reporting Manager Not Found",
                detail="Reporting manager was not found in this institution.",
            )
        if mgr.employment_status == "terminated":
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="HR_MANAGER_TERMINATED",
                title="Terminated Reporting Manager",
                detail="Cannot assign a terminated employee as reporting manager.",
            )

    # -----------------------------------------------------------------------
    # Hydration Helpers
    # -----------------------------------------------------------------------

    async def _hydrate_employee_item(
        self, db: AsyncSession, emp: Employee
    ) -> tuple[EmployeeItem, FacultyProfileSummary | None]:
        dept = (
            await db.execute(
                select(Department.code, Department.name).where(
                    Department.tenant_id == emp.tenant_id,
                    Department.id == emp.department_id,
                )
            )
        ).one()
        mgr_name: str | None = None
        if emp.reporting_manager_employee_id is not None:
            mgr_name = (
                await db.execute(
                    select(Employee.full_name).where(
                        Employee.tenant_id == emp.tenant_id,
                        Employee.id == emp.reporting_manager_employee_id,
                    )
                )
            ).scalar_one_or_none()
        fp = (
            await db.execute(
                select(FacultyProfile).where(
                    FacultyProfile.tenant_id == emp.tenant_id,
                    FacultyProfile.employee_id == emp.id,
                )
            )
        ).scalar_one_or_none()
        fp_summary = (
            FacultyProfileSummary(
                id=fp.id,
                employee_id=fp.employee_id,
                department_id=fp.department_id,
                department_code=str(dept[0]),
                department_name=str(dept[1]),
                academic_rank=fp.academic_rank,  # type: ignore[arg-type]
                highest_qualification=fp.highest_qualification,
                specialization=fp.specialization,
                research_interests=fp.research_interests,
                professional_bio=fp.professional_bio,
                orcid_or_scholar_id=fp.orcid_or_scholar_id,
                faculty_joining_date=fp.faculty_joining_date,
                faculty_status=fp.faculty_status,  # type: ignore[arg-type]
                is_eligible_for_teaching=fp.is_eligible_for_teaching,
                created_at=fp.created_at,
                updated_at=fp.updated_at,
            )
            if fp is not None
            else None
        )
        item = EmployeeItem(
            id=emp.id,
            employee_number=emp.employee_number,
            user_id=emp.user_id,
            membership_id=emp.membership_id,
            department_id=emp.department_id,
            department_code=str(dept[0]),
            department_name=str(dept[1]),
            reporting_manager_employee_id=emp.reporting_manager_employee_id,
            reporting_manager_name=str(mgr_name) if mgr_name else None,
            full_name=emp.full_name,
            preferred_name=emp.preferred_name,
            employee_type=emp.employee_type,  # type: ignore[arg-type]
            employment_status=emp.employment_status,  # type: ignore[arg-type]
            employment_type=emp.employment_type,  # type: ignore[arg-type]
            designation=emp.designation,
            job_title=emp.job_title,
            work_email=emp.work_email,
            work_phone=emp.work_phone,
            office_location=emp.office_location,
            joining_date=emp.joining_date,
            employment_end_date=emp.employment_end_date,
            has_faculty_profile=fp is not None,
            faculty_status=fp.faculty_status if fp is not None else None,  # type: ignore[arg-type]
            created_at=emp.created_at,
            updated_at=emp.updated_at,
        )
        return item, fp_summary

    async def _build_employee_detail(self, db: AsyncSession, emp: Employee) -> EmployeeDetailItem:
        item, fp_summary = await self._hydrate_employee_item(db, emp)
        return EmployeeDetailItem(
            **item.model_dump(),
            notes=emp.notes,
            faculty_profile=fp_summary,
        )

    async def _build_faculty_item(self, db: AsyncSession, fp: FacultyProfile) -> FacultyProfileItem:
        row = (
            await db.execute(
                select(Employee, Department.code, Department.name)
                .join(
                    Department,
                    and_(
                        Department.tenant_id == Employee.tenant_id,
                        Department.id == fp.department_id,
                    ),
                )
                .where(
                    Employee.tenant_id == fp.tenant_id,
                    Employee.id == fp.employee_id,
                )
            )
        ).one()
        emp, dept_code, dept_name = row
        return FacultyProfileItem(
            id=fp.id,
            employee_id=fp.employee_id,
            department_id=fp.department_id,
            department_code=str(dept_code),
            department_name=str(dept_name),
            academic_rank=fp.academic_rank,  # type: ignore[arg-type]
            highest_qualification=fp.highest_qualification,
            specialization=fp.specialization,
            research_interests=fp.research_interests,
            professional_bio=fp.professional_bio,
            orcid_or_scholar_id=fp.orcid_or_scholar_id,
            faculty_joining_date=fp.faculty_joining_date,
            faculty_status=fp.faculty_status,  # type: ignore[arg-type]
            is_eligible_for_teaching=fp.is_eligible_for_teaching,
            created_at=fp.created_at,
            updated_at=fp.updated_at,
            employee_number=emp.employee_number,
            full_name=emp.full_name,
            preferred_name=emp.preferred_name,
            work_email=emp.work_email,
            user_id=emp.user_id,
            employment_status=emp.employment_status,  # type: ignore[arg-type]
            designation=emp.designation,
        )

    # -----------------------------------------------------------------------
    # Employee Directory, Profile & Lifecycle
    # -----------------------------------------------------------------------

    async def list_employees(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        q: str | None = None,
        department_id: UUID | None = None,
        employee_type: str | None = None,
        employment_status: str | None = None,
        employment_type: str | None = None,
        sort: HrSortField = "full_name_asc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[EmployeeItem], int]:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="hr.employee.view",
            department_id=department_id,
        )
        filters = [Employee.tenant_id == tenant_ctx.tenant_id]
        if not inst_wide:
            if not dept_ids:
                return [], 0
            filters.append(Employee.department_id.in_(dept_ids))
        if department_id is not None:
            filters.append(Employee.department_id == department_id)
        if employee_type is not None:
            filters.append(Employee.employee_type == employee_type)
        if employment_status is not None:
            filters.append(Employee.employment_status == employment_status)
        if employment_type is not None:
            filters.append(Employee.employment_type == employment_type)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(
                or_(
                    Employee.full_name.ilike(term),
                    Employee.employee_number.ilike(term),
                    Employee.designation.ilike(term),
                    Employee.job_title.ilike(term),
                    Employee.work_email.ilike(term),
                )
            )

        order_cols = (
            (Employee.employee_number.asc(), Employee.id.asc())
            if sort == "employee_number_asc"
            else (
                (Employee.joining_date.desc(), Employee.full_name.asc())
                if sort == "joining_date_desc"
                else (Employee.full_name.asc(), Employee.employee_number.asc())
            )
        )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = (await db.execute(select(func.count(Employee.id)).where(*filters))).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(Employee)
                        .where(*filters)
                        .order_by(*order_cols)
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [(await self._hydrate_employee_item(db, emp))[0] for emp in rows]
            return items, int(total)

    async def create_employee(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: EmployeeCreateRequest,
    ) -> EmployeeDetailItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="hr.employee.create",
            department_id=payload.department_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            if payload.user_id is not None or payload.faculty_profile is not None:
                await acquire_hr_roster_advisory_lock(
                    db, tenant_id=tenant_ctx.tenant_id, exclusive=True
                )
            dept = await self._validate_department(
                db, tenant_id=tenant_ctx.tenant_id, department_id=payload.department_id
            )
            uid, mid = await self._resolve_user_and_membership(
                db,
                tenant_id=tenant_ctx.tenant_id,
                user_id=payload.user_id,
                membership_id=payload.membership_id,
            )
            await self._validate_manager(
                db,
                tenant_id=tenant_ctx.tenant_id,
                manager_id=payload.reporting_manager_employee_id,
            )

            emp_number = payload.employee_number or await _allocate_next_employee_number(
                db, tenant_id=tenant_ctx.tenant_id, year=payload.joining_date.year
            )

            emp = Employee(
                tenant_id=tenant_ctx.tenant_id,
                employee_number=emp_number,
                user_id=uid,
                membership_id=mid,
                department_id=dept.id,
                reporting_manager_employee_id=payload.reporting_manager_employee_id,
                full_name=payload.full_name,
                preferred_name=payload.preferred_name,
                employee_type=payload.employee_type,
                employment_status=payload.employment_status,
                employment_type=payload.employment_type,
                designation=payload.designation,
                job_title=payload.job_title,
                work_email=payload.work_email,
                work_phone=payload.work_phone,
                office_location=payload.office_location,
                joining_date=payload.joining_date,
                notes=payload.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(emp)
                await db.flush()

                db.add(
                    EmployeeEmploymentHistory(
                        tenant_id=tenant_ctx.tenant_id,
                        employee_id=emp.id,
                        event_type="initial_appointment",
                        effective_date=payload.joining_date,
                        previous_values_json=None,
                        new_values_json={
                            "employee_number": emp.employee_number,
                            "department_id": str(emp.department_id),
                            "employee_type": emp.employee_type,
                            "employment_status": emp.employment_status,
                            "employment_type": emp.employment_type,
                            "designation": emp.designation,
                            "job_title": emp.job_title,
                        },
                        reason=payload.reason or "Initial institutional appointment",
                        actor_user_id=identity.user_id,
                    )
                )

                if payload.faculty_profile is not None:
                    fp_in = payload.faculty_profile
                    fp = FacultyProfile(
                        tenant_id=tenant_ctx.tenant_id,
                        employee_id=emp.id,
                        department_id=dept.id,
                        academic_rank=fp_in.academic_rank,
                        highest_qualification=fp_in.highest_qualification,
                        specialization=fp_in.specialization,
                        research_interests=fp_in.research_interests,
                        professional_bio=fp_in.professional_bio,
                        orcid_or_scholar_id=fp_in.orcid_or_scholar_id,
                        faculty_joining_date=fp_in.faculty_joining_date or payload.joining_date,
                        faculty_status=fp_in.faculty_status,
                        is_eligible_for_teaching=fp_in.is_eligible_for_teaching,
                        created_by_user_id=identity.user_id,
                        updated_by_user_id=identity.user_id,
                    )
                    db.add(fp)
                    await db.flush()
                    _add_hr_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="faculty_profile",
                        entity_id=fp.id,
                        action="faculty_profile_created",
                        new_value={
                            "employee_number": emp.employee_number,
                            "academic_rank": fp.academic_rank,
                            "faculty_status": fp.faculty_status,
                        },
                    )

                _add_hr_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="employee",
                    entity_id=emp.id,
                    action="employee_created",
                    new_value={
                        "employee_number": emp.employee_number,
                        "employee_type": emp.employee_type,
                        "employment_status": emp.employment_status,
                        "department_id": str(emp.department_id),
                    },
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_hr_conflict(exc, fallback_detail="Could not create employee record.")

            await db.refresh(emp)
            return await self._build_employee_detail(db, emp)

    async def get_employee(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        employee_id: UUID,
    ) -> EmployeeDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emp = (
                await db.execute(
                    select(Employee).where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == employee_id,
                    )
                )
            ).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_EMPLOYEE_NOT_FOUND",
                    title="Employee Not Found",
                    detail="Employee record was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.employee.view",
                department_id=emp.department_id,
                resource_id=emp.id,
            )
            return await self._build_employee_detail(db, emp)

    async def update_employee(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        employee_id: UUID,
        payload: EmployeeUpdateRequest,
    ) -> EmployeeDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emp = (
                await db.execute(
                    select(Employee)
                    .where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == employee_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_EMPLOYEE_NOT_FOUND",
                    title="Employee Not Found",
                    detail="Employee record was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.employee.manage",
                department_id=emp.department_id,
                resource_id=emp.id,
            )

            fields = payload.model_fields_set
            prev_snapshot: dict[str, object] = {}
            new_snapshot: dict[str, object] = {}
            event_type = "profile_update"

            if "user_id" in fields or "membership_id" in fields:
                new_uid = payload.user_id if "user_id" in fields else emp.user_id
                new_mid = payload.membership_id if "membership_id" in fields else None
                uid, mid = await self._resolve_user_and_membership(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    user_id=new_uid,
                    membership_id=new_mid,
                )
                if uid != emp.user_id or mid != emp.membership_id:
                    prev_snapshot["user_id"] = str(emp.user_id) if emp.user_id else None
                    new_snapshot["user_id"] = str(uid) if uid else None
                    emp.user_id = uid
                    emp.membership_id = mid

            if "reporting_manager_employee_id" in fields:
                await self._validate_manager(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    manager_id=payload.reporting_manager_employee_id,
                    self_employee_id=emp.id,
                )
                if payload.reporting_manager_employee_id != emp.reporting_manager_employee_id:
                    prev_snapshot["reporting_manager_employee_id"] = (
                        str(emp.reporting_manager_employee_id)
                        if emp.reporting_manager_employee_id
                        else None
                    )
                    new_snapshot["reporting_manager_employee_id"] = (
                        str(payload.reporting_manager_employee_id)
                        if payload.reporting_manager_employee_id
                        else None
                    )
                    emp.reporting_manager_employee_id = payload.reporting_manager_employee_id

            if (
                "designation" in fields
                and payload.designation is not None
                and payload.designation != emp.designation
            ):
                prev_snapshot["designation"] = emp.designation
                new_snapshot["designation"] = payload.designation
                emp.designation = payload.designation
                event_type = "designation_change"

            if (
                "job_title" in fields
                and payload.job_title is not None
                and payload.job_title != emp.job_title
            ):
                prev_snapshot["job_title"] = emp.job_title
                new_snapshot["job_title"] = payload.job_title
                emp.job_title = payload.job_title
                if event_type == "profile_update":
                    event_type = "designation_change"

            if (
                "employment_type" in fields
                and payload.employment_type is not None
                and payload.employment_type != emp.employment_type
            ):
                prev_snapshot["employment_type"] = emp.employment_type
                new_snapshot["employment_type"] = payload.employment_type
                emp.employment_type = payload.employment_type
                event_type = "employment_type_change"

            for attr in (
                "full_name",
                "preferred_name",
                "work_email",
                "work_phone",
                "office_location",
                "notes",
            ):
                if attr in fields:
                    val = getattr(payload, attr)
                    if attr == "full_name" and val is None:
                        continue
                    old_val = getattr(emp, attr)
                    if val != old_val:
                        if attr not in ("work_phone", "notes"):
                            prev_snapshot[attr] = old_val
                            new_snapshot[attr] = val
                        else:
                            prev_snapshot[attr] = "[updated]" if old_val else None
                            new_snapshot[attr] = "[updated]" if val else None
                        setattr(emp, attr, val)

            emp.updated_by_user_id = identity.user_id

            try:
                if new_snapshot:
                    db.add(
                        EmployeeEmploymentHistory(
                            tenant_id=tenant_ctx.tenant_id,
                            employee_id=emp.id,
                            event_type=event_type,
                            effective_date=datetime.now(UTC).date(),
                            previous_values_json=prev_snapshot,
                            new_values_json=new_snapshot,
                            reason=payload.reason or "Employee profile update",
                            actor_user_id=identity.user_id,
                        )
                    )
                    _add_hr_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="employee",
                        entity_id=emp.id,
                        action=event_type,
                        previous_value=prev_snapshot,
                        new_value=new_snapshot,
                        reason=payload.reason,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_hr_conflict(exc, fallback_detail="Could not update employee record.")

            await db.refresh(emp)
            return await self._build_employee_detail(db, emp)

    async def transition_employee_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        employee_id: UUID,
        payload: EmployeeStatusTransitionRequest,
    ) -> EmployeeDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emp = (
                await db.execute(
                    select(Employee)
                    .where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == employee_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_EMPLOYEE_NOT_FOUND",
                    title="Employee Not Found",
                    detail="Employee record was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.employee.status.manage",
                department_id=emp.department_id,
                resource_id=emp.id,
            )

            old_status = emp.employment_status
            target_status = payload.target_status
            if target_status == old_status:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="HR_STATUS_UNCHANGED",
                    title="Employment Status Unchanged",
                    detail=f"Employee is already in status '{old_status}'.",
                )
            allowed = _ALLOWED_STATUS_TRANSITIONS.get(old_status, frozenset())
            if target_status not in allowed:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="HR_INVALID_STATUS_TRANSITION",
                    title="Invalid Employment Status Transition",
                    detail=(
                        f"Cannot transition employment status from '{old_status}' to "
                        f"'{target_status}'."
                    ),
                )

            eff_date = payload.effective_date or datetime.now(UTC).date()
            if target_status == "terminated" and eff_date < emp.joining_date:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_INVALID_TERMINATION_DATE",
                    title="Invalid Effective Date",
                    detail="Termination effective_date cannot precede joining_date.",
                )

            emp.employment_status = target_status
            if target_status == "terminated":
                emp.employment_end_date = eff_date
            emp.updated_by_user_id = identity.user_id

            fp = (
                await db.execute(
                    select(FacultyProfile)
                    .where(
                        FacultyProfile.tenant_id == tenant_ctx.tenant_id,
                        FacultyProfile.employee_id == emp.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if fp is not None:
                prev_fp_status = fp.faculty_status
                prev_fp_eligible = fp.is_eligible_for_teaching
                if target_status in ("suspended", "terminated"):
                    next_fp_status = "retired" if fp.faculty_status == "retired" else "inactive"
                    if fp.faculty_status != next_fp_status or fp.is_eligible_for_teaching:
                        fp.faculty_status = next_fp_status
                        fp.is_eligible_for_teaching = False
                        fp.updated_by_user_id = identity.user_id
                elif target_status == "on_leave":
                    if fp.faculty_status == "active" or fp.is_eligible_for_teaching:
                        if fp.faculty_status == "active":
                            fp.faculty_status = "on_leave"
                        fp.is_eligible_for_teaching = False
                        fp.updated_by_user_id = identity.user_id
                elif target_status == "active" and old_status in ("on_leave", "suspended"):
                    # Only restore automatic leave/suspension sync if that sync was the latest
                    # faculty profile change and the profile was previously active. Intentionally
                    # inactive/retired profiles and manually disabled teaching eligibility are never
                    # silently re-enabled.
                    latest_ev = (
                        await db.execute(
                            select(HrAuditEvent)
                            .where(
                                HrAuditEvent.tenant_id == tenant_ctx.tenant_id,
                                HrAuditEvent.entity_type == "faculty_profile",
                                HrAuditEvent.entity_id == fp.id,
                            )
                            .order_by(HrAuditEvent.created_at.desc(), HrAuditEvent.id.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    expected_synced_state = "on_leave" if old_status == "on_leave" else "inactive"
                    if (
                        latest_ev is not None
                        and latest_ev.action == "faculty_status_synced"
                        and isinstance(latest_ev.previous_value_json, dict)
                        and latest_ev.previous_value_json.get("faculty_status") == "active"
                        and fp.faculty_status == expected_synced_state
                    ):
                        fp.faculty_status = "active"
                        fp.is_eligible_for_teaching = bool(
                            latest_ev.previous_value_json.get("is_eligible_for_teaching", False)
                        )
                        fp.updated_by_user_id = identity.user_id

                if (
                    fp.faculty_status != prev_fp_status
                    or fp.is_eligible_for_teaching != prev_fp_eligible
                ):
                    _add_hr_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="faculty_profile",
                        entity_id=fp.id,
                        action="faculty_status_synced",
                        previous_value={
                            "faculty_status": prev_fp_status,
                            "is_eligible_for_teaching": prev_fp_eligible,
                        },
                        new_value={
                            "faculty_status": fp.faculty_status,
                            "is_eligible_for_teaching": fp.is_eligible_for_teaching,
                        },
                        reason=payload.reason,
                    )

            hist_type = (
                "termination"
                if target_status == "terminated"
                else (
                    "suspension"
                    if target_status == "suspended"
                    else (
                        "leave_change"
                        if target_status == "on_leave" or old_status == "on_leave"
                        else (
                            "reactivation"
                            if old_status == "suspended" and target_status == "active"
                            else "status_change"
                        )
                    )
                )
            )

            try:
                db.add(
                    EmployeeEmploymentHistory(
                        tenant_id=tenant_ctx.tenant_id,
                        employee_id=emp.id,
                        event_type=hist_type,
                        effective_date=eff_date,
                        previous_values_json={"employment_status": old_status},
                        new_values_json={
                            "employment_status": target_status,
                            "employment_end_date": (
                                emp.employment_end_date.isoformat()
                                if emp.employment_end_date
                                else None
                            ),
                        },
                        reason=payload.reason,
                        actor_user_id=identity.user_id,
                    )
                )
                _add_hr_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="employee",
                    entity_id=emp.id,
                    action=f"employee_{hist_type}",
                    previous_value={"employment_status": old_status},
                    new_value={"employment_status": target_status},
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_hr_conflict(
                    exc, fallback_detail="Could not complete employment status transition."
                )

            await db.refresh(emp)
            if fp is not None:
                await db.refresh(fp)
            return await self._build_employee_detail(db, emp)

    async def transfer_department(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        employee_id: UUID,
        payload: EmployeeDepartmentTransferRequest,
    ) -> EmployeeDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emp = (
                await db.execute(
                    select(Employee)
                    .where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == employee_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_EMPLOYEE_NOT_FOUND",
                    title="Employee Not Found",
                    detail="Employee record was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.department.assignment.manage",
                department_id=emp.department_id,
                resource_id=emp.id,
            )
            if emp.employment_status == "terminated":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="HR_EMPLOYEE_TERMINATED",
                    title="Terminated Employee",
                    detail="Cannot transfer department for a terminated employee.",
                )
            new_dept = await self._validate_department(
                db, tenant_id=tenant_ctx.tenant_id, department_id=payload.department_id
            )
            if new_dept.id == emp.department_id and not payload.update_reporting_manager:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="HR_NO_DEPARTMENT_CHANGE",
                    title="No Department Change",
                    detail="Employee is already assigned to this department.",
                )

            old_dept_id = emp.department_id
            old_mgr = emp.reporting_manager_employee_id
            if payload.update_reporting_manager:
                await self._validate_manager(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    manager_id=payload.reporting_manager_employee_id,
                    self_employee_id=emp.id,
                )
                emp.reporting_manager_employee_id = payload.reporting_manager_employee_id

            emp.department_id = new_dept.id
            emp.updated_by_user_id = identity.user_id

            fp = (
                await db.execute(
                    select(FacultyProfile)
                    .where(
                        FacultyProfile.tenant_id == tenant_ctx.tenant_id,
                        FacultyProfile.employee_id == emp.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if fp is not None:
                fp.department_id = new_dept.id
                fp.updated_by_user_id = identity.user_id

            eff_date = payload.effective_date or datetime.now(UTC).date()
            prev_vals: dict[str, object] = {"department_id": str(old_dept_id)}
            new_vals: dict[str, object] = {"department_id": str(new_dept.id)}
            if payload.update_reporting_manager:
                prev_vals["reporting_manager_employee_id"] = str(old_mgr) if old_mgr else None
                new_vals["reporting_manager_employee_id"] = (
                    str(emp.reporting_manager_employee_id)
                    if emp.reporting_manager_employee_id
                    else None
                )

            try:
                db.add(
                    EmployeeEmploymentHistory(
                        tenant_id=tenant_ctx.tenant_id,
                        employee_id=emp.id,
                        event_type="department_transfer",
                        effective_date=eff_date,
                        previous_values_json=prev_vals,
                        new_values_json=new_vals,
                        reason=payload.reason,
                        actor_user_id=identity.user_id,
                    )
                )
                _add_hr_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="employee",
                    entity_id=emp.id,
                    action="department_transfer",
                    previous_value=prev_vals,
                    new_value=new_vals,
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_hr_conflict(exc, fallback_detail="Could not transfer department.")

            await db.refresh(emp)
            if fp is not None:
                await db.refresh(fp)
            return await self._build_employee_detail(db, emp)

    async def get_employee_history(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        employee_id: UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[EmploymentHistoryItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emp = (
                await db.execute(
                    select(Employee).where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == employee_id,
                    )
                )
            ).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_EMPLOYEE_NOT_FOUND",
                    title="Employee Not Found",
                    detail="Employee record was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.employee.history.view",
                department_id=emp.department_id,
                resource_id=emp.id,
            )
            return await self._list_history_rows(
                db, tenant_id=tenant_ctx.tenant_id, employee_id=emp.id, limit=limit, offset=offset
            )

    async def _list_history_rows(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        employee_id: UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[EmploymentHistoryItem], int]:
        total = (
            await db.execute(
                select(func.count(EmployeeEmploymentHistory.id)).where(
                    EmployeeEmploymentHistory.tenant_id == tenant_id,
                    EmployeeEmploymentHistory.employee_id == employee_id,
                )
            )
        ).scalar_one()
        rows = (
            await db.execute(
                select(EmployeeEmploymentHistory, User.full_name)
                .outerjoin(User, User.id == EmployeeEmploymentHistory.actor_user_id)
                .where(
                    EmployeeEmploymentHistory.tenant_id == tenant_id,
                    EmployeeEmploymentHistory.employee_id == employee_id,
                )
                .order_by(
                    EmployeeEmploymentHistory.effective_date.desc(),
                    EmployeeEmploymentHistory.created_at.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
        ).all()
        items = [
            EmploymentHistoryItem(
                id=h.id,
                employee_id=h.employee_id,
                event_type=h.event_type,  # type: ignore[arg-type]
                effective_date=h.effective_date,
                previous_values_json=h.previous_values_json,
                new_values_json=h.new_values_json,
                reason=h.reason,
                actor_user_id=h.actor_user_id,
                actor_name=str(actor_name) if actor_name else None,
                created_at=h.created_at,
            )
            for h, actor_name in rows
        ]
        return items, int(total)

    # -----------------------------------------------------------------------
    # Faculty Profiles
    # -----------------------------------------------------------------------

    async def list_faculty(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        q: str | None = None,
        department_id: UUID | None = None,
        faculty_status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FacultyProfileItem], int]:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="hr.faculty.view",
            department_id=department_id,
            resource_type="faculty_profile",
        )
        filters = [FacultyProfile.tenant_id == tenant_ctx.tenant_id]
        if not inst_wide:
            if not dept_ids:
                return [], 0
            filters.append(FacultyProfile.department_id.in_(dept_ids))
        if department_id is not None:
            filters.append(FacultyProfile.department_id == department_id)
        if faculty_status is not None:
            filters.append(FacultyProfile.faculty_status == faculty_status)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(
                or_(
                    Employee.full_name.ilike(term),
                    Employee.employee_number.ilike(term),
                    FacultyProfile.specialization.ilike(term),
                    FacultyProfile.highest_qualification.ilike(term),
                )
            )

        base_q = (
            select(FacultyProfile)
            .join(
                Employee,
                and_(
                    Employee.tenant_id == FacultyProfile.tenant_id,
                    Employee.id == FacultyProfile.employee_id,
                ),
            )
            .where(*filters)
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = (
                await db.execute(select(func.count()).select_from(base_q.subquery()))
            ).scalar_one()
            fps = (
                (
                    await db.execute(
                        base_q.order_by(Employee.full_name.asc()).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_faculty_item(db, fp) for fp in fps]
            return items, int(total)

    async def create_faculty_profile(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FacultyProfileCreateRequest,
    ) -> FacultyProfileItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            await acquire_hr_roster_advisory_lock(
                db, tenant_id=tenant_ctx.tenant_id, exclusive=True
            )
            emp = (
                await db.execute(
                    select(Employee)
                    .where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == payload.employee_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_EMPLOYEE_NOT_FOUND",
                    title="Employee Not Found",
                    detail="Referenced employee was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.faculty.manage",
                department_id=emp.department_id,
                resource_type="faculty_profile",
                resource_id=emp.id,
            )
            if emp.employee_type != "faculty":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_FACULTY_TYPE_REQUIRED",
                    title="Faculty Employee Type Required",
                    detail=(
                        "A faculty profile can only be created for an employee with type 'faculty'."
                    ),
                )
            if (
                payload.faculty_status == "active" or payload.is_eligible_for_teaching
            ) and emp.employment_status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_FACULTY_PARENT_NOT_ACTIVE",
                    title="Inactive Employee Status",
                    detail=(
                        f"Employee status is '{emp.employment_status}'; cannot activate faculty "
                        "profile or teaching eligibility."
                    ),
                )

            fp = FacultyProfile(
                tenant_id=tenant_ctx.tenant_id,
                employee_id=emp.id,
                department_id=emp.department_id,
                academic_rank=payload.academic_rank,
                highest_qualification=payload.highest_qualification,
                specialization=payload.specialization,
                research_interests=payload.research_interests,
                professional_bio=payload.professional_bio,
                orcid_or_scholar_id=payload.orcid_or_scholar_id,
                faculty_joining_date=payload.faculty_joining_date or emp.joining_date,
                faculty_status=payload.faculty_status,
                is_eligible_for_teaching=payload.is_eligible_for_teaching,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(fp)
                await db.flush()
                _add_hr_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="faculty_profile",
                    entity_id=fp.id,
                    action="faculty_profile_created",
                    new_value={
                        "employee_number": emp.employee_number,
                        "academic_rank": fp.academic_rank,
                        "faculty_status": fp.faculty_status,
                        "is_eligible_for_teaching": fp.is_eligible_for_teaching,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_hr_conflict(exc, fallback_detail="Could not create faculty profile.")
            await db.refresh(fp)
            return await self._build_faculty_item(db, fp)

    async def update_faculty_profile(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        profile_id: UUID,
        payload: FacultyProfileUpdateRequest,
    ) -> FacultyProfileItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            fp_meta = (
                await db.execute(
                    select(FacultyProfile.employee_id, FacultyProfile.department_id).where(
                        FacultyProfile.tenant_id == tenant_ctx.tenant_id,
                        FacultyProfile.id == profile_id,
                    )
                )
            ).one_or_none()
            if fp_meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="HR_FACULTY_PROFILE_NOT_FOUND",
                    title="Faculty Profile Not Found",
                    detail="Faculty profile was not found in this institution.",
                )
            emp_id_meta, dept_id_meta = fp_meta
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="hr.faculty.manage",
                department_id=dept_id_meta,
                resource_type="faculty_profile",
                resource_id=profile_id,
            )
            # Canonical lock order: employees (FOR SHARE) -> faculty_profiles (FOR UPDATE)
            emp = (
                await db.execute(
                    select(Employee)
                    .where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.id == emp_id_meta,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one()
            fp = (
                await db.execute(
                    select(FacultyProfile)
                    .where(
                        FacultyProfile.tenant_id == tenant_ctx.tenant_id,
                        FacultyProfile.id == profile_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            if fp.department_id != dept_id_meta:
                await self._require_scope(
                    identity=identity,
                    tenant_id=tenant_ctx.tenant_id,
                    permission="hr.faculty.manage",
                    department_id=fp.department_id,
                    resource_type="faculty_profile",
                    resource_id=fp.id,
                )

            fields = payload.model_fields_set
            target_fac_status = (
                payload.faculty_status
                if "faculty_status" in fields and payload.faculty_status is not None
                else fp.faculty_status
            )
            if (
                "is_eligible_for_teaching" in fields
                and payload.is_eligible_for_teaching is not None
            ):
                target_eligible = payload.is_eligible_for_teaching
            elif "faculty_status" in fields and target_fac_status != "active":
                target_eligible = False
            else:
                target_eligible = fp.is_eligible_for_teaching

            if (
                target_fac_status == "active" or target_eligible
            ) and emp.employment_status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_FACULTY_PARENT_NOT_ACTIVE",
                    title="Inactive Employee Status",
                    detail=(
                        f"Employee status is '{emp.employment_status}'; cannot activate faculty "
                        "profile or teaching eligibility."
                    ),
                )
            if target_eligible and target_fac_status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="HR_FACULTY_TEACHING_INELIGIBLE",
                    title="Invalid Teaching Eligibility",
                    detail="Teaching eligibility requires faculty_status to be 'active'.",
                )

            prev_vals: dict[str, object] = {}
            new_vals: dict[str, object] = {}
            for attr in (
                "academic_rank",
                "highest_qualification",
                "specialization",
                "research_interests",
                "professional_bio",
                "orcid_or_scholar_id",
                "faculty_joining_date",
                "faculty_status",
                "is_eligible_for_teaching",
            ):
                if attr not in fields:
                    continue
                val = getattr(payload, attr)
                if (
                    attr
                    in (
                        "academic_rank",
                        "faculty_joining_date",
                        "faculty_status",
                        "is_eligible_for_teaching",
                    )
                    and val is None
                ):
                    continue
                old_val = getattr(fp, attr)
                if val != old_val:
                    prev_vals[attr] = old_val.isoformat() if isinstance(old_val, date) else old_val
                    new_vals[attr] = val.isoformat() if isinstance(val, date) else val
                    setattr(fp, attr, val)

            if (
                "faculty_status" in fields
                and "is_eligible_for_teaching" not in fields
                and fp.faculty_status != "active"
                and fp.is_eligible_for_teaching
            ):
                prev_vals["is_eligible_for_teaching"] = fp.is_eligible_for_teaching
                new_vals["is_eligible_for_teaching"] = False
                fp.is_eligible_for_teaching = False

            fp.updated_by_user_id = identity.user_id
            try:
                if new_vals:
                    _add_hr_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="faculty_profile",
                        entity_id=fp.id,
                        action="faculty_profile_updated",
                        previous_value=prev_vals,
                        new_value=new_vals,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_hr_conflict(exc, fallback_detail="Could not update faculty profile.")
            await db.refresh(fp)
            return await self._build_faculty_item(db, fp)

    # -----------------------------------------------------------------------
    # Academic Eligibility, Linkable Users, Summary Report, Self Profile
    # -----------------------------------------------------------------------

    async def list_eligible_faculty(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        department_id: UUID | None = None,
    ) -> list[EligibleFacultyHrItem]:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="hr.faculty.view",
            department_id=department_id,
            resource_type="faculty_profile",
        )
        filters = [
            Employee.tenant_id == tenant_ctx.tenant_id,
            Employee.employee_type == "faculty",
            Employee.employment_status == "active",
            Employee.user_id.is_not(None),
            FacultyProfile.faculty_status == "active",
            FacultyProfile.is_eligible_for_teaching.is_(True),
            InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
            InstitutionalMembership.user_id == Employee.user_id,
            InstitutionalMembership.status == "active",
            MembershipRoleAssignment.tenant_id == tenant_ctx.tenant_id,
            MembershipRoleAssignment.membership_id == InstitutionalMembership.id,
            MembershipRoleAssignment.revoked_at.is_(None),
            Role.key == "faculty",
            User.status == "active",
        ]
        if not inst_wide:
            if not dept_ids:
                return []
            filters.append(FacultyProfile.department_id.in_(dept_ids))
        if department_id is not None:
            filters.append(FacultyProfile.department_id == department_id)

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            rows = (
                await db.execute(
                    select(
                        Employee.id,
                        Employee.employee_number,
                        User.id,
                        Employee.full_name,
                        Employee.work_email,
                        FacultyProfile.department_id,
                        Department.code,
                        Department.name,
                        FacultyProfile.academic_rank,
                        FacultyProfile.specialization,
                    )
                    .join(
                        FacultyProfile,
                        and_(
                            FacultyProfile.tenant_id == Employee.tenant_id,
                            FacultyProfile.employee_id == Employee.id,
                        ),
                    )
                    .join(
                        Department,
                        and_(
                            Department.tenant_id == FacultyProfile.tenant_id,
                            Department.id == FacultyProfile.department_id,
                        ),
                    )
                    .join(User, User.id == Employee.user_id)
                    .join(
                        InstitutionalMembership,
                        and_(
                            InstitutionalMembership.tenant_id == Employee.tenant_id,
                            InstitutionalMembership.user_id == Employee.user_id,
                        ),
                    )
                    .join(
                        MembershipRoleAssignment,
                        and_(
                            MembershipRoleAssignment.tenant_id == InstitutionalMembership.tenant_id,
                            MembershipRoleAssignment.membership_id == InstitutionalMembership.id,
                        ),
                    )
                    .join(Role, Role.id == MembershipRoleAssignment.role_id)
                    .where(*filters)
                    .order_by(Employee.full_name.asc())
                )
            ).all()
            seen_emp: set[UUID] = set()
            items: list[EligibleFacultyHrItem] = []
            for r in rows:
                if r[0] in seen_emp:
                    continue
                seen_emp.add(r[0])
                items.append(
                    EligibleFacultyHrItem(
                        employee_id=r[0],
                        employee_number=str(r[1]),
                        user_id=r[2],
                        full_name=str(r[3]),
                        work_email=str(r[4]) if r[4] else None,
                        department_id=r[5],
                        department_code=str(r[6]),
                        department_name=str(r[7]),
                        academic_rank=r[8],
                        specialization=str(r[9]) if r[9] else None,
                    )
                )
            return items

    async def list_linkable_users(
        self,
        *,
        tenant_ctx: TenantContext,
        q: str | None = None,
    ) -> list[LinkableUserItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters = [
                InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                InstitutionalMembership.status.in_(("active", "invited", "pending_approval")),
            ]
            if q and q.strip():
                term = f"%{q.strip()}%"
                filters.append(or_(User.full_name.ilike(term), User.email.ilike(term)))
            rows = (
                await db.execute(
                    select(
                        User.id,
                        InstitutionalMembership.id,
                        User.email,
                        User.full_name,
                        Employee.id,
                    )
                    .join(InstitutionalMembership, InstitutionalMembership.user_id == User.id)
                    .outerjoin(
                        Employee,
                        and_(
                            Employee.tenant_id == InstitutionalMembership.tenant_id,
                            Employee.user_id == User.id,
                        ),
                    )
                    .where(*filters)
                    .order_by(User.full_name.asc())
                    .limit(100)
                )
            ).all()

            mem_ids = [r[1] for r in rows]
            role_map: dict[UUID, list[str]] = {mid: [] for mid in mem_ids}
            if mem_ids:
                r_rows = (
                    await db.execute(
                        select(MembershipRoleAssignment.membership_id, Role.key)
                        .join(Role, Role.id == MembershipRoleAssignment.role_id)
                        .where(
                            MembershipRoleAssignment.tenant_id == tenant_ctx.tenant_id,
                            MembershipRoleAssignment.membership_id.in_(mem_ids),
                            MembershipRoleAssignment.revoked_at.is_(None),
                        )
                    )
                ).all()
                for mid, rk in r_rows:
                    role_map[mid].append(str(rk))

            return [
                LinkableUserItem(
                    user_id=r[0],
                    membership_id=r[1],
                    email=str(r[2]),
                    full_name=str(r[3]),
                    role_keys=sorted(set(role_map.get(r[1], []))),
                    already_linked_employee_id=r[4],
                )
                for r in rows
            ]

    async def get_summary_report(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
    ) -> HrReportSummaryResponse:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="hr.report.view",
        )
        filters = [Employee.tenant_id == tenant_ctx.tenant_id]
        if not inst_wide:
            if not dept_ids:
                return HrReportSummaryResponse(
                    total_employees=0,
                    active_employees=0,
                    on_leave_employees=0,
                    suspended_employees=0,
                    terminated_employees=0,
                    draft_employees=0,
                    active_faculty_profiles=0,
                    unlinked_staff_count=0,
                    department_breakdown=[],
                )
            filters.append(Employee.department_id.in_(dept_ids))

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emps = (await db.execute(select(Employee).where(*filters))).scalars().all()
            dept_rows = (
                await db.execute(
                    select(Department.id, Department.code, Department.name).where(
                        Department.tenant_id == tenant_ctx.tenant_id
                    )
                )
            ).all()
            dept_lookup = {r[0]: (str(r[1]), str(r[2])) for r in dept_rows}

            fac_filters = [
                FacultyProfile.tenant_id == tenant_ctx.tenant_id,
                FacultyProfile.faculty_status == "active",
            ]
            if not inst_wide:
                fac_filters.append(FacultyProfile.department_id.in_(dept_ids))
            active_fps = (
                (await db.execute(select(FacultyProfile).where(*fac_filters))).scalars().all()
            )

            dept_counts: dict[UUID, list[int]] = {}
            for emp in emps:
                bucket = dept_counts.setdefault(emp.department_id, [0, 0, 0])
                bucket[0] += 1
                if emp.employment_status == "active":
                    bucket[1] += 1
            for fp in active_fps:
                bucket = dept_counts.setdefault(fp.department_id, [0, 0, 0])
                bucket[2] += 1

            breakdown = [
                DepartmentHeadcountItem(
                    department_id=did,
                    department_code=dept_lookup.get(did, ("DEPT", "Department"))[0],
                    department_name=dept_lookup.get(did, ("DEPT", "Department"))[1],
                    total_employees=vals[0],
                    active_employees=vals[1],
                    active_faculty=vals[2],
                )
                for did, vals in sorted(
                    dept_counts.items(),
                    key=lambda kv: dept_lookup.get(kv[0], ("", ""))[0],
                )
            ]

            return HrReportSummaryResponse(
                total_employees=len(emps),
                active_employees=sum(1 for e in emps if e.employment_status == "active"),
                on_leave_employees=sum(1 for e in emps if e.employment_status == "on_leave"),
                suspended_employees=sum(1 for e in emps if e.employment_status == "suspended"),
                terminated_employees=sum(1 for e in emps if e.employment_status == "terminated"),
                draft_employees=sum(1 for e in emps if e.employment_status == "draft"),
                active_faculty_profiles=len(active_fps),
                unlinked_staff_count=sum(1 for e in emps if e.user_id is None),
                department_breakdown=breakdown,
            )

    async def list_audit_events(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        entity_type: str | None = None,
        limit: int = 80,
        offset: int = 0,
    ) -> tuple[list[HrAuditEventItem], int]:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="hr.employee.history.view",
        )
        filters = [HrAuditEvent.tenant_id == tenant_ctx.tenant_id]
        if entity_type is not None:
            filters.append(HrAuditEvent.entity_type == entity_type)
        if not inst_wide:
            if not dept_ids:
                return [], 0
            # Filter dept-scoped callers to audit events for employees in their departments
            emp_ids_q = select(Employee.id).where(
                Employee.tenant_id == tenant_ctx.tenant_id,
                Employee.department_id.in_(dept_ids),
            )
            fp_ids_q = select(FacultyProfile.id).where(
                FacultyProfile.tenant_id == tenant_ctx.tenant_id,
                FacultyProfile.department_id.in_(dept_ids),
            )
            filters.append(
                or_(
                    and_(
                        HrAuditEvent.entity_type == "employee",
                        HrAuditEvent.entity_id.in_(emp_ids_q),
                    ),
                    and_(
                        HrAuditEvent.entity_type == "faculty_profile",
                        HrAuditEvent.entity_id.in_(fp_ids_q),
                    ),
                )
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = (
                await db.execute(select(func.count(HrAuditEvent.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(HrAuditEvent)
                        .where(*filters)
                        .order_by(HrAuditEvent.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return (
                [
                    HrAuditEventItem(
                        id=r.id,
                        entity_type=r.entity_type,  # type: ignore[arg-type]
                        entity_id=r.entity_id,
                        actor_user_id=r.actor_user_id,
                        action=r.action,
                        previous_value_json=r.previous_value_json,
                        new_value_json=r.new_value_json,
                        reason=r.reason,
                        correlation_id=r.correlation_id,
                        created_at=r.created_at,
                    )
                    for r in rows
                ],
                int(total),
            )

    async def get_my_hr_profile(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
    ) -> MyHrProfileResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            emp = (
                await db.execute(
                    select(Employee).where(
                        Employee.tenant_id == tenant_ctx.tenant_id,
                        Employee.user_id == identity.user_id,
                    )
                )
            ).scalar_one_or_none()
            if emp is None:
                return MyHrProfileResponse(employee=None, history=[])
            detail = await self._build_employee_detail(db, emp)
            hist, _ = await self._list_history_rows(
                db, tenant_id=tenant_ctx.tenant_id, employee_id=emp.id, limit=50, offset=0
            )
            return MyHrProfileResponse(employee=detail, history=hist)
