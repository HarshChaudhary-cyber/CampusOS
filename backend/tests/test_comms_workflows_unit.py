"""Unit tests for Communication, Workflows & Analytics RBAC, scopes, and schemas."""

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG,
    COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.comms_workflows.analytics_service import METRIC_DEFINITIONS, AnalyticsService
from app.modules.comms_workflows.helpers import (
    canonical_workflow_timestamp,
    has_cwf_permission,
    resolve_cwf_scope,
    sanitize_domain_action_error,
    workflow_instance_audit_snapshot,
    workflow_task_audit_snapshot,
)
from app.modules.comms_workflows.models import WorkflowInstance, WorkflowTask
from app.modules.comms_workflows.schemas import (
    AnnouncementAudienceInput,
    AnnouncementCreateRequest,
    AttachmentRefItem,
    NotificationDispatchRequest,
    WorkflowDefinitionCreateRequest,
    WorkflowDomainReconcileRequest,
    WorkflowStepInput,
)


def test_cwf_permission_catalog_and_least_privilege_matrix() -> None:
    codes = {p.code for p in COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG}
    assert len(codes) == 15
    assert "comms.announcement.publish" in codes
    assert "workflow.definition.manage" in codes
    assert "workflow.task.manage" in codes
    assert "analytics.institution.view" in codes

    assert "workflow.definition.manage" in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]
    assert "workflow.definition.manage" not in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    assert "workflow.definition.manage" not in ROLE_PERMISSION_MATRIX[RoleKey.FACULTY]
    assert "workflow.task.manage" in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]
    assert "workflow.task.manage" in ROLE_PERMISSION_MATRIX[RoleKey.REGISTRAR]
    assert "workflow.task.manage" in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    for denied_role in (
        RoleKey.FACULTY,
        RoleKey.STUDENT,
        RoleKey.FINANCE_STAFF,
        RoleKey.HR_STAFF,
        RoleKey.EXAM_CONTROLLER,
        RoleKey.PLACEMENT_STAFF,
        RoleKey.STUDENT_SUPPORT_STAFF,
        RoleKey.RESEARCH_COORDINATOR,
        RoleKey.MAINTENANCE_STAFF,
    ):
        assert "workflow.task.manage" not in ROLE_PERMISSION_MATRIX[denied_role]
    assert "analytics.institution.view" not in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    assert "analytics.department.view" in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    assert "analytics.self.view" in ROLE_PERMISSION_MATRIX[RoleKey.STUDENT]
    assert "comms.announcement.manage" not in ROLE_PERMISSION_MATRIX[RoleKey.STUDENT]
    assert COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX.get(RoleKey.PLATFORM_SUPER_ADMIN) is None


def test_cwf_schema_validation_blocks_unsafe_attachments_and_bad_targets() -> None:
    with pytest.raises(ValidationError):
        AttachmentRefItem(ref_code="https://evil.example/a.pdf", label="Bad")
    with pytest.raises(ValidationError):
        AttachmentRefItem(ref_code="../../etc/passwd", label="Traversal")

    ok = AttachmentRefItem(ref_code="ann/2026/circular-01.pdf", label="Circular PDF")
    assert ok.ref_code == "ann/2026/circular-01.pdf"

    with pytest.raises(ValidationError):
        AnnouncementAudienceInput(target_type="department", department_id=None)
    with pytest.raises(ValidationError):
        AnnouncementAudienceInput(target_type="role", role_key="platform_super_admin")
    with pytest.raises(ValidationError):
        AnnouncementCreateRequest(
            title="Dept Circular",
            body="Department notice body.",
            audience_scope="department",
            department_id=None,
        )
    with pytest.raises(ValidationError):
        NotificationDispatchRequest(
            recipient_user_ids=[uuid.uuid4()],
            title="Alert",
            body="Body text",
            action_url="https://phish.example/login",
            dedupe_key="key-1",
        )
    with pytest.raises(ValidationError):
        WorkflowDefinitionCreateRequest(
            definition_key="bad key",
            name="Bad",
            steps=[
                WorkflowStepInput(
                    step_order=1,
                    step_key="s1",
                    name="Step 1",
                    assignment_type="role",
                    assigned_role_key="registrar",
                )
            ],
        )
    with pytest.raises(ValidationError):
        WorkflowDefinitionCreateRequest(
            definition_key="ann-v1",
            name="Non sequential",
            steps=[
                WorkflowStepInput(
                    step_order=2,
                    step_key="s2",
                    name="Step 2",
                    assignment_type="role",
                    assigned_role_key="registrar",
                )
            ],
        )


