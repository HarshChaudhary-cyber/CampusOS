"""Unit tests for Communication, Workflows & Analytics RBAC, scopes, and schemas."""

import uuid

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
from app.modules.comms_workflows.analytics_service import AnalyticsService
from app.modules.comms_workflows.helpers import (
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
    assert len(codes) == 14
    assert "comms.announcement.publish" in codes
    assert "workflow.definition.manage" in codes
    assert "analytics.institution.view" in codes

    assert "workflow.definition.manage" in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]
    assert "workflow.definition.manage" not in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    assert "workflow.definition.manage" not in ROLE_PERMISSION_MATRIX[RoleKey.FACULTY]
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

    # Canonical full snapshots include orchestration & reason provenance fields
    inst_id = uuid.uuid4()
    tid = uuid.uuid4()
    def_id = uuid.uuid4()
    req_uid = uuid.uuid4()
    step_id = uuid.uuid4()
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
        status="in_progress",
        current_step_order=1,
        requester_user_id=req_uid,
        requester_membership_id=uuid.uuid4(),
        status_reason="Submitted by coordinator",
        domain_action_status="failed_retryable",
        domain_action_type="research_proposal.approved",
        domain_action_idempotency_key="cwf:test:1",
        domain_action_attempt_count=2,
        domain_action_last_error="[RESEARCH_INVALID_TRANSITION] Submit first.",
    )
    isnap = workflow_instance_audit_snapshot(inst)
    assert isnap["domain_action_status"] == "failed_retryable"
    assert isnap["domain_action_attempt_count"] == 2
    assert isnap["status_reason"] == "Submitted by coordinator"
    assert isnap["completed_at_set"] is False

    task = WorkflowTask(
        id=uuid.uuid4(),
        tenant_id=tid,
        instance_id=inst_id,
        step_id=step_id,
        step_order=1,
        assignment_type="department_role",
        assigned_role_key="department_head",
        status="pending",
        decision_reason="Waiting",
    )
    tsnap = workflow_task_audit_snapshot(task)
    assert tsnap["instance_id"] == str(inst_id)
    assert tsnap["decision_reason"] == "Waiting"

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
