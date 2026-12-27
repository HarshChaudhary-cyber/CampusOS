"""Placement catalog & reporting service: Employers, Contacts, Opportunities, Drives, Reports."""

from uuid import UUID

from fastapi import status
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicYear, Program
from app.modules.access.models import Department
from app.modules.auth.models import User
from app.modules.placement.helpers import (
    add_placement_audit_event,
    allocate_placement_code,
    drive_visibility_conditions,
    has_perm,
    is_drive_institution_wide,
    is_opportunity_institution_wide,
    money_str,
    opportunity_visibility_conditions,
    raise_placement_conflict,
    require_placement_perm,
    resolve_placement_scope_or_403,
)
from app.modules.placement.models import (
    PlacementApplication,
    PlacementAuditEvent,
    PlacementDrive,
    PlacementDriveOpportunity,
    PlacementEmployer,
    PlacementEmployerContact,
    PlacementOffer,
    PlacementOpportunity,
    PlacementOutcome,
)
from app.modules.placement.schemas import (
    DriveCreateRequest,
    DriveItem,
    DriveLinkedOpportunitySummary,
    DriveListResponse,
    DriveTransitionRequest,
    DriveUpdateRequest,
    EmployerContactCreateRequest,
    EmployerContactItem,
    EmployerContactUpdateRequest,
    EmployerCreateRequest,
    EmployerItem,
    EmployerListResponse,
    EmployerUpdateRequest,
    OpportunityCreateRequest,
    OpportunityItem,
    OpportunityListResponse,
    OpportunityTransitionRequest,
    OpportunityUpdateRequest,
    PlacementAuditEventItem,
    PlacementAuditListResponse,
    PlacementDepartmentBreakdownItem,
    PlacementSummaryResponse,
)


