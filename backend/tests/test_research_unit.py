"""Unit tests for Research & Institutional Development Management (`CAMPUSOS-021`)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    PERMISSION_CATALOG,
    RESEARCH_PERMISSION_CATALOG,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
)
from app.modules.research.helpers import (
    has_staff_research_permission,
    raise_research_conflict,
    resolve_research_access,
)
from app.modules.research.projects_service import _ALLOWED_PROJECT_TRANSITIONS
from app.modules.research.schemas import (
    FundingAllocationCreateRequest,
    FundingAwardCreateRequest,
    MilestoneDeliverableSubmitRequest,
    ProjectCreateRequest,
    ProjectStatusTransitionRequest,
    ProjectTeamMemberCreateRequest,
    ProposalCreateRequest,
    ProposalDecisionRequest,
    PublicationAuthorInput,
    PublicationCreateRequest,
    PublicationVerifyRequest,
)


def _identity(
    *bindings: RoleBinding,
    tenant_id: object | None = None,
    user_id: object | None = None,
) -> UserIdentity:
    uid = user_id or uuid4()
    tid = tenant_id or uuid4()
    perms: set[str] = set()
    for b in bindings:
        perms.update(ROLE_PERMISSION_MATRIX[b.role])
    return UserIdentity(
        user_id=uid,  # type: ignore[arg-type]
        tenant_id=tid,  # type: ignore[arg-type]
        email="research-test@alpha.edu",
        roles=tuple(bindings),
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(perms),
    )


def test_research_permission_catalog_and_role_matrix() -> None:
    expected = {
        "research.project.view",
        "research.project.create",
        "research.project.update",
        "research.project.manage",
        "research.team.view",
        "research.team.manage",
        "research.proposal.view",
        "research.proposal.submit",
        "research.proposal.review",
        "research.proposal.decide",
        "research.funding.view",
        "research.funding.manage",
        "research.milestone.view",
        "research.milestone.submit",
        "research.milestone.manage",
        "research.publication.view",
        "research.publication.manage",
        "research.publication.verify",
        "research.report.view",
    }
    assert {p.code for p in RESEARCH_PERMISSION_CATALOG} == expected
    assert expected <= {p.code for p in PERMISSION_CATALOG}

    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN] if p.startswith("research.")
    } == expected
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.RESEARCH_COORDINATOR] if p.startswith("research.")
    } == expected
    assert "audit.view" in ROLE_PERMISSION_MATRIX[RoleKey.RESEARCH_COORDINATOR]
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD] if p.startswith("research.")
    } == expected

    assert {p for p in ROLE_PERMISSION_MATRIX[RoleKey.FACULTY] if p.startswith("research.")} == {
        "research.project.view",
        "research.project.create",
        "research.project.update",
        "research.team.view",
        "research.proposal.view",
        "research.proposal.submit",
        "research.funding.view",
        "research.milestone.view",
        "research.milestone.submit",
        "research.publication.view",
        "research.publication.manage",
    }
    assert {p for p in ROLE_PERMISSION_MATRIX[RoleKey.STUDENT] if p.startswith("research.")} == {
        "research.project.view",
        "research.team.view",
        "research.proposal.view",
        "research.milestone.view",
        "research.publication.view",
    }
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.FINANCE_STAFF] if p.startswith("research.")
    } == {"research.funding.view"}

    for unrelated in (
        RoleKey.REGISTRAR,
        RoleKey.HR_STAFF,
        RoleKey.EXAM_CONTROLLER,
        RoleKey.PLACEMENT_STAFF,
        RoleKey.LIBRARIAN,
        RoleKey.HOSTEL_WARDEN,
        RoleKey.TRANSPORT_ADMIN,
        RoleKey.LAB_MANAGER,
        RoleKey.STUDENT_SUPPORT_STAFF,
        RoleKey.MAINTENANCE_STAFF,
        RoleKey.PARENT_GUARDIAN,
        RoleKey.PLATFORM_SUPER_ADMIN,
    ):
        assert {p for p in ROLE_PERMISSION_MATRIX[unrelated] if p.startswith("research.")} == set()


def test_research_scope_isolation_and_no_cross_binding_combination() -> None:
    tid = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    hod_cs = _identity(
        RoleBinding(
            role=RoleKey.DEPARTMENT_HEAD,
            scope_type=PermissionScope.DEPARTMENT,
            scope_id=dept_cs,
        ),
        tenant_id=tid,
    )
    assert evaluate_institutional_authorization(
        identity=hod_cs,
        permission="research.project.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cs),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod_cs,
        permission="research.project.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_me),
    ).allowed
    assert has_staff_research_permission(hod_cs, "research.proposal.review", dept_cs)
    assert not has_staff_research_permission(hod_cs, "research.proposal.review", dept_me)

    # User holds BOTH (department_head, DEPARTMENT=CS) and (finance_staff, INSTITUTION).
    # Must NOT gain institutional research.project.manage by combining them!
    combined = _identity(
        RoleBinding(
            role=RoleKey.DEPARTMENT_HEAD,
            scope_type=PermissionScope.DEPARTMENT,
            scope_id=dept_cs,
        ),
        RoleBinding(role=RoleKey.FINANCE_STAFF, scope_type=PermissionScope.INSTITUTION),
        tenant_id=tid,
    )
    proj_scope = resolve_research_access(combined, "research.project.manage")
    assert not proj_scope.institution_wide
    assert proj_scope.department_ids == frozenset({dept_cs})
    assert not proj_scope.covers_staff_department(dept_me)
    assert resolve_research_access(combined, "research.funding.view").institution_wide

    # Faculty with DEPARTMENT=CS cannot exercise staff permissions (`research.proposal.review`)
    fac = _identity(
        RoleBinding(role=RoleKey.FACULTY, scope_type=PermissionScope.DEPARTMENT, scope_id=dept_cs),
        tenant_id=tid,
    )
    fac_proj = resolve_research_access(fac, "research.project.view")
    assert fac_proj.faculty_own_only
    assert not fac_proj.covers_staff_department(dept_cs)
    assert not resolve_research_access(fac, "research.proposal.review").has_access


def test_research_lifecycle_and_dto_validations() -> None:
    assert "submitted" in _ALLOWED_PROJECT_TRANSITIONS["draft"]
    assert "completed" not in _ALLOWED_PROJECT_TRANSITIONS["draft"]
    assert _ALLOWED_PROJECT_TRANSITIONS["completed"] == frozenset()
    assert _ALLOWED_PROJECT_TRANSITIONS["rejected"] == frozenset()
    assert _ALLOWED_PROJECT_TRANSITIONS["cancelled"] == frozenset()

    # Date validation
    with pytest.raises(ValidationError, match="planned_end_date"):
        ProjectCreateRequest(
            title="AI Campus Grid",
            abstract="Distributed microgrid optimization research across university buildings.",
            research_area="Smart Energy",
            department_id=uuid4(),
            start_date=date(2026, 6, 1),
            planned_end_date=date(2026, 5, 1),
        )

    # Reason requirement for suspension/cancellation/rejection
    with pytest.raises(ValidationError, match="requires a clear reason"):
        ProjectStatusTransitionRequest(status="suspended", reason="  ")

    # Proposal budget & currency validations
    prop_ok = ProposalCreateRequest(
        department_id=uuid4(),
        title="Edge Vision Lab",
        abstract="Low-power embedded computer vision framework for automated attendance research.",
        research_area="Computer Vision",
        estimated_budget=Decimal("150000.5"),
        requested_funding_amount=Decimal("100000.00"),
        currency=" inr ",
    )
    assert prop_ok.currency == "INR"
    assert prop_ok.estimated_budget == Decimal("150000.50")

    with pytest.raises(ValidationError, match="requested_funding_amount"):
        ProposalCreateRequest(
            department_id=uuid4(),
            title="Edge Vision Lab",
            abstract=(
                "Low-power embedded computer vision framework for automated attendance research."
            ),
            research_area="Computer Vision",
            estimated_budget=Decimal("50000.00"),
            requested_funding_amount=Decimal("60000.00"),
            currency="INR",
        )

    with pytest.raises(ValidationError, match="2 decimal places"):
        FundingAwardCreateRequest(
            project_id=uuid4(),
            funding_source="DST Seed",
            funding_type="government_grant",
            sponsor_name="Dept of Science",
            award_reference_number="DST-2026-99",
            awarded_amount=Decimal("1000.123"),
            currency="INR",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
        )

    with pytest.raises(ValidationError, match="utilized_amount"):
        FundingAllocationCreateRequest(
            budget_head="equipment",
            allocated_amount=Decimal("10000.00"),
            utilized_amount=Decimal("12000.00"),
        )

    with pytest.raises(ValidationError, match="decision_reason"):
        ProposalDecisionRequest(decision="rejected", decision_reason="no")


def test_team_milestone_and_publication_validations() -> None:
    # External collaborator cannot link internal user_id
    with pytest.raises(ValidationError, match="External collaborators cannot link"):
        ProjectTeamMemberCreateRequest(
            participant_type="external_collaborator",
            role_in_project="external_collaborator",
            user_id=uuid4(),
            external_name="Dr. External",
            external_affiliation="IIT Delhi",
            start_date=date(2026, 2, 1),
        )

    # Student cannot be principal investigator
    with pytest.raises(ValidationError, match="Student team members"):
        ProjectTeamMemberCreateRequest(
            participant_type="student",
            role_in_project="principal_investigator",
            user_id=uuid4(),
            start_date=date(2026, 2, 1),
        )

    # Unsafe local paths and untrusted URLs rejected for milestone evidence
    for bad_ref in (
        "C:\\secret\\report.pdf",
        "/etc/passwd",
        "file:///tmp/deliverable.pdf",
        "https://evil.example/upload.zip",
        "../escape/doc",
    ):
        with pytest.raises(ValidationError, match="Evidence reference"):
            MilestoneDeliverableSubmitRequest(
                deliverable_description="Completed dataset specification benchmark report.",
                evidence_reference_code=bad_ref,
            )

    ok_sub = MilestoneDeliverableSubmitRequest(
        deliverable_description="Completed dataset specification benchmark report.",
        evidence_reference_code="DOC-RES-2026-014",
    )
    assert ok_sub.evidence_reference_code == "DOC-RES-2026-014"

    # Publication DOI normalized & accepted, while verification status never auto-set
    pub = PublicationCreateRequest(
        department_id=uuid4(),
        title="Federated Graph Learning at Campus Scale",
        output_type="journal_article",
        publication_date=date(2026, 4, 15),
        doi="https://doi.org/10.1109/TC.2026.100042",
        authors=[
            PublicationAuthorInput(author_name="Dr. Priya", author_order=1, is_corresponding=True)
        ],
    )
    assert pub.doi == "10.1109/TC.2026.100042"
    assert pub.publication_year == 2026

    with pytest.raises(ValidationError, match="DOI must follow"):
        PublicationCreateRequest(
            department_id=uuid4(),
            title="Bad DOI",
            output_type="journal_article",
            doi="not-a-doi",
            authors=[PublicationAuthorInput(author_name="Dr. Priya", author_order=1)],
        )

    with pytest.raises(ValidationError, match="verification_notes"):
        PublicationVerifyRequest(verification_status="needs_revision", verification_notes=" ")


def test_raise_research_conflict_mapping() -> None:
    class _FakeOrig(Exception):
        def __init__(self, msg: str, constraint_name: str = "", sqlstate: str = "") -> None:
            super().__init__(msg)
            self.constraint_name = constraint_name
            self.sqlstate = sqlstate

    exc_doi = DBAPIError("stmt", {}, _FakeOrig("dup doi", constraint_name="uq_res_pub_tenant_doi"))
    with pytest.raises(CampusOSError) as ei:
        raise_research_conflict(exc_doi, fallback_detail="fallback")
    assert ei.value.status_code == 409
    assert ei.value.code == "RESEARCH_DUPLICATE_DOI"

    exc_perm = DBAPIError(
        "stmt",
        {},
        _FakeOrig("RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.project.manage"),
    )
    with pytest.raises(CampusOSError) as ei2:
        raise_research_conflict(exc_perm, fallback_detail="fallback")
    assert ei2.value.status_code == 403
    assert ei2.value.code == "AUTHORIZATION_DENIED"


def test_maintenance_cli_retention_bounds_and_role_safety() -> None:
    import asyncio

    from app.cli.maintenance import (
        DEFAULT_BATCH_SIZE,
        DEFAULT_RETENTION_DAYS,
        purge_research_consumption,
        validate_purge_args,
    )
    from app.core.config import Settings

    assert DEFAULT_RETENTION_DAYS == 30
    assert DEFAULT_BATCH_SIZE == 1000
    validate_purge_args(retention_days=30, batch_size=1000, max_batches=10)

    with pytest.raises(ValueError, match="retention_days"):
        validate_purge_args(retention_days=0, batch_size=1000, max_batches=10)
    with pytest.raises(ValueError, match="batch_size"):
        validate_purge_args(retention_days=30, batch_size=0, max_batches=10)
    with pytest.raises(ValueError, match="batch_size"):
        validate_purge_args(retention_days=30, batch_size=50001, max_batches=10)
    with pytest.raises(ValueError, match="max_batches"):
        validate_purge_args(retention_days=30, batch_size=100, max_batches=0)

    with pytest.raises(ValueError, match="distinct database roles"):
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL="postgresql+asyncpg://campusos_app:pw@127.0.0.1:5432/campusos_test",
            TEST_MIGRATION_DATABASE_URL=(
                "postgresql+asyncpg://campusos_app:pw@127.0.0.1:5432/campusos_test"
            ),
        )

    # Directly verify maintenance refuses app role even if migration_url points to campusos_app
    bypass_cfg = Settings.model_construct(
        APP_ENV="test",
        DATABASE_URL=None,
        MIGRATION_DATABASE_URL=None,
        TEST_DATABASE_URL=None,
        TEST_MIGRATION_DATABASE_URL=(
            "postgresql+asyncpg://campusos_app:pw@127.0.0.1:5432/campusos_test"
        ),
    )
    with pytest.raises(ValueError, match="campusos_app"):
        asyncio.run(purge_research_consumption(settings=bypass_cfg))