def test_cwf_scope_and_self_authorization_rules() -> None:
    tid = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    uid = uuid.uuid4()

    hod_cs = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="hod@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]),
    )
    has_pub, inst_wide, depts = resolve_cwf_scope(hod_cs, "comms.announcement.publish")
    assert has_pub and not inst_wide and depts == frozenset({dept_cs})
    assert has_cwf_permission(hod_cs, "comms.announcement.publish", dept_cs)
    assert not has_cwf_permission(hod_cs, "comms.announcement.publish", dept_me)
    assert not has_cwf_permission(hod_cs, "comms.announcement.publish", None)

    student = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="stu@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.STUDENT,
                scope_type=PermissionScope.SELF,
                scope_id=uid,
            ),
        ),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[RoleKey.STUDENT]),
    )
    assert evaluate_institutional_authorization(
        identity=student,
        permission="comms.notification.self",
        target=ResourceTarget(tenant_id=tid, owner_user_id=uid),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="comms.notification.self",
        target=ResourceTarget(tenant_id=tid, owner_user_id=uuid.uuid4()),
    ).allowed


def test_cwf_022r_orchestration_sanitization_snapshots_and_analytics_intersection() -> None:
    # Secret-free error sanitization
    err_campus = CampusOSError(
        status_code=409,
        code="EXAM_MARKS_NOT_VERIFIED",
        title="Marks Required",
        detail="All candidate marks must be verified first.",
    )
    assert sanitize_domain_action_error(err_campus) == (
        "[EXAM_MARKS_NOT_VERIFIED] All candidate marks must be verified first."
    )
    raw_secret_err = RuntimeError("postgresql+asyncpg://user:super_secret_pw@127.0.0.1/db")
    sanitized_raw = sanitize_domain_action_error(raw_secret_err)
    assert "super_secret_pw" not in sanitized_raw
    assert sanitized_raw.startswith("[DOMAIN_ACTION_FAILED]")

    # Reconcile DTO strictness
    rec = WorkflowDomainReconcileRequest(action="approve", comment="Verified")
    assert rec.action == "approve"
    with pytest.raises(ValidationError):
        WorkflowDomainReconcileRequest(action="return_for_correction")  # type: ignore[arg-type]

    # Canonical full snapshots include orchestration, actors, and exact UTC timestamps
    inst_id = uuid.uuid4()
    tid = uuid.uuid4()
    def_id = uuid.uuid4()
    req_uid = uuid.uuid4()
    req_mem_id = uuid.uuid4()
    upd_uid = uuid.uuid4()
    step_id = uuid.uuid4()
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    ts_exec = datetime(2027, 1, 1, 16, 15, 30, 654321, tzinfo=ist_tz)
    ts_comp = datetime(2027, 1, 1, 10, 45, 30, 123456, tzinfo=UTC)
    assert canonical_workflow_timestamp(None) is None
    assert canonical_workflow_timestamp(ts_exec) == "2027-01-01T10:45:30.654321+00:00"
    assert (
        canonical_workflow_timestamp(datetime(2027, 1, 1, 10, 45, 0)) == "2027-01-01T10:45:00+00:00"
    )

    inst = WorkflowInstance(
        id=inst_id,
        tenant_id=tid,
        instance_code="WFI-2026-000010",
        definition_id=def_id,
        definition_version=1,
        target_domain="research",
        entity_type="research_proposal",
        entity_id=uuid.uuid4(),
        title="Grant Approval",
        summary="Research grant proposal summary",
        status="approved",
        current_step_order=1,
        requester_user_id=req_uid,
        requester_membership_id=req_mem_id,
        completed_at=ts_comp,
        updated_by_user_id=upd_uid,
        status_reason="Submitted by coordinator",
        domain_action_status="succeeded",
        domain_action_type="research_proposal.approved",
        domain_action_idempotency_key="cwf:test:1",
        domain_action_attempt_count=2,
        domain_action_last_error=None,
        domain_action_executed_at=ts_exec,
    )
    isnap = workflow_instance_audit_snapshot(inst)
    assert isnap["domain_action_status"] == "succeeded"
    assert isnap["domain_action_attempt_count"] == 2
    assert isnap["status_reason"] == "Submitted by coordinator"
    assert isnap["summary"] == "Research grant proposal summary"
    assert isnap["requester_membership_id"] == str(req_mem_id)
    assert isnap["updated_by_user_id"] == str(upd_uid)
    assert isnap["cancelled_by_user_id"] is None
    assert isnap["completed_at"] == "2027-01-01T10:45:30.123456+00:00"
    assert isnap["domain_action_executed_at"] == "2027-01-01T10:45:30.654321+00:00"
    assert "completed_at_set" not in isnap

    ts_due = datetime(2027, 1, 3, 12, 0, 0, 500000, tzinfo=UTC)
    ts_esc = datetime(2027, 1, 1, 11, 0, 0, 100000, tzinfo=UTC)
    ts_act = datetime(2027, 1, 1, 11, 30, 0, 200000, tzinfo=UTC)
    task = WorkflowTask(
        id=uuid.uuid4(),
        tenant_id=tid,
        instance_id=inst_id,
        step_id=step_id,
        step_order=1,
        assignment_type="department_role",
        assigned_role_key="department_head",
        status="approved",
        due_at=ts_due,
        escalated_at=ts_esc,
        acted_by_user_id=upd_uid,
        acted_at=ts_act,
        decision_reason="Approved",
        created_by_user_id=req_uid,
        updated_by_user_id=upd_uid,
    )
    tsnap = workflow_task_audit_snapshot(task)
    assert tsnap["instance_id"] == str(inst_id)
    assert tsnap["decision_reason"] == "Approved"
    assert tsnap["due_at"] == "2027-01-03T12:00:00.500000+00:00"
    assert tsnap["escalated_at"] == "2027-01-01T11:00:00.100000+00:00"
    assert tsnap["acted_at"] == "2027-01-01T11:30:00.200000+00:00"
    assert tsnap["created_by_user_id"] == str(req_uid)
    assert tsnap["updated_by_user_id"] == str(upd_uid)

    # Cross-department analytics domain intersection never widens beyond domain permission scope
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    multi_dept_hod = UserIdentity(
        user_id=req_uid,
        tenant_id=tid,
        email="multi@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
            RoleBinding(
                role=RoleKey.FACULTY,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_me,
            ),
        ),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD])
        | frozenset(ROLE_PERMISSION_MATRIX[RoleKey.FACULTY]),
    )
    svc = AnalyticsService(None)  # type: ignore[arg-type]
    ok_res, scoped_res = svc._authorized_depts_for_domain_perm(
        multi_dept_hod, "research.report.view", (dept_cs, dept_me)
    )
    assert ok_res and scoped_res == (dept_cs,)
    ok_fin, scoped_fin = svc._authorized_depts_for_domain_perm(
        multi_dept_hod, "finance.report.view", (dept_cs, dept_me)
    )
    assert not ok_fin and scoped_fin == ()


