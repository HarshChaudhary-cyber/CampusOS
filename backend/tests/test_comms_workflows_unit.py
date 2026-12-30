"""Unit tests for Communication, Workflows & Analytics RBAC, scopes, and schemas."""

import uuid

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG,
    COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.comms_workflows.helpers import has_cwf_permission, resolve_cwf_scope
from app.modules.comms_workflows.schemas import (
    AnnouncementAudienceInput,
    AnnouncementCreateRequest,
    AttachmentRefItem,
    NotificationDispatchRequest,
    WorkflowDefinitionCreateRequest,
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