def _normalize_employer_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def _serialize_contact(c: PlacementEmployerContact) -> EmployerContactItem:
    return EmployerContactItem(
        id=c.id,
        tenant_id=c.tenant_id,
        employer_id=c.employer_id,
        full_name=c.full_name,
        designation=c.designation,
        email=c.email,
        phone=c.phone,
        is_primary=c.is_primary,
        status=c.status,  # type: ignore[arg-type]
        notes=c.notes,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


class PlacementCatalogService:
    """Service layer for employers, contacts, opportunities, drives, and reports."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # ------------------------------------------------------------------
    # Validation helpers for tenant-owned references
    # ------------------------------------------------------------------

    async def _validate_dept_and_program_refs(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        academic_year_id: UUID | None = None,
        department_ids: list[UUID] | None = None,
        program_ids: list[UUID] | None = None,
    ) -> None:
        if academic_year_id is not None:
            yr = (
                await db.execute(
                    select(AcademicYear.id).where(
                        AcademicYear.tenant_id == tenant_id,
                        AcademicYear.id == academic_year_id,
                    )
                )
            ).scalar_one_or_none()
            if yr is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic year not found",
                    detail="Referenced academic year does not exist in this university.",
                )

        if department_ids:
            unique_depts = list({d for d in department_ids})
            found_depts = (
                (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_id,
                            Department.id.in_(unique_depts),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if len(set(found_depts)) != len(unique_depts):
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_DEPARTMENT_NOT_FOUND",
                    title="Department not found",
                    detail="One or more eligible departments were not found in this university.",
                )

        if program_ids:
            unique_progs = list({p for p in program_ids})
            found_progs = (
                (
                    await db.execute(
                        select(Program.id).where(
                            Program.tenant_id == tenant_id,
                            Program.id.in_(unique_progs),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if len(set(found_progs)) != len(unique_progs):
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_PROGRAM_NOT_FOUND",
                    title="Program not found",
                    detail="One or more eligible programs were not found in this university.",
                )

    async def _build_employer_item(
        self,
        db: AsyncSession,
        emp: PlacementEmployer,
        *,
        include_contacts: bool,
    ) -> EmployerItem:
        contacts: list[EmployerContactItem] = []
        if include_contacts:
            rows = (
                (
                    await db.execute(
                        select(PlacementEmployerContact)
                        .where(
                            PlacementEmployerContact.tenant_id == emp.tenant_id,
                            PlacementEmployerContact.employer_id == emp.id,
                        )
                        .order_by(
                            PlacementEmployerContact.is_primary.desc(),
                            PlacementEmployerContact.created_at.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            contacts = [_serialize_contact(c) for c in rows]

        return EmployerItem(
            id=emp.id,
            tenant_id=emp.tenant_id,
            employer_code=emp.employer_code,
            name=emp.name,
            industry=emp.industry,
            website=emp.website,
            business_email=emp.business_email if include_contacts else None,
            business_phone=emp.business_phone if include_contacts else None,
            city=emp.city,
            state_region=emp.state_region,
            country_code=emp.country_code,
            address=emp.address,
            description=emp.description,
            relationship_status=emp.relationship_status,  # type: ignore[arg-type]
            status=emp.status,  # type: ignore[arg-type]
            contacts=contacts,
            created_at=emp.created_at,
            updated_at=emp.updated_at,
        )

    async def _build_opportunity_item(
        self, db: AsyncSession, opp: PlacementOpportunity
    ) -> OpportunityItem:
        emp = (
            await db.execute(
                select(PlacementEmployer).where(
                    PlacementEmployer.tenant_id == opp.tenant_id,
                    PlacementEmployer.id == opp.employer_id,
                )
            )
        ).scalar_one()
        accepted_cnt = int(
            (
                await db.execute(
                    select(func.count(PlacementOffer.id)).where(
                        PlacementOffer.tenant_id == opp.tenant_id,
                        PlacementOffer.opportunity_id == opp.id,
                        PlacementOffer.status.in_(["accepted", "verified_placed"]),
                    )
                )
            ).scalar_one()
        )
        rem: int | None = (
            max(opp.vacancy_count - accepted_cnt, 0) if opp.vacancy_count is not None else None
        )
        return OpportunityItem(
            id=opp.id,
            tenant_id=opp.tenant_id,
            opportunity_code=opp.opportunity_code,
            employer_id=opp.employer_id,
            employer_name=emp.name,
            employer_industry=emp.industry,
            academic_year_id=opp.academic_year_id,
            department_id=opp.department_id,
            title=opp.title,
            description=opp.description,
            opportunity_type=opp.opportunity_type,  # type: ignore[arg-type]
            work_mode=opp.work_mode,  # type: ignore[arg-type]
            location=opp.location,
            required_skills=[str(x) for x in (opp.required_skills_json or [])],
            eligible_department_ids=[
                UUID(str(x)) for x in (opp.eligible_department_ids_json or [])
            ],
            eligible_program_ids=[UUID(str(x)) for x in (opp.eligible_program_ids_json or [])],
            eligible_cohorts=[str(x) for x in (opp.eligible_cohorts_json or [])],
            min_cgpa=f"{opp.min_cgpa}" if opp.min_cgpa is not None else None,
            min_percentage_score=(
                f"{opp.min_percentage_score}" if opp.min_percentage_score is not None else None
            ),
            max_active_backlogs=opp.max_active_backlogs,
            compensation_amount=money_str(opp.compensation_amount),
            compensation_currency=opp.compensation_currency,
            compensation_interval=opp.compensation_interval,  # type: ignore[arg-type]
            vacancy_count=opp.vacancy_count,
            accepted_count=accepted_cnt,
            remaining_vacancies=rem,
            applications_open_at=opp.applications_open_at,
            applications_close_at=opp.applications_close_at,
            status=opp.status,  # type: ignore[arg-type]
            scope_classification=(
                "institution_wide" if is_opportunity_institution_wide(opp) else "department_scoped"
            ),
            criteria_version=opp.criteria_version,
            created_at=opp.created_at,
            updated_at=opp.updated_at,
        )

    async def _build_drive_item(
        self, db: AsyncSession, drv: PlacementDrive, *, identity: UserIdentity
    ) -> DriveItem:
        emp_name: str | None = None
        if drv.employer_id is not None:
            emp_name = (
                await db.execute(
                    select(PlacementEmployer.name).where(
                        PlacementEmployer.tenant_id == drv.tenant_id,
                        PlacementEmployer.id == drv.employer_id,
                    )
                )
            ).scalar_one_or_none()

        opp_vis = opportunity_visibility_conditions(identity=identity)
        opp_rows = (
            await db.execute(
                select(PlacementOpportunity, PlacementEmployer.name)
                .join(
                    PlacementDriveOpportunity,
                    and_(
                        PlacementDriveOpportunity.tenant_id == PlacementOpportunity.tenant_id,
                        PlacementDriveOpportunity.opportunity_id == PlacementOpportunity.id,
                    ),
                )
                .join(
                    PlacementEmployer,
                    and_(
                        PlacementEmployer.tenant_id == PlacementOpportunity.tenant_id,
                        PlacementEmployer.id == PlacementOpportunity.employer_id,
                    ),
                )
                .where(
                    PlacementDriveOpportunity.tenant_id == drv.tenant_id,
                    PlacementDriveOpportunity.drive_id == drv.id,
                    *opp_vis,
                )
                .order_by(PlacementOpportunity.created_at.asc())
            )
        ).all()

        return DriveItem(
            id=drv.id,
            tenant_id=drv.tenant_id,
            drive_code=drv.drive_code,
            employer_id=drv.employer_id,
            employer_name=emp_name,
            academic_year_id=drv.academic_year_id,
            name=drv.name,
            description=drv.description,
            application_open_at=drv.application_open_at,
            application_close_at=drv.application_close_at,
            drive_start_date=drv.drive_start_date,
            drive_end_date=drv.drive_end_date,
            instructions=drv.instructions,
            participating_department_ids=[
                UUID(str(x)) for x in (drv.participating_department_ids_json or [])
            ],
            participating_program_ids=[
                UUID(str(x)) for x in (drv.participating_program_ids_json or [])
            ],
            eligible_cohorts=[str(x) for x in (drv.eligible_cohorts_json or [])],
            min_cgpa_override=f"{drv.min_cgpa_override}"
            if drv.min_cgpa_override is not None
            else None,
            min_percentage_override=(
                f"{drv.min_percentage_override}"
                if drv.min_percentage_override is not None
                else None
            ),
            max_backlogs_override=drv.max_backlogs_override,
            opportunities=[
                DriveLinkedOpportunitySummary(
                    id=o.id,
                    opportunity_code=o.opportunity_code,
                    title=o.title,
                    employer_name=ename,
                    opportunity_type=o.opportunity_type,  # type: ignore[arg-type]
                    status=o.status,  # type: ignore[arg-type]
                    scope_classification=(
                        "institution_wide"
                        if is_opportunity_institution_wide(o)
                        else "department_scoped"
                    ),
                )
                for o, ename in opp_rows
            ],
            status=drv.status,  # type: ignore[arg-type]
            scope_classification=(
                "institution_wide" if is_drive_institution_wide(drv) else "department_scoped"
            ),
            criteria_version=drv.criteria_version,
            created_at=drv.created_at,
            updated_at=drv.updated_at,
        )

    # ------------------------------------------------------------------
    # Employers & Contacts
    # ------------------------------------------------------------------

    async def list_employers(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> EmployerListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.employer.view"
            )
            include_contacts = has_perm(identity, "placement.employer.contact.view")
            can_manage = has_perm(identity, "placement.employer.manage")

            conds = [PlacementEmployer.tenant_id == tenant_context.tenant_id]
            if not can_manage:
                conds.append(PlacementEmployer.status == "active")
            if status_filter:
                conds.append(PlacementEmployer.status == status_filter)
            if q and q.strip():
                like_q = f"%{q.strip()}%"
                conds.append(
                    or_(
                        PlacementEmployer.name.ilike(like_q),
                        PlacementEmployer.industry.ilike(like_q),
                        PlacementEmployer.employer_code.ilike(like_q),
                    )
                )

            total = int(
                (
                    await db.execute(select(func.count(PlacementEmployer.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementEmployer)
                        .where(*conds)
                        .order_by(PlacementEmployer.name.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_employer_item(db, r, include_contacts=include_contacts)
                for r in rows
            ]
            return EmployerListResponse(items=items, total=total, limit=limit, offset=offset)

    async def get_employer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        employer_id: UUID,
    ) -> EmployerItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.employer.view",
                resource_type="placement_employer",
                resource_id=employer_id,
            )
            include_contacts = has_perm(identity, "placement.employer.contact.view")
            can_manage = has_perm(identity, "placement.employer.manage")
            conds = [
                PlacementEmployer.tenant_id == tenant_context.tenant_id,
                PlacementEmployer.id == employer_id,
            ]
            if not can_manage:
                conds.append(PlacementEmployer.status == "active")
            emp = (await db.execute(select(PlacementEmployer).where(*conds))).scalar_one_or_none()
            if emp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_EMPLOYER_NOT_FOUND",
                    title="Employer not found",
                    detail="Placement employer was not found.",
                )
            return await self._build_employer_item(db, emp, include_contacts=include_contacts)

    async def create_employer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: EmployerCreateRequest,
    ) -> EmployerItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.employer.manage"
            )
            try:
                code = await allocate_placement_code(
                    db, tenant_id=tenant_context.tenant_id, counter_type="employer"
                )
                emp = PlacementEmployer(
                    tenant_id=tenant_context.tenant_id,
                    employer_code=code,
                    name=payload.name,
                    normalized_name=_normalize_employer_name(payload.name),
                    industry=payload.industry,
                    website=payload.website,
                    business_email=payload.business_email,
                    business_phone=payload.business_phone,
                    city=payload.city,
                    state_region=payload.state_region,
                    country_code=payload.country_code,
                    address=payload.address,
                    description=payload.description,
                    relationship_status=payload.relationship_status,
                    status="active",
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(emp)
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="employer",
                    entity_id=emp.id,
                    actor_user_id=identity.user_id,
                    action="employer_created",
                    new_value={
                        "employer_code": emp.employer_code,
                        "name": emp.name,
                        "industry": emp.industry,
                        "status": emp.status,
                    },
                )
                await db.flush()
                await db.refresh(emp)
                return await self._build_employer_item(db, emp, include_contacts=True)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to create employer.")

    async def update_employer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        employer_id: UUID,
        payload: EmployerUpdateRequest,
    ) -> EmployerItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.employer.manage",
                resource_type="placement_employer",
                resource_id=employer_id,
            )
            try:
                emp = (
                    await db.execute(
                        select(PlacementEmployer)
                        .where(
                            PlacementEmployer.tenant_id == tenant_context.tenant_id,
                            PlacementEmployer.id == employer_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if emp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_EMPLOYER_NOT_FOUND",
                        title="Employer not found",
                        detail="Placement employer record was not found.",
                    )
                prev = {
                    "name": emp.name,
                    "relationship_status": emp.relationship_status,
                    "status": emp.status,
                }
                for field in (
                    "name",
                    "industry",
                    "website",
                    "business_email",
                    "business_phone",
                    "city",
                    "state_region",
                    "country_code",
                    "address",
                    "description",
                    "relationship_status",
                    "status",
                ):
                    val = getattr(payload, field)
                    if val is not None:
                        setattr(emp, field, val)
                if payload.name is not None:
                    emp.normalized_name = _normalize_employer_name(payload.name)
                emp.updated_by_user_id = identity.user_id
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="employer",
                    entity_id=emp.id,
                    actor_user_id=identity.user_id,
                    action="employer_updated",
                    previous_value=prev,
                    new_value={
                        "name": emp.name,
                        "relationship_status": emp.relationship_status,
                        "status": emp.status,
                    },
                )
                await db.flush()
                await db.refresh(emp)
                return await self._build_employer_item(db, emp, include_contacts=True)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to update employer.")

    async def create_employer_contact(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        employer_id: UUID,
        payload: EmployerContactCreateRequest,
    ) -> EmployerContactItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.employer.manage",
                resource_type="placement_employer",
                resource_id=employer_id,
            )
            try:
                emp = (
                    await db.execute(
                        select(PlacementEmployer)
                        .where(
                            PlacementEmployer.tenant_id == tenant_context.tenant_id,
                            PlacementEmployer.id == employer_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if emp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_EMPLOYER_NOT_FOUND",
                        title="Employer not found",
                        detail="Placement employer record was not found.",
                    )
                contact = PlacementEmployerContact(
                    tenant_id=tenant_context.tenant_id,
                    employer_id=employer_id,
                    full_name=payload.full_name,
                    designation=payload.designation,
                    email=payload.email,
                    normalized_email=payload.email.lower() if payload.email else None,
                    phone=payload.phone,
                    is_primary=payload.is_primary,
                    status="active",
                    notes=payload.notes,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(contact)
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="employer_contact",
                    entity_id=contact.id,
                    actor_user_id=identity.user_id,
                    action="employer_contact_created",
                    new_value={"employer_id": str(employer_id), "full_name": contact.full_name},
                )
                await db.flush()
                await db.refresh(contact)
                return _serialize_contact(contact)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to add employer contact.")

    async def update_employer_contact(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        contact_id: UUID,
        payload: EmployerContactUpdateRequest,
    ) -> EmployerContactItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.employer.manage",
                resource_type="placement_employer_contact",
                resource_id=contact_id,
            )
            try:
                contact = (
                    await db.execute(
                        select(PlacementEmployerContact)
                        .where(
                            PlacementEmployerContact.tenant_id == tenant_context.tenant_id,
                            PlacementEmployerContact.id == contact_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if contact is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_CONTACT_NOT_FOUND",
                        title="Contact not found",
                        detail="Employer contact record was not found.",
                    )
                for field in (
                    "full_name",
                    "designation",
                    "email",
                    "phone",
                    "is_primary",
                    "status",
                    "notes",
                ):
                    val = getattr(payload, field)
                    if val is not None:
                        setattr(contact, field, val)
                if payload.email is not None:
                    contact.normalized_email = payload.email.lower()
                contact.updated_by_user_id = identity.user_id
                await db.flush()
                await db.refresh(contact)
                return _serialize_contact(contact)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to update employer contact.")

    # ------------------------------------------------------------------
    # Opportunities
    # ------------------------------------------------------------------

    async def list_opportunities(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        employer_id: UUID | None = None,
        opportunity_type: str | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> OpportunityListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            if not has_perm(identity, "placement.opportunity.view") and not has_perm(
                identity, "placement.self.view"
            ):
                await require_placement_perm(
                    self._db_manager, identity=identity, permission="placement.opportunity.view"
                )

            conds = [
                PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                *opportunity_visibility_conditions(identity=identity),
            ]
            if status_filter:
                conds.append(PlacementOpportunity.status == status_filter)
            if employer_id:
                conds.append(PlacementOpportunity.employer_id == employer_id)
            if opportunity_type:
                conds.append(PlacementOpportunity.opportunity_type == opportunity_type)
            if q and q.strip():
                like_q = f"%{q.strip()}%"
                conds.append(
                    or_(
                        PlacementOpportunity.title.ilike(like_q),
                        PlacementOpportunity.opportunity_code.ilike(like_q),
                    )
                )

            total = int(
                (
                    await db.execute(select(func.count(PlacementOpportunity.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementOpportunity)
                        .where(*conds)
                        .order_by(PlacementOpportunity.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_opportunity_item(db, r) for r in rows]
            return OpportunityListResponse(items=items, total=total, limit=limit, offset=offset)

    async def get_opportunity(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        opportunity_id: UUID,
    ) -> OpportunityItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            if not has_perm(identity, "placement.opportunity.view") and not has_perm(
                identity, "placement.self.view"
            ):
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="placement.opportunity.view",
                    resource_type="placement_opportunity",
                    resource_id=opportunity_id,
                )
            opp = (
                await db.execute(
                    select(PlacementOpportunity).where(
                        PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                        PlacementOpportunity.id == opportunity_id,
                        *opportunity_visibility_conditions(identity=identity),
                    )
                )
            ).scalar_one_or_none()
            if opp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                    title="Opportunity not found",
                    detail="Placement opportunity was not found.",
                )
            return await self._build_opportunity_item(db, opp)

    async def create_opportunity(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: OpportunityCreateRequest,
    ) -> OpportunityItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.opportunity.manage"
            )
            try:
                emp = (
                    await db.execute(
                        select(PlacementEmployer)
                        .where(
                            PlacementEmployer.tenant_id == tenant_context.tenant_id,
                            PlacementEmployer.id == payload.employer_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                if emp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_EMPLOYER_NOT_FOUND",
                        title="Employer not found",
                        detail="Employer does not exist in this university.",
                    )
                dept_ids = list(payload.eligible_department_ids)
                if payload.department_id is not None and payload.department_id not in dept_ids:
                    dept_ids.append(payload.department_id)
                await self._validate_dept_and_program_refs(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    academic_year_id=payload.academic_year_id,
                    department_ids=dept_ids,
                    program_ids=payload.eligible_program_ids,
                )

                code = await allocate_placement_code(
                    db, tenant_id=tenant_context.tenant_id, counter_type="opportunity"
                )
                opp = PlacementOpportunity(
                    tenant_id=tenant_context.tenant_id,
                    opportunity_code=code,
                    employer_id=payload.employer_id,
                    academic_year_id=payload.academic_year_id,
                    department_id=payload.department_id,
                    title=payload.title,
                    description=payload.description,
                    opportunity_type=payload.opportunity_type,
                    work_mode=payload.work_mode,
                    location=payload.location,
                    required_skills_json=payload.required_skills,
                    eligible_department_ids_json=[str(x) for x in payload.eligible_department_ids],
                    eligible_program_ids_json=[str(x) for x in payload.eligible_program_ids],
                    eligible_cohorts_json=payload.eligible_cohorts,
                    min_cgpa=payload.min_cgpa,
                    min_percentage_score=payload.min_percentage_score,
                    max_active_backlogs=payload.max_active_backlogs,
                    compensation_amount=payload.compensation_amount,
                    compensation_currency=payload.compensation_currency,
                    compensation_interval=payload.compensation_interval,
                    vacancy_count=payload.vacancy_count,
                    applications_open_at=payload.applications_open_at,
                    applications_close_at=payload.applications_close_at,
                    status="draft",
                    criteria_version=1,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(opp)
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="opportunity",
                    entity_id=opp.id,
                    actor_user_id=identity.user_id,
                    action="opportunity_created",
                    new_value={
                        "opportunity_code": opp.opportunity_code,
                        "title": opp.title,
                        "status": opp.status,
                    },
                )
                await db.flush()
                await db.refresh(opp)
                return await self._build_opportunity_item(db, opp)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to create opportunity.")

    async def update_opportunity(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        opportunity_id: UUID,
        payload: OpportunityUpdateRequest,
    ) -> OpportunityItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.opportunity.manage",
                resource_type="placement_opportunity",
                resource_id=opportunity_id,
            )
            try:
                opp = (
                    await db.execute(
                        select(PlacementOpportunity)
                        .where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == opportunity_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if opp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                        title="Opportunity not found",
                        detail="Placement opportunity was not found.",
                    )
                if opp.status in ("cancelled", "archived"):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_OPPORTUNITY_IMMUTABLE",
                        title="Opportunity is terminal",
                        detail="Cancelled or archived opportunities cannot be modified.",
                    )

                dept_ids = list(payload.eligible_department_ids or [])
                if payload.department_id is not None and payload.department_id not in dept_ids:
                    dept_ids.append(payload.department_id)
                await self._validate_dept_and_program_refs(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    academic_year_id=payload.academic_year_id,
                    department_ids=dept_ids,
                    program_ids=payload.eligible_program_ids,
                )

                prev_ver = opp.criteria_version
                for field in (
                    "academic_year_id",
                    "department_id",
                    "title",
                    "description",
                    "opportunity_type",
                    "work_mode",
                    "location",
                    "min_cgpa",
                    "min_percentage_score",
                    "max_active_backlogs",
                    "compensation_amount",
                    "compensation_currency",
                    "compensation_interval",
                    "vacancy_count",
                    "applications_open_at",
                    "applications_close_at",
                ):
                    val = getattr(payload, field)
                    if val is not None:
                        setattr(opp, field, val)
                if payload.required_skills is not None:
                    opp.required_skills_json = payload.required_skills
                if payload.eligible_department_ids is not None:
                    opp.eligible_department_ids_json = [
                        str(x) for x in payload.eligible_department_ids
                    ]
                if payload.eligible_program_ids is not None:
                    opp.eligible_program_ids_json = [str(x) for x in payload.eligible_program_ids]
                if payload.eligible_cohorts is not None:
                    opp.eligible_cohorts_json = payload.eligible_cohorts

                if opp.applications_close_at <= opp.applications_open_at:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="PLACEMENT_INVALID_WINDOW",
                        title="Invalid application window",
                        detail="applications_close_at must be later than applications_open_at.",
                    )
                opp.updated_by_user_id = identity.user_id
                await db.flush()
                await db.refresh(opp)
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="opportunity",
                    entity_id=opp.id,
                    actor_user_id=identity.user_id,
                    action="opportunity_updated",
                    previous_value={"criteria_version": prev_ver},
                    new_value={
                        "criteria_version": opp.criteria_version,
                        "vacancy_count": opp.vacancy_count,
                    },
                )
                await db.flush()
                return await self._build_opportunity_item(db, opp)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to update opportunity.")

    async def transition_opportunity(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        opportunity_id: UUID,
        payload: OpportunityTransitionRequest,
    ) -> OpportunityItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.opportunity.manage",
                resource_type="placement_opportunity",
                resource_id=opportunity_id,
            )
            try:
                opp = (
                    await db.execute(
                        select(PlacementOpportunity)
                        .where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == opportunity_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if opp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                        title="Opportunity not found",
                        detail="Placement opportunity was not found.",
                    )
                prev_status = opp.status
                opp.status = payload.target_status
                opp.updated_by_user_id = identity.user_id
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="opportunity",
                    entity_id=opp.id,
                    actor_user_id=identity.user_id,
                    action="opportunity_status_changed",
                    previous_value={"status": prev_status},
                    new_value={"status": opp.status},
                    reason=payload.reason,
                )
                await db.flush()
                await db.refresh(opp)
                return await self._build_opportunity_item(db, opp)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to transition opportunity.")

    # ------------------------------------------------------------------
    # Placement Drives
    # ------------------------------------------------------------------

    async def _sync_drive_opportunities(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        drive: PlacementDrive,
        opportunity_ids: list[UUID],
        actor_user_id: UUID,
    ) -> None:
        unique_ids = list(dict.fromkeys(opportunity_ids))
        if unique_ids:
            opps = (
                (
                    await db.execute(
                        select(PlacementOpportunity).where(
                            PlacementOpportunity.tenant_id == tenant_id,
                            PlacementOpportunity.id.in_(unique_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if len(opps) != len(unique_ids):
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                    title="Opportunity not found",
                    detail="One or more opportunities do not exist in this university.",
                )
            for opp in opps:
                if drive.employer_id is not None and opp.employer_id != drive.employer_id:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_DRIVE_EMPLOYER_MISMATCH",
                        title="Employer mismatch",
                        detail=(
                            "Linked opportunity belongs to a different employer than this drive."
                        ),
                    )

        existing = (
            (
                await db.execute(
                    select(PlacementDriveOpportunity).where(
                        PlacementDriveOpportunity.tenant_id == tenant_id,
                        PlacementDriveOpportunity.drive_id == drive.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_map = {e.opportunity_id: e for e in existing}

        for opp_id in unique_ids:
            if opp_id not in existing_map:
                db.add(
                    PlacementDriveOpportunity(
                        tenant_id=tenant_id,
                        drive_id=drive.id,
                        opportunity_id=opp_id,
                        created_by_user_id=actor_user_id,
                    )
                )
        # Removal via API is disallowed once applications exist on a drive-opp pair
        for opp_id in existing_map:
            if opp_id not in unique_ids:
                app_exists = (
                    await db.execute(
                        select(PlacementApplication.id).where(
                            PlacementApplication.tenant_id == tenant_id,
                            PlacementApplication.drive_id == drive.id,
                            PlacementApplication.opportunity_id == opp_id,
                        )
                    )
                ).scalar_one_or_none()
                if app_exists is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_DRIVE_OPPORTUNITY_HAS_APPS",
                        title="Opportunity in active use",
                        detail="Cannot unlink an opportunity that already has drive applications.",
                    )

    async def list_drives(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> DriveListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            if not has_perm(identity, "placement.drive.view") and not has_perm(
                identity, "placement.self.view"
            ):
                await require_placement_perm(
                    self._db_manager, identity=identity, permission="placement.drive.view"
                )

            conds = [
                PlacementDrive.tenant_id == tenant_context.tenant_id,
                *drive_visibility_conditions(identity=identity),
            ]
            if status_filter:
                conds.append(PlacementDrive.status == status_filter)

            total = int(
                (await db.execute(select(func.count(PlacementDrive.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementDrive)
                        .where(*conds)
                        .order_by(PlacementDrive.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_drive_item(db, r, identity=identity) for r in rows]
            return DriveListResponse(items=items, total=total, limit=limit, offset=offset)

    async def get_drive(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        drive_id: UUID,
    ) -> DriveItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            if not has_perm(identity, "placement.drive.view") and not has_perm(
                identity, "placement.self.view"
            ):
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="placement.drive.view",
                    resource_type="placement_drive",
                    resource_id=drive_id,
                )
            drv = (
                await db.execute(
                    select(PlacementDrive).where(
                        PlacementDrive.tenant_id == tenant_context.tenant_id,
                        PlacementDrive.id == drive_id,
                        *drive_visibility_conditions(identity=identity),
                    )
                )
            ).scalar_one_or_none()
            if drv is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_DRIVE_NOT_FOUND",
                    title="Placement drive not found",
                    detail="Placement drive was not found.",
                )
            return await self._build_drive_item(db, drv, identity=identity)

    async def create_drive(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: DriveCreateRequest,
    ) -> DriveItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.drive.manage"
            )
            try:
                if payload.employer_id is not None:
                    emp = (
                        await db.execute(
                            select(PlacementEmployer.id).where(
                                PlacementEmployer.tenant_id == tenant_context.tenant_id,
                                PlacementEmployer.id == payload.employer_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if emp is None:
                        raise CampusOSError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            code="PLACEMENT_EMPLOYER_NOT_FOUND",
                            title="Employer not found",
                            detail="Referenced employer does not exist in this university.",
                        )
                await self._validate_dept_and_program_refs(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    academic_year_id=payload.academic_year_id,
                    department_ids=payload.participating_department_ids,
                    program_ids=payload.participating_program_ids,
                )

                code = await allocate_placement_code(
                    db, tenant_id=tenant_context.tenant_id, counter_type="drive"
                )
                drv = PlacementDrive(
                    tenant_id=tenant_context.tenant_id,
                    drive_code=code,
                    employer_id=payload.employer_id,
                    academic_year_id=payload.academic_year_id,
                    name=payload.name,
                    description=payload.description,
                    application_open_at=payload.application_open_at,
                    application_close_at=payload.application_close_at,
                    drive_start_date=payload.drive_start_date,
                    drive_end_date=payload.drive_end_date,
                    instructions=payload.instructions,
                    participating_department_ids_json=[
                        str(x) for x in payload.participating_department_ids
                    ],
                    participating_program_ids_json=[
                        str(x) for x in payload.participating_program_ids
                    ],
                    eligible_cohorts_json=payload.eligible_cohorts,
                    min_cgpa_override=payload.min_cgpa_override,
                    min_percentage_override=payload.min_percentage_override,
                    max_backlogs_override=payload.max_backlogs_override,
                    status="draft",
                    criteria_version=1,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(drv)
                await db.flush()
                if payload.opportunity_ids:
                    await self._sync_drive_opportunities(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        drive=drv,
                        opportunity_ids=payload.opportunity_ids,
                        actor_user_id=identity.user_id,
                    )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="drive",
                    entity_id=drv.id,
                    actor_user_id=identity.user_id,
                    action="drive_created",
                    new_value={
                        "drive_code": drv.drive_code,
                        "name": drv.name,
                        "status": drv.status,
                    },
                )
                await db.flush()
                await db.refresh(drv)
                return await self._build_drive_item(db, drv, identity=identity)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to create placement drive.")

    async def update_drive(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        drive_id: UUID,
        payload: DriveUpdateRequest,
    ) -> DriveItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.drive.manage",
                resource_type="placement_drive",
                resource_id=drive_id,
            )
            try:
                drv = (
                    await db.execute(
                        select(PlacementDrive)
                        .where(
                            PlacementDrive.tenant_id == tenant_context.tenant_id,
                            PlacementDrive.id == drive_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if drv is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_DRIVE_NOT_FOUND",
                        title="Placement drive not found",
                        detail="Placement drive was not found.",
                    )
                if drv.status in ("completed", "cancelled", "archived"):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_DRIVE_TERMINAL",
                        title="Drive is terminal",
                        detail="Completed, cancelled, or archived drives cannot be edited.",
                    )

                await self._validate_dept_and_program_refs(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    department_ids=payload.participating_department_ids,
                    program_ids=payload.participating_program_ids,
                )
                for field in (
                    "name",
                    "description",
                    "application_open_at",
                    "application_close_at",
                    "drive_start_date",
                    "drive_end_date",
                    "instructions",
                    "min_cgpa_override",
                    "min_percentage_override",
                    "max_backlogs_override",
                ):
                    val = getattr(payload, field)
                    if val is not None:
                        setattr(drv, field, val)
                if payload.participating_department_ids is not None:
                    drv.participating_department_ids_json = [
                        str(x) for x in payload.participating_department_ids
                    ]
                if payload.participating_program_ids is not None:
                    drv.participating_program_ids_json = [
                        str(x) for x in payload.participating_program_ids
                    ]
                if payload.eligible_cohorts is not None:
                    drv.eligible_cohorts_json = payload.eligible_cohorts
                if payload.opportunity_ids is not None:
                    await self._sync_drive_opportunities(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        drive=drv,
                        opportunity_ids=payload.opportunity_ids,
                        actor_user_id=identity.user_id,
                    )
                if drv.application_close_at <= drv.application_open_at:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="PLACEMENT_INVALID_WINDOW",
                        title="Invalid drive window",
                        detail="application_close_at must be later than application_open_at.",
                    )
                drv.updated_by_user_id = identity.user_id
                await db.flush()
                await db.refresh(drv)
                return await self._build_drive_item(db, drv, identity=identity)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to update placement drive.")

    async def transition_drive(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        drive_id: UUID,
        payload: DriveTransitionRequest,
    ) -> DriveItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.drive.manage",
                resource_type="placement_drive",
                resource_id=drive_id,
            )
            try:
                drv = (
                    await db.execute(
                        select(PlacementDrive)
                        .where(
                            PlacementDrive.tenant_id == tenant_context.tenant_id,
                            PlacementDrive.id == drive_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if drv is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_DRIVE_NOT_FOUND",
                        title="Placement drive not found",
                        detail="Placement drive was not found.",
                    )
                prev_status = drv.status
                drv.status = payload.target_status
                drv.updated_by_user_id = identity.user_id
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="drive",
                    entity_id=drv.id,
                    actor_user_id=identity.user_id,
                    action="drive_status_changed",
                    previous_value={"status": prev_status},
                    new_value={"status": drv.status},
                    reason=payload.reason,
                )
                await db.flush()
                await db.refresh(drv)
                return await self._build_drive_item(db, drv, identity=identity)
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to transition placement drive."
                )

    # ------------------------------------------------------------------
    # Reporting & Audit Trail
    # ------------------------------------------------------------------

    async def get_summary_report(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
    ) -> PlacementSummaryResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = resolve_placement_scope_or_403(identity, "placement.report.view")

            tid = tenant_context.tenant_id
            opp_conds = [
                PlacementOpportunity.tenant_id == tid,
                PlacementOpportunity.status == "open",
                *(
                    opportunity_visibility_conditions(identity=identity)
                    if not scope.institution_wide
                    else []
                ),
            ]
            drv_conds = [
                PlacementDrive.tenant_id == tid,
                PlacementDrive.status.in_(["scheduled", "open", "in_progress"]),
                *(
                    drive_visibility_conditions(identity=identity)
                    if not scope.institution_wide
                    else []
                ),
            ]
            emp_conds = [
                PlacementEmployer.tenant_id == tid,
                PlacementEmployer.status == "active",
            ]
            if not scope.institution_wide:
                dept_list = list(scope.department_ids)
                if not dept_list:
                    emp_conds.append(or_(False))
                else:
                    emp_conds.append(
                        or_(
                            exists(
                                select(PlacementOpportunity.id).where(
                                    PlacementOpportunity.tenant_id == tid,
                                    PlacementOpportunity.employer_id == PlacementEmployer.id,
                                    *opportunity_visibility_conditions(identity=identity),
                                )
                            ),
                            exists(
                                select(PlacementDrive.id).where(
                                    PlacementDrive.tenant_id == tid,
                                    PlacementDrive.employer_id == PlacementEmployer.id,
                                    *drive_visibility_conditions(identity=identity),
                                )
                            ),
                            exists(
                                select(PlacementApplication.id)
                                .join(
                                    PlacementOpportunity,
                                    and_(
                                        PlacementOpportunity.tenant_id
                                        == PlacementApplication.tenant_id,
                                        PlacementOpportunity.id
                                        == PlacementApplication.opportunity_id,
                                    ),
                                )
                                .where(
                                    PlacementApplication.tenant_id == tid,
                                    PlacementOpportunity.employer_id == PlacementEmployer.id,
                                    PlacementApplication.department_id.in_(dept_list),
                                )
                            ),
                        )
                    )

            active_emp = int(
                (
                    await db.execute(select(func.count(PlacementEmployer.id)).where(*emp_conds))
                ).scalar_one()
            )
            open_opps = int(
                (
                    await db.execute(select(func.count(PlacementOpportunity.id)).where(*opp_conds))
                ).scalar_one()
            )
            active_drives = int(
                (
                    await db.execute(select(func.count(PlacementDrive.id)).where(*drv_conds))
                ).scalar_one()
            )

            app_conds = [PlacementApplication.tenant_id == tid]
            out_conds = [PlacementOutcome.tenant_id == tid]
            dept_conds = [Department.tenant_id == tid]
            if not scope.institution_wide:
                dept_list = list(scope.department_ids)
                app_conds.append(PlacementApplication.department_id.in_(dept_list))
                out_conds.append(PlacementOutcome.department_id.in_(dept_list))
                dept_conds.append(Department.id.in_(dept_list))

            apps = (
                await db.execute(
                    select(
                        PlacementApplication.id,
                        PlacementApplication.department_id,
                        PlacementApplication.status,
                    ).where(*app_conds)
                )
            ).all()

            outcomes = (
                await db.execute(
                    select(
                        PlacementOutcome.department_id,
                        PlacementOutcome.outcome_category,
                        PlacementOutcome.verification_status,
                    ).where(*out_conds)
                )
            ).all()

            depts = (
                (
                    await db.execute(
                        select(Department).where(*dept_conds).order_by(Department.code.asc())
                    )
                )
                .scalars()
                .all()
            )

            shortlisted_states = {
                "shortlisted",
                "selected",
                "offer_issued",
                "offer_accepted",
                "placed",
            }
            accepted_states = {"offer_accepted", "placed"}

            dept_map: dict[UUID, dict[str, int]] = {
                d.id: {
                    "apps": 0,
                    "shortlisted": 0,
                    "accepted": 0,
                    "verified": 0,
                }
                for d in depts
            }

            for row in apps:
                bucket = dept_map.get(row.department_id)
                if bucket is not None:
                    bucket["apps"] += 1
                    if row.status in shortlisted_states:
                        bucket["shortlisted"] += 1
                    if row.status in accepted_states:
                        bucket["accepted"] += 1

            verified_placements = 0
            verified_internships = 0
            for out in outcomes:
                if out.verification_status == "verified":
                    if out.outcome_category == "internship":
                        verified_internships += 1
                    else:
                        verified_placements += 1
                    bucket = dept_map.get(out.department_id)
                    if bucket is not None:
                        bucket["verified"] += 1

            offers_issued = int(
                (
                    await db.execute(
                        select(func.count(PlacementOffer.id))
                        .join(
                            PlacementApplication,
                            and_(
                                PlacementApplication.tenant_id == PlacementOffer.tenant_id,
                                PlacementApplication.id == PlacementOffer.application_id,
                            ),
                        )
                        .where(
                            PlacementOffer.tenant_id == tid,
                            *(
                                [PlacementApplication.department_id.in_(list(scope.department_ids))]
                                if not scope.institution_wide
                                else []
                            ),
                        )
                    )
                ).scalar_one()
            )
            offers_accepted = int(
                (
                    await db.execute(
                        select(func.count(PlacementOffer.id))
                        .join(
                            PlacementApplication,
                            and_(
                                PlacementApplication.tenant_id == PlacementOffer.tenant_id,
                                PlacementApplication.id == PlacementOffer.application_id,
                            ),
                        )
                        .where(
                            PlacementOffer.tenant_id == tid,
                            PlacementOffer.status.in_(["accepted", "verified_placed"]),
                            *(
                                [PlacementApplication.department_id.in_(list(scope.department_ids))]
                                if not scope.institution_wide
                                else []
                            ),
                        )
                    )
                ).scalar_one()
            )

            return PlacementSummaryResponse(
                active_employers=active_emp,
                open_opportunities=open_opps,
                active_drives=active_drives,
                total_applications=len(apps),
                shortlisted_applications=sum(1 for r in apps if r.status in shortlisted_states),
                offers_issued=offers_issued,
                offers_accepted=offers_accepted,
                verified_placements=verified_placements,
                verified_internships=verified_internships,
                department_breakdown=[
                    PlacementDepartmentBreakdownItem(
                        department_id=d.id,
                        department_code=d.code,
                        department_name=d.name,
                        total_applications=dept_map[d.id]["apps"],
                        shortlisted_count=dept_map[d.id]["shortlisted"],
                        offers_accepted=dept_map[d.id]["accepted"],
                        verified_placements=dept_map[d.id]["verified"],
                    )
                    for d in depts
                ],
            )

    async def list_audit_events(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        entity_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PlacementAuditListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = resolve_placement_scope_or_403(identity, "placement.report.view")
            if not scope.institution_wide:
                # Dept heads get aggregate dept reports; audit feed needs INSTITUTION scope
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="audit.view",
                    resource_type="placement_audit",
                )
            conds = [PlacementAuditEvent.tenant_id == tenant_context.tenant_id]
            if entity_type:
                conds.append(PlacementAuditEvent.entity_type == entity_type)
            total = int(
                (
                    await db.execute(select(func.count(PlacementAuditEvent.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                await db.execute(
                    select(PlacementAuditEvent, User.full_name)
                    .outerjoin(User, User.id == PlacementAuditEvent.actor_user_id)
                    .where(*conds)
                    .order_by(PlacementAuditEvent.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return PlacementAuditListResponse(
                items=[
                    PlacementAuditEventItem(
                        id=ev.id,
                        entity_type=ev.entity_type,
                        entity_id=ev.entity_id,
                        actor_user_id=ev.actor_user_id,
                        actor_name=actor_name,
                        action=ev.action,
                        previous_value_json=ev.previous_value_json,
                        new_value_json=ev.new_value_json,
                        reason=ev.reason,
                        correlation_id=ev.correlation_id,
                        created_at=ev.created_at,
                    )
                    for ev, actor_name in rows
                ],
                total=total,
                limit=limit,
                offset=offset,
            )