@pytest.mark.asyncio
async def test_cwf_023r3_placement_metric_and_domain_analytics_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify placement outcome status definition, domain permission gating, and scope narrowing."""
    placed_def = next(
        m for m in METRIC_DEFINITIONS if m.key == "placement.verified_outcomes"
    )
    assert "verification_status = 'verified'" in placed_def.formula
    assert "verified_placed" not in placed_def.formula

    tid = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    uid = uuid.uuid4()
    svc = AnalyticsService(None)  # type: ignore[arg-type]

    # 1. Institution analytics WITHOUT comms.announcement.view -> unavailable
    inst_no_ann = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="inst-no-ann@alpha.edu",
        roles=(RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),),
        membership_status="active",
        permissions=frozenset(
            p
            for p in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]
            if p != "comms.announcement.view"
        ),
    )
    ok_ann, ann_depts = svc._authorized_depts_for_domain_perm(
        inst_no_ann, "comms.announcement.view", ()
    )
    assert not ok_ann and ann_depts == ()

    # 2. Institution analytics WITHOUT workflow.report.view
    # (real PLACEMENT_STAFF / STUDENT_SUPPORT_STAFF)
    for role_key in (RoleKey.PLACEMENT_STAFF, RoleKey.STUDENT_SUPPORT_STAFF):
        staff_ident = UserIdentity(
            user_id=uid,
            tenant_id=tid,
            email=f"{role_key.value}@alpha.edu",
            roles=(RoleBinding(role=role_key, scope_type=PermissionScope.INSTITUTION),),
            membership_status="active",
            permissions=frozenset(ROLE_PERMISSION_MATRIX[role_key]),
        )
        ok_wf, wf_depts = svc._authorized_depts_for_domain_perm(
            staff_ident, "workflow.report.view", ()
        )
        assert not ok_wf and wf_depts == ()
        ok_ann_staff, ann_staff_depts = svc._authorized_depts_for_domain_perm(
            staff_ident, "comms.announcement.view", ()
        )
        assert ok_ann_staff and ann_staff_depts == ()

    # 3. Institution analytics + department-only domain role narrows to that department
    narrowed_actor = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="mixed-scope@alpha.edu",
        roles=(
            RoleBinding(role=RoleKey.PLACEMENT_STAFF, scope_type=PermissionScope.INSTITUTION),
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[RoleKey.PLACEMENT_STAFF])
        | frozenset(ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]),
    )
    ok_wf_narrow, wf_narrow_depts = svc._authorized_depts_for_domain_perm(
        narrowed_actor, "workflow.report.view", ()
    )
    assert ok_wf_narrow and wf_narrow_depts == (dept_cs,)

    # 4. Department-scoped analytics (CS) with matching CS vs mismatched ME domain permission
    cs_hod = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="hod-cs@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]),
    )
    assert svc._authorized_depts_for_domain_perm(cs_hod, "comms.announcement.view", (dept_cs,)) == (
        True,
        (dept_cs,),
    )
    assert svc._authorized_depts_for_domain_perm(cs_hod, "workflow.report.view", (dept_cs,)) == (
        True,
        (dept_cs,),
    )
    assert svc._authorized_depts_for_domain_perm(cs_hod, "comms.announcement.view", (dept_me,)) == (
        False,
        (),
    )
    assert svc._authorized_depts_for_domain_perm(cs_hod, "workflow.report.view", (dept_me,)) == (
        False,
        (),
    )

    # 5. Institution-wide authorized admin
    admin_ident = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="admin@alpha.edu",
        roles=(RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]),
    )
    assert svc._authorized_depts_for_domain_perm(admin_ident, "comms.announcement.view", ()) == (
        True,
        (),
    )
    assert svc._authorized_depts_for_domain_perm(admin_ident, "workflow.report.view", ()) == (
        True,
        (),
    )

    # 6. Domain permissions WITHOUT analytics.* permissions -> 403 ANALYTICS_ACCESS_DENIED
    denials: list[str] = []

    async def _fake_denial(*args: object, **kwargs: object) -> None:
        denials.append(str(kwargs.get("action", "")))

    monkeypatch.setattr(
        "app.modules.comms_workflows.analytics_service.record_authz_denial",
        _fake_denial,
    )
    domain_only = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="domain-only@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
        membership_status="active",
        permissions=frozenset({"comms.announcement.view", "workflow.report.view"}),
    )
    with pytest.raises(CampusOSError) as exc_info:
        await svc.get_dashboard(
            tenant_context=type("TC", (), {"tenant_id": tid, "tenant_slug": "alpha"})(),  # type: ignore[arg-type]
            identity=domain_only,
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "ANALYTICS_ACCESS_DENIED"
    assert denials == ["analytics.dashboard.denied"]
