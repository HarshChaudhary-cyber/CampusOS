"""Shared academic faculty eligibility validation anchored to RBAC and HR records."""

from uuid import UUID

from fastapi import status
from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.modules.access.models import InstitutionalMembership, MembershipRoleAssignment, Role
from app.modules.auth.models import User
from app.modules.hr.models import Employee, FacultyProfile

# Canonical advisory lock namespace for per-tenant HR roster creation vs legacy fallback
_HR_ROSTER_LOCK_NAMESPACE = 0x4852524F  # 'HRRO' in signed int32 range


async def acquire_hr_roster_advisory_lock(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    exclusive: bool,
) -> None:
    """
    Acquire a transaction-local PostgreSQL advisory lock scoped to `tenant_id`.

    Lock hierarchy (strict DAG):
      [Academic / Exam parent locks] -> pg_advisory_xact_lock[_shared](HRRO, tenant_id)
        -> employees -> faculty_profiles

    - HR onboarding (`create_employee` with user/faculty, `create_faculty_profile`) acquires the
      EXCLUSIVE lock so the tenant's transition from legacy compatibility mode
      (0 `faculty_profiles`) to an active HR roster serializes cleanly.
    - Academic faculty assignment checks acquire the SHARED lock only when no `Employee` row
      initially exists for `(tenant_id, faculty_user_id)`, then re-check `employees` and
      `faculty_profiles` so an in-flight first HR profile/employee creation cannot be bypassed.
    """
    fn = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await db.execute(
        text(f"SELECT {fn}(:ns, hashtext(CAST(:tid AS text)))"),
        {"ns": _HR_ROSTER_LOCK_NAMESPACE, "tid": str(tenant_id)},
    )


async def validate_eligible_faculty_user(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    faculty_user_id: UUID,
    department_id: UUID | None = None,
    course_id: UUID | None = None,
) -> User:
    """
    Verify that `faculty_user_id` is genuinely authorized to act as institutional faculty
    and hold PostgreSQL row-share (`FOR SHARE`) locks until the transaction commits:
      1. Active `User` + active `InstitutionalMembership` (`FOR SHARE`) in this tenant.
      2. Explicit unrevoked `Role.key == 'faculty'` assignment matching dept/course scope.
      3. HR integration (locked `FOR SHARE` on `employees` -> `faculty_profiles`):
         - If an HR `Employee` record exists for `(tenant_id, faculty_user_id)`, it MUST be
           `employee_type = 'faculty'`, `employment_status = 'active'`, and have an active
           `FacultyProfile` (`faculty_status = 'active'` and `is_eligible_for_teaching = True`).
         - If `Employee` is absent initially, acquire shared tenant HR roster advisory lock and
           re-check both `employees` (`FOR SHARE`) and `EXISTS(faculty_profiles)` so concurrent
           creation of the tenant's first HR roster or user employee record cannot race.
    """
    row = (
        await db.execute(
            select(User, InstitutionalMembership)
            .join(
                InstitutionalMembership,
                InstitutionalMembership.user_id == User.id,
            )
            .where(
                InstitutionalMembership.tenant_id == tenant_id,
                InstitutionalMembership.user_id == faculty_user_id,
                InstitutionalMembership.status == "active",
                User.status == "active",
            )
            .with_for_update(read=True, of=InstitutionalMembership)
        )
    ).one_or_none()
    if row is None:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_FACULTY_MEMBERSHIP",
            title="Invalid Faculty Assignment",
            detail=(
                "Assigned faculty member must have an active user account and active "
                "membership in this university."
            ),
        )
    user_obj, membership_obj = row

    bindings = (
        await db.execute(
            select(MembershipRoleAssignment.scope_type, MembershipRoleAssignment.scope_id)
            .join(Role, Role.id == MembershipRoleAssignment.role_id)
            .where(
                MembershipRoleAssignment.tenant_id == tenant_id,
                MembershipRoleAssignment.membership_id == membership_obj.id,
                MembershipRoleAssignment.revoked_at.is_(None),
                Role.key == "faculty",
            )
        )
    ).all()
    if not bindings:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="USER_NOT_FACULTY_ROLE",
            title="Faculty Role Required",
            detail=(
                "Active institutional membership alone is insufficient; assigned user must "
                "hold an active Faculty role binding."
            ),
        )

    if department_id is not None or course_id is not None:
        scope_matched = any(
            stype == "INSTITUTION"
            or (department_id is not None and stype == "DEPARTMENT" and sid == department_id)
            or (course_id is not None and stype == "COURSE" and sid == course_id)
            for stype, sid in bindings
        )
        if not scope_matched:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="FACULTY_SCOPE_MISMATCH",
                title="Faculty Department or Course Scope Mismatch",
                detail=(
                    "Assigned faculty member's scope does not authorize teaching in this "
                    "department or course."
                ),
            )

    emp = (
        await db.execute(
            select(Employee)
            .where(
                Employee.tenant_id == tenant_id,
                Employee.user_id == faculty_user_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if emp is None:
        # Serialize against concurrent first HR roster / employee creation in this tenant.
        await acquire_hr_roster_advisory_lock(db, tenant_id=tenant_id, exclusive=False)
        emp = (
            await db.execute(
                select(Employee)
                .where(
                    Employee.tenant_id == tenant_id,
                    Employee.user_id == faculty_user_id,
                )
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()

    if emp is not None:
        if emp.employee_type != "faculty":
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="HR_FACULTY_TYPE_REQUIRED",
                title="Non-Faculty Employee Record",
                detail=(
                    f"Employee '{emp.employee_number}' has type '{emp.employee_type}' and "
                    "cannot be assigned as academic faculty."
                ),
            )
        if emp.employment_status != "active":
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="HR_FACULTY_NOT_ACTIVE",
                title="Inactive HR Faculty Member",
                detail=(
                    f"Employee '{emp.employee_number}' has HR status '{emp.employment_status}' "
                    "and cannot be assigned while inactive, on leave, suspended, or terminated."
                ),
            )
        fp = (
            await db.execute(
                select(FacultyProfile)
                .where(
                    FacultyProfile.tenant_id == tenant_id,
                    FacultyProfile.employee_id == emp.id,
                )
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()
        if fp is None or fp.faculty_status != "active" or not fp.is_eligible_for_teaching:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="HR_FACULTY_INELIGIBLE",
                title="Faculty Profile Not Teaching-Eligible",
                detail=(
                    "Assigned faculty employee must hold an active, teaching-eligible HR faculty "
                    "profile."
                ),
            )
    else:
        hr_roster_active = (
            await db.execute(select(exists().where(FacultyProfile.tenant_id == tenant_id)))
        ).scalar_one()
        if hr_roster_active:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="HR_FACULTY_PROFILE_REQUIRED",
                title="Active HR Faculty Record Required",
                detail=(
                    "This institution maintains HR faculty records; assigned faculty member must "
                    "have an active HR employee and faculty profile."
                ),
            )

    return user_obj


async def get_ineligible_faculty_user_ids(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_ids: list[UUID],
) -> tuple[set[UUID], set[UUID] | None]:
    """
    Evaluate HR eligibility across a candidate list of `Role.key == 'faculty'` user IDs.

    Returns `(ineligible_user_ids, eligible_hr_user_ids_if_roster_active)`.
    When `eligible_hr_user_ids_if_roster_active` is non-None (the tenant has at least one
    `faculty_profiles` row), callers should restrict eligible faculty exclusively to that set.
    """
    if not user_ids:
        return set(), None

    hr_roster_active = (
        await db.execute(select(exists().where(FacultyProfile.tenant_id == tenant_id)))
    ).scalar_one()
    emp_rows = (
        await db.execute(
            select(
                Employee.user_id,
                Employee.employee_type,
                Employee.employment_status,
                FacultyProfile.faculty_status,
                FacultyProfile.is_eligible_for_teaching,
            )
            .outerjoin(
                FacultyProfile,
                (FacultyProfile.tenant_id == Employee.tenant_id)
                & (FacultyProfile.employee_id == Employee.id),
            )
            .where(
                Employee.tenant_id == tenant_id,
                Employee.user_id.in_(user_ids),
            )
        )
    ).all()

    ineligible: set[UUID] = set()
    eligible_hr: set[UUID] = set()
    for uid, emp_type, emp_status, fac_status, can_teach in emp_rows:
        if uid is None:
            continue
        if (
            emp_type == "faculty"
            and emp_status == "active"
            and fac_status == "active"
            and can_teach is True
        ):
            eligible_hr.add(uid)
        else:
            ineligible.add(uid)

    return ineligible, (eligible_hr if hr_roster_active else None)
