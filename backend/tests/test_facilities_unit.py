from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    FACILITIES_PERMISSION_CATALOG,
    PERMISSION_CATALOG,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.facilities.availability import _window_overlaps_maintenance
from app.modules.facilities.schemas import (
    CampusCreateRequest,
    FacilityAssetCreateRequest,
    FacilityRoomCreateRequest,
    FloorCreateRequest,
    LinkAcademicRoomRequest,
    MaintenanceCreateRequest,
    MaintenanceTransitionRequest,
)
from app.modules.facilities.service import (
    _ALLOWED_MAINTENANCE_TRANSITIONS,
    _FACILITY_ROOM_TO_ACADEMIC_TYPE,
    _FACILITY_TO_ACADEMIC_STATUS,
    _raise_facilities_conflict,
)


def _identity(
    role: RoleKey,
    *,
    scope: PermissionScope,
    tenant_id: object | None = None,
    scope_id: object | None = None,
) -> UserIdentity:
    tid = tenant_id or uuid4()
    return UserIdentity(
        user_id=uuid4(),
        tenant_id=tid,  # type: ignore[arg-type]
        email=f"{role.value}@alpha.edu",
        roles=(RoleBinding(role=role, scope_type=scope, scope_id=scope_id),),  # type: ignore[arg-type]
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[role]),
    )


def test_facilities_permission_catalog_and_role_matrix() -> None:
    expected = {
        "facilities.campus.view",
        "facilities.campus.manage",
        "facilities.building.view",
        "facilities.building.manage",
        "facilities.room.view",
        "facilities.room.manage",
        "facilities.asset.view",
        "facilities.asset.manage",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.maintenance.manage",
        "facilities.report.view",
    }
    assert {p.code for p in FACILITIES_PERMISSION_CATALOG} == expected
    assert expected <= {p.code for p in PERMISSION_CATALOG}

    assert set(ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]) >= expected

    lab_perms = {
        c for c in ROLE_PERMISSION_MATRIX[RoleKey.LAB_MANAGER] if c.startswith("facilities.")
    }
    assert lab_perms == {
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.room.manage",
        "facilities.asset.view",
        "facilities.asset.manage",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.maintenance.manage",
        "facilities.report.view",
    }

    maint_perms = {
        c for c in ROLE_PERMISSION_MATRIX[RoleKey.MAINTENANCE_STAFF] if c.startswith("facilities.")
    }
    assert maint_perms == {
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.asset.view",
        "facilities.asset.manage",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.maintenance.manage",
        "facilities.report.view",
    }

    hod_perms = {
        c for c in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD] if c.startswith("facilities.")
    }
    assert hod_perms == {
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.asset.view",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.report.view",
    }

    for sched_role in (RoleKey.REGISTRAR, RoleKey.EXAM_CONTROLLER):
        sched_perms = {c for c in ROLE_PERMISSION_MATRIX[sched_role] if c.startswith("facilities.")}
        assert sched_perms == {
            "facilities.campus.view",
            "facilities.building.view",
            "facilities.room.view",
            "facilities.report.view",
        }

    for reporter_role in (RoleKey.FACULTY, RoleKey.STUDENT):
        rep_perms = {
            c for c in ROLE_PERMISSION_MATRIX[reporter_role] if c.startswith("facilities.")
        }
        assert rep_perms == {
            "facilities.campus.view",
            "facilities.building.view",
            "facilities.room.view",
            "facilities.maintenance.create",
        }

    for blocked in (
        RoleKey.HR_STAFF,
        RoleKey.FINANCE_STAFF,
        RoleKey.PARENT_GUARDIAN,
        RoleKey.LIBRARIAN,
        RoleKey.HOSTEL_WARDEN,
        RoleKey.TRANSPORT_ADMIN,
    ):
        assert not any(c.startswith("facilities.") for c in ROLE_PERMISSION_MATRIX[blocked])


def test_facilities_scope_enforcement() -> None:
    tenant_id = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    hod = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        tenant_id=tenant_id,
        scope_id=dept_cs,
    )
    cs_view = evaluate_institutional_authorization(
        identity=hod,
        permission="facilities.room.view",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
    )
    assert cs_view.allowed is True

    me_view = evaluate_institutional_authorization(
        identity=hod,
        permission="facilities.room.view",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
    )
    assert me_view.allowed is False
    assert "scope" in me_view.reason.lower()

    maint = _identity(
        RoleKey.MAINTENANCE_STAFF,
        scope=PermissionScope.INSTITUTION,
        tenant_id=tenant_id,
    )
    maint_manage_scope = resolve_institutional_scope_filter(
        identity=maint, permission="facilities.maintenance.manage"
    )
    assert maint_manage_scope.has_access is True
    assert maint_manage_scope.institution_wide is True

    maint_room_manage = resolve_institutional_scope_filter(
        identity=maint, permission="facilities.room.manage"
    )
    assert maint_room_manage.has_access is False


def test_facilities_dto_validation_and_normalization() -> None:
    campus = CampusCreateRequest(
        code="  north-01 ",
        name="  North   Engineering   Campus ",
        country_code=" in ",
        contact_email="  Facilities@Alpha.EDU ",
        contact_phone="+91-9876543210",
    )
    assert campus.code == "NORTH-01"
    assert campus.name == "North Engineering Campus"
    assert campus.country_code == "IN"
    assert campus.contact_email == "facilities@alpha.edu"

    with pytest.raises(ValidationError):
        CampusCreateRequest(code="bad code!", name="Campus")

    floor = FloorCreateRequest(floor_code="b2", display_name="Basement Level 2", sort_order=-2)
    assert floor.floor_code == "B2"
    assert floor.display_name == "Basement Level 2"
    assert floor.sort_order == -2

    # Cannot supply both link_academic_room_id and register_for_academics
    with pytest.raises(ValidationError):
        FacilityRoomCreateRequest(
            floor_id=uuid4(),
            room_code="LH-101",
            room_name="Lecture Hall 101",
            capacity=120,
            link_academic_room_id=uuid4(),
            register_for_academics=True,
        )

    # Academic-linked room cannot exceed capacity 5000
    with pytest.raises(ValidationError):
        FacilityRoomCreateRequest(
            floor_id=uuid4(),
            room_code="STAD-1",
            room_name="Mega Arena",
            capacity=6000,
            register_for_academics=True,
        )

    with pytest.raises(ValidationError):
        LinkAcademicRoomRequest(academic_room_id=None, create_if_unlinked=False)

    asset = FacilityAssetCreateRequest(
        campus_id=uuid4(),
        name=" Epson 4K Projector ",
        category="av_equipment",
        manufacturer="  Epson  ",
        serial_number="SN-100",
    )
    assert asset.name == "Epson 4K Projector"
    assert asset.manufacturer == "Epson"
    with pytest.raises(ValidationError):
        FacilityAssetCreateRequest(
            campus_id=uuid4(),
            room_id=uuid4(),
            name="Missing Building",
            category="other",
        )

    with pytest.raises(ValidationError):
        MaintenanceCreateRequest(
            campus_id=uuid4(),
            title="HVAC repair",
            description="Compressor trip on chiller unit",
            category="hvac",
            maintenance_start_at=datetime(2026, 12, 28, 12, 0, tzinfo=UTC),
            maintenance_end_at=datetime(2026, 12, 28, 10, 0, tzinfo=UTC),
        )

    tr = MaintenanceTransitionRequest(
        target_status="assigned",
        assigned_to_user_id=uuid4(),
        reason="Dispatch technician for inspection",
    )
    assert tr.target_status == "assigned"


def test_facilities_lifecycle_mappings_and_window_overlap() -> None:
    assert _ALLOWED_MAINTENANCE_TRANSITIONS["submitted"] == frozenset(
        {"acknowledged", "assigned", "cancelled"}
    )
    assert "in_progress" in _ALLOWED_MAINTENANCE_TRANSITIONS["resolved"]
    assert _ALLOWED_MAINTENANCE_TRANSITIONS["closed"] == frozenset()
    assert _ALLOWED_MAINTENANCE_TRANSITIONS["cancelled"] == frozenset()

    assert set(_FACILITY_ROOM_TO_ACADEMIC_TYPE.keys()) == {
        "classroom",
        "lecture_hall",
        "laboratory",
        "computer_lab",
        "seminar_room",
        "auditorium",
        "meeting_room",
        "library_space",
        "sports_facility",
        "office",
        "other",
    }
    assert _FACILITY_TO_ACADEMIC_STATUS == {
        "operational": "active",
        "maintenance": "maintenance",
        "closed": "inactive",
        "decommissioned": "archived",
    }

    @dataclass
    class _StubMaint:
        maintenance_start_at: datetime | None
        maintenance_end_at: datetime | None

    # Unbounded blocking blocks any schedule
    assert (
        _window_overlaps_maintenance(
            _StubMaint(None, None),  # type: ignore[arg-type]
            start_date=date(2026, 12, 28),
            end_date=date(2026, 12, 28),
            tz_name="Asia/Kolkata",
            start_time=time(10, 0),
            end_time=time(12, 0),
        )
        is True
    )

    # Bounded maintenance 10:00..12:00 IST on 2026-12-28 == 04:30..06:30 UTC
    bounded = _StubMaint(
        datetime(2026, 12, 28, 4, 30, tzinfo=UTC),
        datetime(2026, 12, 28, 6, 30, tzinfo=UTC),
    )
    # Exam 11:00..13:00 IST overlaps
    assert (
        _window_overlaps_maintenance(
            bounded,  # type: ignore[arg-type]
            start_date=date(2026, 12, 28),
            end_date=date(2026, 12, 28),
            tz_name="Asia/Kolkata",
            start_time=time(11, 0),
            end_time=time(13, 0),
        )
        is True
    )
    # Exam 12:00..14:00 IST does NOT overlap half-open [10:00, 12:00)
    assert (
        _window_overlaps_maintenance(
            bounded,  # type: ignore[arg-type]
            start_date=date(2026, 12, 28),
            end_date=date(2026, 12, 28),
            tz_name="Asia/Kolkata",
            start_time=time(12, 0),
            end_time=time(14, 0),
        )
        is False
    )


def test_facilities_pg_error_translation() -> None:
    @dataclass
    class _FakeOrig:
        constraint_name: str | None = None
        sqlstate: str | None = None
        msg: str = "db err"

        def __str__(self) -> str:
            return self.msg

    cases: list[tuple[str | None, str | None, str, int, str]] = [
        (None, "40P01", "deadlock detected", 409, "FACILITIES_CONCURRENCY_CONFLICT"),
        ("uq_fac_campuses_tenant_code", "23505", "dup", 409, "FACILITIES_CAMPUS_CODE_EXISTS"),
        ("uq_fac_rooms_tenant_bldg_code", "23505", "dup", 409, "FACILITIES_ROOM_CODE_EXISTS"),
        (
            "uq_academic_rooms_tenant_facility_room",
            "23505",
            "dup",
            409,
            "FACILITIES_ACADEMIC_LINK_EXISTS",
        ),
        (
            None,
            "P0001",
            "FACILITIES_INVALID_MAINTENANCE_TRANSITION: bad",
            409,
            "FACILITIES_INVALID_MAINTENANCE_TRANSITION",
        ),
        (
            None,
            "23514",
            "FACILITIES_HIERARCHY_MISMATCH: bad",
            422,
            "FACILITIES_INVARIANT_VIOLATION",
        ),
    ]
    for constraint, sqlstate, msg, expected_status, expected_code in cases:
        orig = _FakeOrig(constraint_name=constraint, sqlstate=sqlstate, msg=msg)
        exc = DBAPIError("stmt", {}, orig)  # type: ignore[arg-type]
        with pytest.raises(CampusOSError) as ei:
            _raise_facilities_conflict(exc, fallback_detail="fallback")
        assert ei.value.status_code == expected_status
        assert ei.value.code == expected_code
