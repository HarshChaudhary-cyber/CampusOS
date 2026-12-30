"""Research Projects, Team Membership & Reference Lookup service (`CAMPUSOS-021`)."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import RoleKey, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicTerm, Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.models import (
    Department,
    InstitutionalMembership,
    MembershipRoleAssignment,
    Role,
)
from app.modules.auth.models import User
from app.modules.hr.models import Employee, FacultyProfile
from app.modules.research.helpers import (
    add_research_audit_event,
    allocate_research_code,
    has_staff_research_permission,
    project_visibility_clauses,
    raise_research_conflict,
    resolve_research_access,
)
from app.modules.research.models import (
    ResearchProject,
    ResearchProjectStatusHistory,
    ResearchTeamMember,
)
from app.modules.research.schemas import (
    ProjectCreateRequest,
    ProjectDetailResponse,
    ProjectItem,
    ProjectListResponse,
    ProjectStatusHistoryItem,
    ProjectStatusTransitionRequest,
    ProjectTeamMemberCreateRequest,
    ProjectTeamMemberItem,
    ProjectTeamMemberUpdateRequest,
    ProjectUpdateRequest,
    ResearchAcademicOptionsResponse,
    ResearchDepartmentOption,
    ResearchParticipantCandidateItem,
    ResearchProgramOption,
    ResearchTermOption,
)
from app.modules.sis.models import Student

_ALLOWED_PROJECT_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"submitted", "cancelled"}),
    "submitted": frozenset({"under_review", "approved", "rejected", "cancelled"}),
    "under_review": frozenset({"approved", "rejected", "cancelled"}),
    "approved": frozenset({"active", "suspended", "cancelled"}),
    "active": frozenset({"suspended", "completed", "cancelled"}),
    "suspended": frozenset({"active", "cancelled"}),
    "completed": frozenset(),
    "rejected": frozenset(),
    "cancelled": frozenset(),
}


class ResearchProjectsService:
    """Service layer for Research projects, lifecycle transitions, and team members."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    async def _deny(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        action: str,
        resource_type: str,
        resource_id: str | None,
        reason: str,
    ) -> None:
        await record_authz_denial(
            self._db_manager,
            actor_user_id=identity.user_id,
            tenant_id=tenant_id,
            membership_id=identity.membership_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHORIZATION_DENIED",
            title="Access Denied",
            detail=reason,
        )

    async def _resolve_membership_and_hr(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        user_id: UUID,
        participant_type: str | None = None,
        explicit_student_id: UUID | None = None,
        explicit_employee_id: UUID | None = None,
    ) -> tuple[UUID, UUID | None, UUID | None, UUID | None]:
        """Resolve active membership and optional linked HR/Student rows cleanly."""
        mem = (
            await db.execute(
                select(InstitutionalMembership).where(
                    InstitutionalMembership.tenant_id == tenant_id,
                    InstitutionalMembership.user_id == user_id,
                    InstitutionalMembership.status == "active",
                )
            )
        ).scalar_one_or_none()
        if mem is None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="RESEARCH_INVALID_PARTICIPANT",
                title="Active institutional membership required",
                detail="Selected researcher must hold an active membership in this university.",
            )

        emp: Employee | None = None
        if explicit_employee_id is not None:
            emp = (
                await db.execute(
                    select(Employee).where(
                        Employee.tenant_id == tenant_id,
                        Employee.id == explicit_employee_id,
                    )
                )
            ).scalar_one_or_none()
            if emp is None or emp.employment_status == "terminated":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_EMPLOYEE",
                    title="Invalid employee record",
                    detail="Linked employee record was not found or is terminated.",
                )
            if emp.user_id is not None and emp.user_id != user_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_IDENTITY_MISMATCH",
                    title="Employee identity mismatch",
                    detail="Employee record does not match the selected user.",
                )
        else:
            emp = (
                await db.execute(
                    select(Employee).where(
                        Employee.tenant_id == tenant_id,
                        Employee.user_id == user_id,
                        Employee.employment_status != "terminated",
                    )
                )
            ).scalar_one_or_none()

        fp_id: UUID | None = None
        if emp is not None:
            fp = (
                await db.execute(
                    select(FacultyProfile).where(
                        FacultyProfile.tenant_id == tenant_id,
                        FacultyProfile.employee_id == emp.id,
                        FacultyProfile.faculty_status != "retired",
                    )
                )
            ).scalar_one_or_none()
            if fp is not None:
                fp_id = fp.id

        stu_id: UUID | None = None
        if participant_type == "student" or explicit_student_id is not None:
            stu_query = select(Student).where(Student.tenant_id == tenant_id)
            if explicit_student_id is not None:
                stu_query = stu_query.where(Student.id == explicit_student_id)
            else:
                stu_query = stu_query.where(Student.user_id == user_id)
            stu = (await db.execute(stu_query)).scalar_one_or_none()
            if stu is None or stu.user_id != user_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_STUDENT",
                    title="Invalid student researcher link",
                    detail=(
                        "Student researcher must link to a canonical SIS student record "
                        "for this user."
                    ),
                )
            stu_id = stu.id

        if participant_type == "employee" and emp is None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="RESEARCH_INVALID_EMPLOYEE",
                title="Employee record required",
                detail="Employee team members must link to an active HR employee record.",
            )

        return mem.id, (emp.id if emp else None), fp_id, stu_id

    async def _validate_project_refs(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        department_id: UUID,
        academic_program_id: UUID | None,
        academic_term_id: UUID | None,
    ) -> None:
        dept = (
            await db.execute(
                select(Department).where(
                    Department.tenant_id == tenant_id,
                    Department.id == department_id,
                )
            )
        ).scalar_one_or_none()
        if dept is None or dept.status != "active":
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="RESEARCH_DEPARTMENT_NOT_FOUND",
                title="Department not found",
                detail="Selected department does not exist or is inactive.",
            )
        if academic_program_id is not None:
            prog = (
                await db.execute(
                    select(Program).where(
                        Program.tenant_id == tenant_id,
                        Program.id == academic_program_id,
                    )
                )
            ).scalar_one_or_none()
            if prog is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROGRAM_NOT_FOUND",
                    title="Program not found",
                    detail="Selected academic program does not exist in this university.",
                )
        if academic_term_id is not None:
            term = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_id,
                        AcademicTerm.id == academic_term_id,
                    )
                )
            ).scalar_one_or_none()
            if term is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_TERM_NOT_FOUND",
                    title="Academic term not found",
                    detail="Selected academic term does not exist in this university.",
                )

    async def _hydrate_projects(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        projects: list[ResearchProject],
        identity: UserIdentity,
    ) -> list[ProjectItem]:
        if not projects:
            return []
        dept_ids = {p.department_id for p in projects}
        prog_ids = {p.academic_program_id for p in projects if p.academic_program_id is not None}
        term_ids = {p.academic_term_id for p in projects if p.academic_term_id is not None}
        user_ids = {p.pi_user_id for p in projects}

        depts = {
            d.id: d
            for d in (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_id, Department.id.in_(dept_ids)
                    )
                )
            ).scalars()
        }
        progs = (
            {
                pr.id: pr
                for pr in (
                    await db.execute(
                        select(Program).where(
                            Program.tenant_id == tenant_id, Program.id.in_(prog_ids)
                        )
                    )
                ).scalars()
            }
            if prog_ids
            else {}
        )
        terms = (
            {
                t.id: t
                for t in (
                    await db.execute(
                        select(AcademicTerm).where(
                            AcademicTerm.tenant_id == tenant_id, AcademicTerm.id.in_(term_ids)
                        )
                    )
                ).scalars()
            }
            if term_ids
            else {}
        )
        users = {
            u.id: u for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars()
        }

        view_scope = resolve_research_access(identity, "research.project.view")
        is_student_only = (
            view_scope.student_own_only
            and not view_scope.institution_wide
            and not view_scope.department_ids
            and not view_scope.faculty_own_only
        )

        items: list[ProjectItem] = []
        for p in projects:
            dept = depts.get(p.department_id)
            prog = progs.get(p.academic_program_id) if p.academic_program_id else None
            term = terms.get(p.academic_term_id) if p.academic_term_id else None
            pi_user = users.get(p.pi_user_id)

            can_see_internal = (
                has_staff_research_permission(identity, "research.project.manage", p.department_id)
                or p.pi_user_id == identity.user_id
            ) and not is_student_only
            hide_confidential = is_student_only and p.confidentiality_level in (
                "confidential",
                "restricted",
            )

            items.append(
                ProjectItem(
                    id=p.id,
                    tenant_id=p.tenant_id,
                    project_code=p.project_code,
                    title=p.title,
                    abstract=p.abstract,
                    detailed_description=None if hide_confidential else p.detailed_description,
                    internal_notes=p.internal_notes if can_see_internal else None,
                    research_area=p.research_area,
                    research_category=p.research_category,  # type: ignore[arg-type]
                    department_id=p.department_id,
                    department_code=dept.code if dept else None,
                    department_name=dept.name if dept else None,
                    academic_program_id=p.academic_program_id,
                    academic_program_code=prog.code if prog else None,
                    academic_program_name=prog.name if prog else None,
                    academic_term_id=p.academic_term_id,
                    academic_term_code=term.code if term else None,
                    academic_term_name=term.name if term else None,
                    pi_user_id=p.pi_user_id,
                    pi_name=pi_user.full_name if pi_user else None,
                    pi_membership_id=p.pi_membership_id,
                    pi_employee_id=p.pi_employee_id,
                    pi_faculty_profile_id=p.pi_faculty_profile_id,
                    start_date=p.start_date,
                    planned_end_date=p.planned_end_date,
                    actual_completion_date=p.actual_completion_date,
                    status=p.status,  # type: ignore[arg-type]
                    confidentiality_level=p.confidentiality_level,  # type: ignore[arg-type]
                    status_reason=p.status_reason,
                    submitted_at=p.submitted_at,
                    approved_at=p.approved_at,
                    activated_at=p.activated_at,
                    suspended_at=p.suspended_at,
                    completed_at=p.completed_at,
                    rejected_at=p.rejected_at,
                    cancelled_at=p.cancelled_at,
                    created_at=p.created_at,
                    updated_at=p.updated_at,
                )
            )
        return items

    async def _load_visible_project_or_404(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        project_id: UUID,
        identity: UserIdentity,
        permission: str,
    ) -> ResearchProject:
        scope = resolve_research_access(identity, permission)
        if not scope.has_access:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="AUTHORIZATION_DENIED",
                title="Access Denied",
                detail=f"Missing required permission '{permission}'.",
            )
        vis_clauses = project_visibility_clauses(identity, scope)
        proj = (
            await db.execute(
                select(ResearchProject).where(
                    ResearchProject.tenant_id == tenant_id,
                    ResearchProject.id == project_id,
                    *vis_clauses,
                )
            )
        ).scalar_one_or_none()
        if proj is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="RESEARCH_PROJECT_NOT_FOUND",
                title="Research project not found",
                detail="Research project was not found within your authorized scope.",
            )
        return proj

    # ------------------------------------------------------------------
    # Lookup endpoints
    # ------------------------------------------------------------------

    async def list_departments(
        self, *, tenant_context: TenantContext, identity: UserIdentity
    ) -> list[ResearchDepartmentOption]:
        scope_proj = resolve_research_access(identity, "research.project.view")
        scope_create = resolve_research_access(identity, "research.project.create")
        scope_prop = resolve_research_access(identity, "research.proposal.view")
        scope_pub = resolve_research_access(identity, "research.publication.view")
        scope_fund = resolve_research_access(identity, "research.funding.view")

        inst_wide = any(
            s.institution_wide or s.faculty_any_dept
            for s in (scope_proj, scope_create, scope_prop, scope_pub, scope_fund)
        )
        dept_ids: set[UUID] = set()
        for s in (scope_proj, scope_create, scope_prop, scope_pub, scope_fund):
            dept_ids.update(s.department_ids)
            dept_ids.update(s.faculty_create_dept_ids)

        async with self._db_manager.tenant_session(tenant_context) as db:
            stmt = select(Department).where(
                Department.tenant_id == tenant_context.tenant_id,
                Department.status == "active",
            )
            if not inst_wide and dept_ids:
                stmt = stmt.where(Department.id.in_(dept_ids))
            elif not inst_wide and not dept_ids:
                # Student or limited role only gets departments of visible projects
                vis = project_visibility_clauses(identity, scope_proj)
                stmt = stmt.where(
                    exists(
                        select(ResearchProject.id).where(
                            ResearchProject.tenant_id == Department.tenant_id,
                            ResearchProject.department_id == Department.id,
                            *vis,
                        )
                    )
                )
            rows = (await db.execute(stmt.order_by(Department.name.asc()))).scalars().all()
            return [ResearchDepartmentOption(id=d.id, code=d.code, name=d.name) for d in rows]

    async def list_academic_options(
        self, *, tenant_context: TenantContext, identity: UserIdentity
    ) -> ResearchAcademicOptionsResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            progs = (
                (
                    await db.execute(
                        select(Program)
                        .where(
                            Program.tenant_id == tenant_context.tenant_id,
                            Program.status != "archived",
                        )
                        .order_by(Program.name.asc())
                    )
                )
                .scalars()
                .all()
            )
            terms = (
                (
                    await db.execute(
                        select(AcademicTerm)
                        .where(
                            AcademicTerm.tenant_id == tenant_context.tenant_id,
                            AcademicTerm.status != "archived",
                        )
                        .order_by(AcademicTerm.start_date.desc())
                    )
                )
                .scalars()
                .all()
            )
            return ResearchAcademicOptionsResponse(
                programs=[
                    ResearchProgramOption(
                        id=pr.id, code=pr.code, name=pr.name, department_id=pr.department_id
                    )
                    for pr in progs
                ],
                terms=[
                    ResearchTermOption(
                        id=t.id, code=t.code, name=t.name, academic_year_id=t.academic_year_id
                    )
                    for t in terms
                ],
            )

    async def list_participant_candidates(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        participant_type: str | None = None,
        search: str | None = None,
        limit: int = 50,
    ) -> list[ResearchParticipantCandidateItem]:
        """Return safe institutional participant options without granting broad HR/SIS access."""
        can_manage = (
            resolve_research_access(identity, "research.project.create").has_access
            or resolve_research_access(identity, "research.team.manage").has_access
            or resolve_research_access(identity, "research.proposal.review").has_access
        )
        if not can_manage:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                action="authz.denied",
                resource_type="research_participants",
                resource_id=None,
                reason="Missing permission to view research participant candidates.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            mem_rows = (
                await db.execute(
                    select(InstitutionalMembership, User)
                    .join(User, User.id == InstitutionalMembership.user_id)
                    .where(
                        InstitutionalMembership.tenant_id == tenant_context.tenant_id,
                        InstitutionalMembership.status == "active",
                        User.status == "active",
                    )
                    .order_by(User.full_name.asc())
                )
            ).all()

            if not mem_rows:
                return []

            user_ids = [u.id for _, u in mem_rows]
            mem_ids = [m.id for m, _ in mem_rows]

            role_rows = (
                await db.execute(
                    select(
                        MembershipRoleAssignment.membership_id,
                        Role.key,
                        MembershipRoleAssignment.scope_id,
                    )
                    .join(Role, Role.id == MembershipRoleAssignment.role_id)
                    .where(
                        MembershipRoleAssignment.tenant_id == tenant_context.tenant_id,
                        MembershipRoleAssignment.membership_id.in_(mem_ids),
                        MembershipRoleAssignment.revoked_at.is_(None),
                    )
                )
            ).all()
            roles_by_mem: dict[UUID, list[tuple[str, UUID | None]]] = {}
            for mid, rkey, scid in role_rows:
                roles_by_mem.setdefault(mid, []).append((str(rkey), scid))

            emps = {
                e.user_id: e
                for e in (
                    await db.execute(
                        select(Employee).where(
                            Employee.tenant_id == tenant_context.tenant_id,
                            Employee.user_id.in_(user_ids),
                            Employee.employment_status != "terminated",
                        )
                    )
                ).scalars()
                if e.user_id is not None
            }
            emp_ids = [e.id for e in emps.values()]
            fps = (
                {
                    fp.employee_id: fp
                    for fp in (
                        await db.execute(
                            select(FacultyProfile).where(
                                FacultyProfile.tenant_id == tenant_context.tenant_id,
                                FacultyProfile.employee_id.in_(emp_ids),
                                FacultyProfile.faculty_status != "retired",
                            )
                        )
                    ).scalars()
                }
                if emp_ids
                else {}
            )
            students = {
                s.user_id: s
                for s in (
                    await db.execute(
                        select(Student).where(
                            Student.tenant_id == tenant_context.tenant_id,
                            Student.user_id.in_(user_ids),
                        )
                    )
                ).scalars()
                if s.user_id is not None
            }

            q = (search or "").strip().lower()
            items: list[ResearchParticipantCandidateItem] = []
            for mem, usr in mem_rows:
                m_roles = roles_by_mem.get(mem.id, [])
                rkeys = {rk for rk, _ in m_roles}
                emp = emps.get(usr.id)
                fp = fps.get(emp.id) if emp else None
                stu = students.get(usr.id)

                if stu is not None and RoleKey.STUDENT.value in rkeys:
                    ptype = "student"
                elif fp is not None or RoleKey.FACULTY.value in rkeys:
                    ptype = "faculty"
                elif emp is not None:
                    ptype = "employee"
                else:
                    continue

                if participant_type and ptype != participant_type:
                    continue
                if q and q not in usr.full_name.lower() and q not in usr.email.lower():
                    continue

                dept_id = fp.department_id if fp else (emp.department_id if emp else None)
                items.append(
                    ResearchParticipantCandidateItem(
                        user_id=usr.id,
                        membership_id=mem.id,
                        full_name=usr.full_name,
                        email=usr.email,
                        participant_type=ptype,  # type: ignore[arg-type]
                        employee_id=emp.id if emp else None,
                        faculty_profile_id=fp.id if fp else None,
                        student_id=stu.id if stu else None,
                        student_number=stu.student_number if stu else None,
                        department_id=dept_id,
                        designation=emp.designation if emp else None,
                    )
                )
                if len(items) >= limit:
                    break
            return items

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------

    async def list_projects(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        department_id: UUID | None = None,
        research_category: str | None = None,
        confidentiality_level: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ProjectListResponse:
        scope = resolve_research_access(identity, "research.project.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                action="authz.denied",
                resource_type="research_project",
                resource_id=None,
                reason="Missing permission 'research.project.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            filters: list[Any] = [
                ResearchProject.tenant_id == tenant_context.tenant_id,
                *project_visibility_clauses(identity, scope),
            ]
            if status_filter:
                filters.append(ResearchProject.status == status_filter)
            if department_id is not None:
                filters.append(ResearchProject.department_id == department_id)
            if research_category:
                filters.append(ResearchProject.research_category == research_category)
            if confidentiality_level:
                filters.append(ResearchProject.confidentiality_level == confidentiality_level)
            if search and search.strip():
                like = f"%{search.strip()}%"
                filters.append(
                    or_(
                        ResearchProject.project_code.ilike(like),
                        ResearchProject.title.ilike(like),
                        ResearchProject.research_area.ilike(like),
                    )
                )

            total = (
                await db.execute(select(func.count(ResearchProject.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ResearchProject)
                        .where(*filters)
                        .order_by(ResearchProject.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = await self._hydrate_projects(
                db, tenant_id=tenant_context.tenant_id, projects=list(rows), identity=identity
            )
            return ProjectListResponse(items=items, total=int(total), limit=limit, offset=offset)

    async def create_project(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: ProjectCreateRequest,
    ) -> ProjectDetailResponse:
        scope = resolve_research_access(identity, "research.project.create")
        pi_user_id = payload.pi_user_id or identity.user_id

        allowed_dept = (
            scope.institution_wide
            or payload.department_id in scope.department_ids
            or (
                scope.faculty_own_only
                and (
                    scope.faculty_any_dept or payload.department_id in scope.faculty_create_dept_ids
                )
                and pi_user_id == identity.user_id
            )
        )
        if not scope.has_access or not allowed_dept:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                action="authz.denied",
                resource_type="research_project",
                resource_id=str(payload.department_id),
                reason=(
                    "Actor lacks research.project.create permission for target department or PI."
                ),
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._validate_project_refs(
                db,
                tenant_id=tenant_context.tenant_id,
                department_id=payload.department_id,
                academic_program_id=payload.academic_program_id,
                academic_term_id=payload.academic_term_id,
            )
            pi_mem_id, pi_emp_id, pi_fp_id, _ = await self._resolve_membership_and_hr(
                db, tenant_id=tenant_context.tenant_id, user_id=pi_user_id
            )
            code = await allocate_research_code(
                db, tenant_id=tenant_context.tenant_id, counter_type="project", prefix="RES"
            )
            proj = ResearchProject(
                tenant_id=tenant_context.tenant_id,
                project_code=code,
                title=payload.title,
                abstract=payload.abstract,
                detailed_description=payload.detailed_description,
                internal_notes=payload.internal_notes,
                research_area=payload.research_area,
                research_category=payload.research_category,
                department_id=payload.department_id,
                academic_program_id=payload.academic_program_id,
                academic_term_id=payload.academic_term_id,
                pi_user_id=pi_user_id,
                pi_membership_id=pi_mem_id,
                pi_employee_id=pi_emp_id,
                pi_faculty_profile_id=pi_fp_id,
                start_date=payload.start_date,
                planned_end_date=payload.planned_end_date,
                status="draft",
                confidentiality_level=payload.confidentiality_level,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(proj)
                await db.flush()

                db.add(
                    ResearchProjectStatusHistory(
                        tenant_id=tenant_context.tenant_id,
                        project_id=proj.id,
                        from_status=None,
                        to_status="draft",
                        actor_user_id=identity.user_id,
                        reason=None,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="project",
                    entity_id=proj.id,
                    actor_user_id=identity.user_id,
                    action="research.project.created",
                    new_value={
                        "project_code": proj.project_code,
                        "status": "draft",
                        "department_id": str(proj.department_id),
                        "pi_user_id": str(proj.pi_user_id),
                    },
                )

                pi_ptype = (
                    "faculty" if pi_fp_id is not None else ("employee" if pi_emp_id else "faculty")
                )
                pi_member = ResearchTeamMember(
                    tenant_id=tenant_context.tenant_id,
                    project_id=proj.id,
                    participant_type=pi_ptype,
                    role_in_project="principal_investigator",
                    user_id=pi_user_id,
                    membership_id=pi_mem_id,
                    employee_id=pi_emp_id,
                    faculty_profile_id=pi_fp_id,
                    start_date=payload.start_date,
                    is_active=True,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(pi_member)
                await db.flush()
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="team_member",
                    entity_id=pi_member.id,
                    actor_user_id=identity.user_id,
                    action="research.team_member.added",
                    new_value={
                        "project_id": str(proj.id),
                        "role_in_project": "principal_investigator",
                        "participant_type": pi_ptype,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to create research project.")

            return await self._build_project_detail(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )

    async def get_project_detail(
        self, *, tenant_context: TenantContext, identity: UserIdentity, project_id: UUID
    ) -> ProjectDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = await self._load_visible_project_or_404(
                db,
                tenant_id=tenant_context.tenant_id,
                project_id=project_id,
                identity=identity,
                permission="research.project.view",
            )
            return await self._build_project_detail(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )

    async def _build_project_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        project: ResearchProject,
        identity: UserIdentity,
    ) -> ProjectDetailResponse:
        proj_dto = (
            await self._hydrate_projects(
                db, tenant_id=tenant_id, projects=[project], identity=identity
            )
        )[0]
        team_items = await self._list_project_team_internal(
            db, tenant_id=tenant_id, project=project, identity=identity
        )
        hist_rows = (
            (
                await db.execute(
                    select(ResearchProjectStatusHistory)
                    .where(
                        ResearchProjectStatusHistory.tenant_id == tenant_id,
                        ResearchProjectStatusHistory.project_id == project.id,
                    )
                    .order_by(ResearchProjectStatusHistory.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        actor_ids = {h.actor_user_id for h in hist_rows if h.actor_user_id is not None}
        actors = (
            {
                u.id: u.full_name
                for u in (await db.execute(select(User).where(User.id.in_(actor_ids)))).scalars()
            }
            if actor_ids
            else {}
        )
        history = [
            ProjectStatusHistoryItem(
                id=h.id,
                from_status=h.from_status,
                to_status=h.to_status,
                actor_user_id=h.actor_user_id,
                actor_name=actors.get(h.actor_user_id) if h.actor_user_id else None,
                reason=h.reason,
                created_at=h.created_at,
            )
            for h in hist_rows
        ]
        return ProjectDetailResponse(
            project=proj_dto, team_members=team_items, status_history=history
        )

    async def update_project(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID,
        payload: ProjectUpdateRequest,
    ) -> ProjectDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = (
                await db.execute(
                    select(ResearchProject)
                    .where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == project_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if proj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROJECT_NOT_FOUND",
                    title="Research project not found",
                    detail="Research project was not found.",
                )

            has_manage = has_staff_research_permission(
                identity, "research.project.manage", proj.department_id
            )
            has_update_staff = has_staff_research_permission(
                identity, "research.project.update", proj.department_id
            )
            fac_scope = resolve_research_access(identity, "research.project.update")
            is_fac_owner = (
                fac_scope.faculty_own_only
                and (
                    proj.pi_user_id == identity.user_id
                    or proj.created_by_user_id == identity.user_id
                )
                and proj.status == "draft"
            )
            if not (has_manage or has_update_staff or is_fac_owner):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="authz.denied",
                    resource_type="research_project",
                    resource_id=str(proj.id),
                    reason="Actor lacks permission to update this research project.",
                )

            target_dept = payload.department_id or proj.department_id
            if target_dept != proj.department_id and not (
                has_staff_research_permission(identity, "research.project.manage", target_dept)
                or has_staff_research_permission(identity, "research.project.update", target_dept)
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="authz.denied",
                    resource_type="research_project",
                    resource_id=str(target_dept),
                    reason="Actor lacks permission for destination department.",
                )

            if proj.status in ("completed", "rejected", "cancelled"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_PROJECT_TERMINAL",
                    title="Project cannot be modified",
                    detail=f"Terminal project status '{proj.status}' cannot be modified.",
                )

            prev = {
                "title": proj.title,
                "department_id": str(proj.department_id),
                "confidentiality_level": proj.confidentiality_level,
            }
            new_prog_id = (
                None
                if payload.clear_academic_program
                else (
                    payload.academic_program_id
                    if payload.academic_program_id is not None
                    else proj.academic_program_id
                )
            )
            new_term_id = (
                None
                if payload.clear_academic_term
                else (
                    payload.academic_term_id
                    if payload.academic_term_id is not None
                    else proj.academic_term_id
                )
            )
            await self._validate_project_refs(
                db,
                tenant_id=tenant_context.tenant_id,
                department_id=target_dept,
                academic_program_id=new_prog_id,
                academic_term_id=new_term_id,
            )

            new_start = payload.start_date or proj.start_date
            new_planned = payload.planned_end_date or proj.planned_end_date
            if new_planned < new_start:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_DATES",
                    title="Invalid project dates",
                    detail="planned_end_date must be on or after start_date.",
                )

            if payload.title is not None:
                proj.title = payload.title
            if payload.abstract is not None:
                proj.abstract = payload.abstract
            if payload.detailed_description is not None:
                proj.detailed_description = payload.detailed_description
            if payload.internal_notes is not None:
                proj.internal_notes = payload.internal_notes
            if payload.research_area is not None:
                proj.research_area = payload.research_area
            if payload.research_category is not None:
                proj.research_category = payload.research_category
            proj.department_id = target_dept
            proj.academic_program_id = new_prog_id
            proj.academic_term_id = new_term_id
            proj.start_date = new_start
            proj.planned_end_date = new_planned
            if payload.confidentiality_level is not None:
                proj.confidentiality_level = payload.confidentiality_level
            proj.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="project",
                    entity_id=proj.id,
                    actor_user_id=identity.user_id,
                    action="research.project.updated",
                    previous_value=prev,
                    new_value={
                        "title": proj.title,
                        "department_id": str(proj.department_id),
                        "confidentiality_level": proj.confidentiality_level,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update research project.")

            await db.refresh(proj)
            return await self._build_project_detail(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )

    async def transition_project_status(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID,
        payload: ProjectStatusTransitionRequest,
    ) -> ProjectDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = (
                await db.execute(
                    select(ResearchProject)
                    .where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == project_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if proj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROJECT_NOT_FOUND",
                    title="Research project not found",
                    detail="Research project was not found.",
                )

            old_status = proj.status
            new_status = payload.status
            if new_status not in _ALLOWED_PROJECT_TRANSITIONS.get(old_status, frozenset()):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Invalid project status transition",
                    detail=(
                        f"Cannot transition research project from '{old_status}' to '{new_status}'."
                    ),
                )

            has_manage = has_staff_research_permission(
                identity, "research.project.manage", proj.department_id
            )
            can_submit = False
            if old_status == "draft" and new_status == "submitted":
                create_scope = resolve_research_access(identity, "research.project.create")
                can_submit = has_manage or (
                    create_scope.faculty_own_only
                    and (
                        proj.pi_user_id == identity.user_id
                        or proj.created_by_user_id == identity.user_id
                    )
                )
            if not (has_manage or can_submit):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="authz.denied",
                    resource_type="research_project",
                    resource_id=str(proj.id),
                    reason=f"Actor lacks permission to transition project to '{new_status}'.",
                )

            now = datetime.now(UTC)
            proj.status = new_status
            proj.status_reason = payload.reason
            proj.updated_by_user_id = identity.user_id
            if new_status == "submitted":
                proj.submitted_at = now
            elif new_status == "approved":
                proj.approved_at = now
                proj.approved_by_user_id = identity.user_id
            elif new_status == "active":
                proj.activated_at = proj.activated_at or now
            elif new_status == "suspended":
                proj.suspended_at = now
            elif new_status == "completed":
                comp_date = payload.actual_completion_date or now.date()
                if comp_date < proj.start_date:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="RESEARCH_INVALID_DATES",
                        title="Invalid completion date",
                        detail="actual_completion_date cannot be earlier than project start_date.",
                    )
                proj.actual_completion_date = comp_date
                proj.completed_at = now
            elif new_status == "rejected":
                proj.rejected_at = now
            elif new_status == "cancelled":
                proj.cancelled_at = now

            try:
                db.add(
                    ResearchProjectStatusHistory(
                        tenant_id=tenant_context.tenant_id,
                        project_id=proj.id,
                        from_status=old_status,
                        to_status=new_status,
                        actor_user_id=identity.user_id,
                        reason=payload.reason,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="project",
                    entity_id=proj.id,
                    actor_user_id=identity.user_id,
                    action=f"research.project.{new_status}",
                    previous_value={"status": old_status},
                    new_value={"status": new_status},
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(
                    exc, fallback_detail="Unable to transition research project status."
                )

            await db.refresh(proj)
            return await self._build_project_detail(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )

    # ------------------------------------------------------------------
    # Project Team Members
    # ------------------------------------------------------------------

    async def _list_project_team_internal(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        project: ResearchProject,
        identity: UserIdentity,
    ) -> list[ProjectTeamMemberItem]:
        rows = (
            (
                await db.execute(
                    select(ResearchTeamMember)
                    .where(
                        ResearchTeamMember.tenant_id == tenant_id,
                        ResearchTeamMember.project_id == project.id,
                    )
                    .order_by(
                        ResearchTeamMember.is_active.desc(),
                        ResearchTeamMember.start_date.asc(),
                        ResearchTeamMember.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return []

        user_ids = {r.user_id for r in rows if r.user_id is not None}
        stu_ids = {r.student_id for r in rows if r.student_id is not None}
        users = (
            {
                u.id: u
                for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars()
            }
            if user_ids
            else {}
        )
        students = (
            {
                s.id: s
                for s in (
                    await db.execute(
                        select(Student).where(
                            Student.tenant_id == tenant_id, Student.id.in_(stu_ids)
                        )
                    )
                ).scalars()
            }
            if stu_ids
            else {}
        )
        can_see_notes = has_staff_research_permission(
            identity, "research.team.manage", project.department_id
        )

        items: list[ProjectTeamMemberItem] = []
        for r in rows:
            u = users.get(r.user_id) if r.user_id else None
            stu = students.get(r.student_id) if r.student_id else None
            name = u.full_name if u else (r.external_name or "External Collaborator")
            email = u.email if u else r.external_email
            items.append(
                ProjectTeamMemberItem(
                    id=r.id,
                    tenant_id=r.tenant_id,
                    project_id=r.project_id,
                    participant_type=r.participant_type,  # type: ignore[arg-type]
                    role_in_project=r.role_in_project,  # type: ignore[arg-type]
                    user_id=r.user_id,
                    member_name=name,
                    member_email=email,
                    membership_id=r.membership_id,
                    employee_id=r.employee_id,
                    faculty_profile_id=r.faculty_profile_id,
                    student_id=r.student_id,
                    student_number=stu.student_number if stu else None,
                    external_name=r.external_name,
                    external_email=r.external_email,
                    external_affiliation=r.external_affiliation,
                    external_orcid=r.external_orcid,
                    start_date=r.start_date,
                    end_date=r.end_date,
                    is_active=r.is_active,
                    notes=r.notes if can_see_notes else None,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                )
            )
        return items

    async def list_project_team(
        self, *, tenant_context: TenantContext, identity: UserIdentity, project_id: UUID
    ) -> list[ProjectTeamMemberItem]:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = await self._load_visible_project_or_404(
                db,
                tenant_id=tenant_context.tenant_id,
                project_id=project_id,
                identity=identity,
                permission="research.team.view",
            )
            return await self._list_project_team_internal(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )

    async def add_project_team_member(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID,
        payload: ProjectTeamMemberCreateRequest,
    ) -> ProjectTeamMemberItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = (
                await db.execute(
                    select(ResearchProject)
                    .where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == project_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if proj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROJECT_NOT_FOUND",
                    title="Research project not found",
                    detail="Research project was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.team.manage", proj.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="authz.denied",
                    resource_type="research_team_member",
                    resource_id=str(proj.id),
                    reason="Actor lacks research.team.manage permission for project department.",
                )

            mem_id: UUID | None = None
            emp_id: UUID | None = None
            fp_id: UUID | None = None
            stu_id: UUID | None = None
            if payload.participant_type != "external_collaborator":
                assert payload.user_id is not None
                mem_id, emp_id, fp_id, stu_id = await self._resolve_membership_and_hr(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    user_id=payload.user_id,
                    participant_type=payload.participant_type,
                    explicit_student_id=payload.student_id,
                    explicit_employee_id=payload.employee_id,
                )

            member = ResearchTeamMember(
                tenant_id=tenant_context.tenant_id,
                project_id=proj.id,
                participant_type=payload.participant_type,
                role_in_project=payload.role_in_project,
                user_id=payload.user_id,
                membership_id=mem_id,
                employee_id=emp_id,
                faculty_profile_id=fp_id,
                student_id=stu_id,
                external_name=payload.external_name,
                external_email=payload.external_email,
                normalized_external_email=payload.external_email.lower()
                if payload.external_email
                else None,
                external_affiliation=payload.external_affiliation,
                external_orcid=payload.external_orcid,
                start_date=payload.start_date,
                end_date=payload.end_date,
                is_active=True,
                notes=payload.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(member)
                await db.flush()
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="team_member",
                    entity_id=member.id,
                    actor_user_id=identity.user_id,
                    action="research.team_member.added",
                    new_value={
                        "project_id": str(proj.id),
                        "participant_type": member.participant_type,
                        "role_in_project": member.role_in_project,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to add team member.")

            items = await self._list_project_team_internal(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )
            return next(i for i in items if i.id == member.id)

    async def update_project_team_member(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID,
        member_id: UUID,
        payload: ProjectTeamMemberUpdateRequest,
    ) -> ProjectTeamMemberItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = (
                await db.execute(
                    select(ResearchProject)
                    .where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == project_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if proj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROJECT_NOT_FOUND",
                    title="Research project not found",
                    detail="Research project was not found.",
                )
            if not has_staff_research_permission(
                identity, "research.team.manage", proj.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="authz.denied",
                    resource_type="research_team_member",
                    resource_id=str(member_id),
                    reason="Actor lacks research.team.manage permission.",
                )

            member = (
                await db.execute(
                    select(ResearchTeamMember)
                    .where(
                        ResearchTeamMember.tenant_id == tenant_context.tenant_id,
                        ResearchTeamMember.project_id == project_id,
                        ResearchTeamMember.id == member_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if member is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_TEAM_MEMBER_NOT_FOUND",
                    title="Team member not found",
                    detail="Research team member was not found on this project.",
                )

            prev = {
                "role_in_project": member.role_in_project,
                "is_active": member.is_active,
            }
            new_start = payload.start_date or member.start_date
            new_end = (
                None
                if payload.clear_end_date
                else (payload.end_date if payload.end_date is not None else member.end_date)
            )
            if new_end is not None and new_end < new_start:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_DATES",
                    title="Invalid team membership dates",
                    detail="end_date must be on or after start_date.",
                )

            if payload.role_in_project is not None:
                member.role_in_project = payload.role_in_project
            member.start_date = new_start
            member.end_date = new_end
            if payload.is_active is not None:
                member.is_active = payload.is_active
                if not member.is_active and member.end_date is None:
                    member.end_date = datetime.now(UTC).date()
            if payload.notes is not None:
                member.notes = payload.notes
            member.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="team_member",
                    entity_id=member.id,
                    actor_user_id=identity.user_id,
                    action="research.team_member.updated",
                    previous_value=prev,
                    new_value={
                        "role_in_project": member.role_in_project,
                        "is_active": member.is_active,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update team member.")

            await db.refresh(member)
            items = await self._list_project_team_internal(
                db, tenant_id=tenant_context.tenant_id, project=proj, identity=identity
            )
            return next(i for i in items if i.id == member.id)
