"""Shared academic faculty eligibility validation anchored to RBAC and HR records."""

from uuid import UUID

from fastapi import status
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.modules.access.models import InstitutionalMembership, MembershipRoleAssignment, Role
from app.modules.auth.models import User
from app.modules.hr.models import Employee, FacultyProfile


async def validate_eligible_faculty_user(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    faculty_user_id: UUID,
    department_id: UUID | None = None,
    course_id: UUID | None = None,
) -> User:
    """
    Verify that `faculty_user_id` is genuinely authorized to act as institutional faculty:
      1. Active `User` account + active `InstitutionalMembership` in this tenant.
      2. Explicit unrevoked `Role.key == 'faculty'` role assignment (never treating arbitrary
         membership such as student or registrar as faculty proof), matching department/course
         scope when applicable.
      3. HR integration:
         - If an HR `Employee` record exists for `(tenant_id, faculty_user_id)`, it MUST be
           `employee_type = 'faculty'`, `employment_status = 'active'`, and have an active
           `FacultyProfile` (`faculty_status = 'active'` and `is_eligible_for_teaching = True`).
         - If the tenant already maintains `faculty_profiles` in HR, users without an active HR
           faculty record are rejected fail-closed (`HR_FACULTY_PROFILE_REQUIRED`).
         - Tenants that have zero HR `faculty_profiles` preserve backward compatibility for
           legacy test fixtures while still enforcing `Role.key == 'faculty'`.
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
            select(Employee).where(
                Employee.tenant_id == tenant_id,
                Employee.user_id == faculty_user_id,
            )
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
                select(FacultyProfile).where(
                    FacultyProfile.tenant_id == tenant_id,
                    FacultyProfile.employee_id == emp.id,
                )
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
