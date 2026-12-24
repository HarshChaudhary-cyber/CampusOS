import uuid

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    evaluate_platform_authorization,
)


def test_deny_by_default_without_active_institutional_context() -> None:
    uid = uuid.uuid4()
    identity = UserIdentity(
        user_id=uid,
        tenant_id=None,
        email="user@campus.edu",
        roles=(RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),),
        membership_status="none_selected",
    )
    dec = evaluate_institutional_authorization(identity=identity, permission="institution.view")
    assert not dec.allowed


def test_department_and_course_and_self_scope_isolation() -> None:
    uid = uuid.uuid4()
    other_uid = uuid.uuid4()
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_ee = uuid.uuid4()
    course_101 = uuid.uuid4()
    course_202 = uuid.uuid4()

    # Department Head scoped strictly to dept_cs
    hod = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="hod@campus.edu",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
        membership_status="active",
    )
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="department.view",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cs),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="department.view",
        target=ResourceTarget(tenant_id=tid, department_id=dept_ee),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="department.manage",
        target=ResourceTarget(tenant_id=other_tid, department_id=dept_cs),
    ).allowed

    # Faculty scoped strictly to course_101
    faculty = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="prof@campus.edu",
        roles=(
            RoleBinding(
                role=RoleKey.FACULTY,
                scope_type=PermissionScope.COURSE,
                scope_id=course_101,
            ),
        ),
        membership_status="active",
    )
    assert evaluate_institutional_authorization(
        identity=faculty,
        permission="course.resource.view",
        target=ResourceTarget(tenant_id=tid, course_id=course_101),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=faculty,
        permission="course.resource.view",
        target=ResourceTarget(tenant_id=tid, course_id=course_202),
    ).allowed

    # Student scoped strictly to SELF
    student = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="student@campus.edu",
        roles=(
            RoleBinding(
                role=RoleKey.STUDENT,
                scope_type=PermissionScope.SELF,
                scope_id=uid,
            ),
        ),
        membership_status="active",
    )
    assert evaluate_institutional_authorization(
        identity=student,
        permission="student.self.view",
        target=ResourceTarget(tenant_id=tid, owner_user_id=uid),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="student.self.view",
        target=ResourceTarget(tenant_id=tid, owner_user_id=other_uid),
    ).allowed


def test_platform_and_institutional_privileges_never_cross() -> None:
    uid = uuid.uuid4()
    tid = uuid.uuid4()

    uni_admin = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="uadmin@campus.edu",
        roles=(RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),),
        membership_status="active",
        platform_roles=(),
        platform_permissions=frozenset(),
    )
    assert not evaluate_platform_authorization(
        identity=uni_admin, permission="platform.tenant.view"
    ).allowed

    platform_ops = UserIdentity(
        user_id=uid,
        tenant_id=None,
        email="ops@campusos.in",
        roles=(),
        membership_status="none_assigned",
        platform_roles=(RoleKey.PLATFORM_SUPER_ADMIN,),
        platform_permissions=frozenset({"platform.tenant.view", "platform.audit.view"}),
    )
    assert evaluate_platform_authorization(
        identity=platform_ops, permission="platform.tenant.view"
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=platform_ops,
        permission="institution.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed
