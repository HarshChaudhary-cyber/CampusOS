import re
from datetime import date, datetime, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.academics.conflict_service import resolve_iana_tzinfo

CampusOperationalStatus = Literal["active", "inactive", "maintenance", "closed"]
BuildingType = Literal[
    "academic",
    "administrative",
    "laboratory",
    "library",
    "auditorium_complex",
    "sports_complex",
    "mixed_use",
    "utility",
    "other",
]
FacilityRoomType = Literal[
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
]
FacilityRoomStatus = Literal["operational", "maintenance", "closed", "decommissioned"]
AssetCategory = Literal[
    "av_equipment",
    "it_hardware",
    "lab_instrument",
    "hvac",
    "electrical",
    "furniture",
    "safety_equipment",
    "sports_gear",
    "other",
]
AssetOperationalStatus = Literal["operational", "maintenance", "out_of_service", "retired"]
MaintenanceCategory = Literal[
    "electrical",
    "plumbing",
    "hvac",
    "civil_structural",
    "it_av",
    "lab_equipment",
    "cleaning_sanitation",
    "safety_security",
    "furniture",
    "other",
]
MaintenancePriority = Literal["low", "medium", "high", "critical"]
MaintenanceStatus = Literal[
    "submitted",
    "acknowledged",
    "assigned",
    "in_progress",
    "resolved",
    "closed",
    "cancelled",
]
MaintenanceHistoryEventType = Literal[
    "created",
    "acknowledged",
    "assigned",
    "started",
    "resolved",
    "reopened",
    "closed",
    "cancelled",
    "note_added",
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+\-() ]{7,32}$")
_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_.]{0,31}$")


def _clean_code(value: str, *, label: str = "code", max_len: int = 32) -> str:
    cleaned = value.strip().upper()
    if not cleaned:
        raise ValueError(f"{label} cannot be blank.")
    if len(cleaned) > max_len or not _CODE_RE.match(cleaned):
        raise ValueError(
            f"{label} must contain 1-{max_len} alphanumeric, hyphen, underscore, or dot chars."
        )
    return cleaned


def _clean_required(value: str, *, label: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError(f"{label} cannot be blank.")
    return cleaned


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _normalize_email(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid contact email format.")
    return cleaned


def _normalize_phone(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _PHONE_RE.match(cleaned):
        raise ValueError("Invalid contact phone format.")
    digits = re.sub(r"[^0-9]", "", cleaned)
    if not (7 <= len(digits) <= 15):
        raise ValueError("Phone number must contain between 7 and 15 digits.")
    return f"+{digits}" if cleaned.startswith("+") else digits


def _validate_tz(value: str) -> str:
    cleaned = value.strip()
    resolve_iana_tzinfo(cleaned)
    return cleaned


# ---------------------------------------------------------------------------
# Campus DTOs
# ---------------------------------------------------------------------------


class CampusCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=2, max_length=160)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=120)
    state_region: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=8)
    postal_code: str | None = Field(default=None, max_length=24)
    location_description: str | None = Field(default=None, max_length=2000)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)
    operational_status: CampusOperationalStatus = "active"
    contact_name: str | None = Field(default=None, max_length=160)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str) -> str:
        return _clean_code(v, label="code")

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return _clean_required(v, label="name")

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v: str) -> str:
        return _validate_tz(v)

    @field_validator(
        "address",
        "city",
        "state_region",
        "postal_code",
        "location_description",
        "contact_name",
        mode="before",
    )
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @field_validator("country_code", mode="before")
    @classmethod
    def clean_country(cls, v: str | None) -> str | None:
        c = _clean_optional(v)
        return c.upper() if c else None

    @field_validator("contact_email", mode="before")
    @classmethod
    def check_email(cls, v: str | None) -> str | None:
        return _normalize_email(v)

    @field_validator("contact_phone", mode="before")
    @classmethod
    def check_phone(cls, v: str | None) -> str | None:
        return _normalize_phone(v)


class CampusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=160)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=120)
    state_region: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=8)
    postal_code: str | None = Field(default=None, max_length=24)
    location_description: str | None = Field(default=None, max_length=2000)
    timezone: str | None = Field(default=None, max_length=64)
    operational_status: CampusOperationalStatus | None = None
    contact_name: str | None = Field(default=None, max_length=160)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _clean_required(v, label="name") if v is not None else None

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v: str | None) -> str | None:
        return _validate_tz(v) if v is not None else None

    @field_validator(
        "address",
        "city",
        "state_region",
        "postal_code",
        "location_description",
        "contact_name",
        mode="before",
    )
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @field_validator("country_code", mode="before")
    @classmethod
    def clean_country(cls, v: str | None) -> str | None:
        c = _clean_optional(v)
        return c.upper() if c else None

    @field_validator("contact_email", mode="before")
    @classmethod
    def check_email(cls, v: str | None) -> str | None:
        return _normalize_email(v)

    @field_validator("contact_phone", mode="before")
    @classmethod
    def check_phone(cls, v: str | None) -> str | None:
        return _normalize_phone(v)


class FacilityCampusItem(BaseModel):
    id: UUID
    tenant_id: UUID
    code: str
    name: str
    address: str | None
    city: str | None
    state_region: str | None
    country_code: str | None
    postal_code: str | None
    location_description: str | None
    timezone: str
    operational_status: CampusOperationalStatus
    contact_name: str | None
    contact_email: str | None
    contact_phone: str | None
    building_count: int = 0
    room_count: int = 0
    created_at: datetime
    updated_at: datetime


class FacilityCampusListResponse(BaseModel):
    items: list[FacilityCampusItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Building & Floor DTOs
# ---------------------------------------------------------------------------


class BuildingCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campus_id: UUID
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    total_floors: int = Field(default=1, ge=1, le=200)
    building_type: BuildingType = "academic"
    operational_status: CampusOperationalStatus = "active"
    contact_name: str | None = Field(default=None, max_length=160)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("code")
    @classmethod
    def check_code(cls, v: str) -> str:
        return _clean_code(v, label="code")

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return _clean_required(v, label="name")

    @field_validator("description", "contact_name", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @field_validator("contact_email", mode="before")
    @classmethod
    def check_email(cls, v: str | None) -> str | None:
        return _normalize_email(v)

    @field_validator("contact_phone", mode="before")
    @classmethod
    def check_phone(cls, v: str | None) -> str | None:
        return _normalize_phone(v)


class BuildingUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    total_floors: int | None = Field(default=None, ge=1, le=200)
    building_type: BuildingType | None = None
    operational_status: CampusOperationalStatus | None = None
    contact_name: str | None = Field(default=None, max_length=160)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _clean_required(v, label="name") if v is not None else None

    @field_validator("description", "contact_name", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @field_validator("contact_email", mode="before")
    @classmethod
    def check_email(cls, v: str | None) -> str | None:
        return _normalize_email(v)

    @field_validator("contact_phone", mode="before")
    @classmethod
    def check_phone(cls, v: str | None) -> str | None:
        return _normalize_phone(v)


class FacilityBuildingItem(BaseModel):
    id: UUID
    tenant_id: UUID
    campus_id: UUID
    campus_code: str
    campus_name: str
    code: str
    name: str
    description: str | None
    total_floors: int
    building_type: BuildingType
    operational_status: CampusOperationalStatus
    contact_name: str | None
    contact_email: str | None
    contact_phone: str | None
    floor_count: int = 0
    room_count: int = 0
    created_at: datetime
    updated_at: datetime


class FacilityBuildingListResponse(BaseModel):
    items: list[FacilityBuildingItem]
    total: int
    limit: int
    offset: int


class FloorCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    floor_code: str = Field(min_length=1, max_length=24)
    display_name: str = Field(min_length=1, max_length=120)
    sort_order: int = Field(default=0, ge=-50, le=300)
    description: str | None = Field(default=None, max_length=1000)
    operational_status: CampusOperationalStatus = "active"

    @field_validator("floor_code")
    @classmethod
    def check_code(cls, v: str) -> str:
        return _clean_code(v, label="floor_code", max_len=24)

    @field_validator("display_name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return _clean_required(v, label="display_name")

    @field_validator("description", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)


class FloorUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    sort_order: int | None = Field(default=None, ge=-50, le=300)
    description: str | None = Field(default=None, max_length=1000)
    operational_status: CampusOperationalStatus | None = None

    @field_validator("display_name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _clean_required(v, label="display_name") if v is not None else None

    @field_validator("description", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)


class FacilityFloorItem(BaseModel):
    id: UUID
    tenant_id: UUID
    campus_id: UUID
    building_id: UUID
    building_code: str
    building_name: str
    floor_code: str
    display_name: str
    sort_order: int
    description: str | None
    operational_status: CampusOperationalStatus
    room_count: int = 0
    created_at: datetime
    updated_at: datetime


class FacilityFloorListResponse(BaseModel):
    items: list[FacilityFloorItem]
    total: int


# ---------------------------------------------------------------------------
# Facility Room & Academic Integration DTOs
# ---------------------------------------------------------------------------


class FacilityRoomCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    floor_id: UUID
    department_id: UUID | None = None
    room_code: str = Field(min_length=1, max_length=32)
    room_name: str = Field(min_length=1, max_length=160)
    room_type: FacilityRoomType = "classroom"
    capacity: int = Field(gt=0, le=10000)
    operational_status: FacilityRoomStatus = "operational"
    is_accessible: bool = True
    accessibility_notes: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)
    link_academic_room_id: UUID | None = None
    register_for_academics: bool = False

    @field_validator("room_code")
    @classmethod
    def check_code(cls, v: str) -> str:
        return _clean_code(v, label="room_code")

    @field_validator("room_name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return _clean_required(v, label="room_name")

    @field_validator("accessibility_notes", "description", "notes", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @model_validator(mode="after")
    def validate_academic_link(self) -> "FacilityRoomCreateRequest":
        if self.link_academic_room_id is not None and self.register_for_academics:
            raise ValueError(
                "Specify either link_academic_room_id or register_for_academics, not both."
            )
        if (self.link_academic_room_id is not None or self.register_for_academics) and (
            self.capacity > 5000
        ):
            raise ValueError("Rooms linked to academic scheduling cannot exceed capacity 5000.")
        return self


class FacilityRoomUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID | None = None
    room_name: str | None = Field(default=None, min_length=1, max_length=160)
    room_type: FacilityRoomType | None = None
    capacity: int | None = Field(default=None, gt=0, le=10000)
    operational_status: FacilityRoomStatus | None = None
    is_accessible: bool | None = None
    accessibility_notes: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("room_name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _clean_required(v, label="room_name") if v is not None else None

    @field_validator("accessibility_notes", "description", "notes", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)


class FacilityRoomStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operational_status: FacilityRoomStatus
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)


class LinkAcademicRoomRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_room_id: UUID | None = None
    create_if_unlinked: bool = False

    @model_validator(mode="after")
    def validate_choice(self) -> "LinkAcademicRoomRequest":
        if self.academic_room_id is None and not self.create_if_unlinked:
            raise ValueError("Provide academic_room_id or set create_if_unlinked=true.")
        return self


class FacilityRoomItem(BaseModel):
    id: UUID
    tenant_id: UUID
    campus_id: UUID
    campus_code: str
    campus_name: str
    building_id: UUID
    building_code: str
    building_name: str
    floor_id: UUID
    floor_code: str
    floor_name: str
    department_id: UUID | None
    department_code: str | None
    department_name: str | None
    room_code: str
    room_name: str
    room_type: FacilityRoomType
    capacity: int
    operational_status: FacilityRoomStatus
    is_accessible: bool
    accessibility_notes: str | None
    description: str | None
    notes: str | None
    linked_academic_room_id: UUID | None = None
    linked_academic_room_code: str | None = None
    linked_academic_room_status: str | None = None
    active_blocking_maintenance_count: int = 0
    open_maintenance_count: int = 0
    asset_count: int = 0
    created_at: datetime
    updated_at: datetime


class FacilityRoomListResponse(BaseModel):
    items: list[FacilityRoomItem]
    total: int
    limit: int
    offset: int


class UnlinkedAcademicRoomItem(BaseModel):
    id: UUID
    room_code: str
    room_name: str
    building: str | None
    room_type: str
    capacity: int
    status: str
    department_id: UUID | None


class UnlinkedAcademicRoomListResponse(BaseModel):
    items: list[UnlinkedAcademicRoomItem]
    total: int


class RoomScheduleImpactSlot(BaseModel):
    schedule_kind: Literal["timetable_session", "examination_session"]
    schedule_id: UUID
    parent_id: UUID
    parent_status: str
    code_or_name: str
    course_code: str
    day_or_date: str
    start_time: time
    end_time: time
    timezone: str


class MaintenanceImpactResponse(BaseModel):
    facility_room_id: UUID
    linked_academic_room_id: UUID | None
    room_code: str
    operational_status: FacilityRoomStatus
    scheduling_available: bool
    unavailable_reason: str | None
    impacted_timetable_sessions: list[RoomScheduleImpactSlot]
    impacted_examination_sessions: list[RoomScheduleImpactSlot]
    active_blocking_maintenance: list["MaintenanceRequestItem"]


# ---------------------------------------------------------------------------
# Asset DTOs
# ---------------------------------------------------------------------------


class FacilityAssetCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campus_id: UUID
    building_id: UUID | None = None
    room_id: UUID | None = None
    asset_code: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=2, max_length=160)
    category: AssetCategory
    manufacturer: str | None = Field(default=None, max_length=120)
    model_number: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=120)
    installation_date: date | None = None
    operational_status: AssetOperationalStatus = "operational"
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("asset_code", mode="before")
    @classmethod
    def check_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().upper()
        if not cleaned:
            return None
        return _clean_code(cleaned, label="asset_code", max_len=40)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        return _clean_required(v, label="name")

    @field_validator("manufacturer", "model_number", "serial_number", "notes", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @model_validator(mode="after")
    def validate_location(self) -> "FacilityAssetCreateRequest":
        if self.room_id is not None and self.building_id is None:
            raise ValueError("building_id is required when assigning an asset to a room.")
        return self


class FacilityAssetUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    building_id: UUID | None = None
    room_id: UUID | None = None
    name: str | None = Field(default=None, min_length=2, max_length=160)
    category: AssetCategory | None = None
    manufacturer: str | None = Field(default=None, max_length=120)
    model_number: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=120)
    installation_date: date | None = None
    operational_status: AssetOperationalStatus | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _clean_required(v, label="name") if v is not None else None

    @field_validator("manufacturer", "model_number", "serial_number", "notes", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)


class FacilityAssetItem(BaseModel):
    id: UUID
    tenant_id: UUID
    campus_id: UUID
    campus_code: str
    campus_name: str
    building_id: UUID | None
    building_code: str | None
    building_name: str | None
    room_id: UUID | None
    room_code: str | None
    room_name: str | None
    asset_code: str
    name: str
    category: AssetCategory
    manufacturer: str | None
    model_number: str | None
    serial_number: str | None
    installation_date: date | None
    operational_status: AssetOperationalStatus
    notes: str | None
    created_at: datetime
    updated_at: datetime


class FacilityAssetListResponse(BaseModel):
    items: list[FacilityAssetItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Maintenance Request DTOs
# ---------------------------------------------------------------------------


class MaintenanceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campus_id: UUID
    building_id: UUID | None = None
    room_id: UUID | None = None
    asset_id: UUID | None = None
    category: MaintenanceCategory
    priority: MaintenancePriority = "medium"
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=5, max_length=4000)
    blocks_scheduling: bool = False
    maintenance_start_at: datetime | None = None
    maintenance_end_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        cleaned = _clean_required(v, label="title")
        if len(cleaned) < 3:
            raise ValueError("title must be at least 3 non-space characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def check_desc(cls, v: str) -> str:
        cleaned = _clean_required(v, label="description")
        if len(cleaned) < 5:
            raise ValueError("description must be at least 5 non-space characters.")
        return cleaned

    @model_validator(mode="after")
    def validate_fields(self) -> "MaintenanceCreateRequest":
        if self.room_id is not None and self.building_id is None:
            raise ValueError("building_id is required when specifying room_id.")
        if self.blocks_scheduling and self.room_id is None:
            raise ValueError("blocks_scheduling requires room_id.")
        if (
            self.maintenance_start_at is not None
            and self.maintenance_end_at is not None
            and self.maintenance_end_at <= self.maintenance_start_at
        ):
            raise ValueError("maintenance_end_at must be later than maintenance_start_at.")
        return self


class MaintenanceTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: MaintenanceStatus
    assigned_to_user_id: UUID | None = None
    resolution_notes: str | None = Field(default=None, max_length=4000)
    reason: str = Field(min_length=5, max_length=1000)
    set_room_under_maintenance: bool | None = None

    @field_validator("reason")
    @classmethod
    def check_reason(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 5:
            raise ValueError("reason must be at least 5 non-space characters.")
        return cleaned

    @field_validator("resolution_notes", mode="before")
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)


class MaintenanceHistoryItem(BaseModel):
    id: UUID
    maintenance_request_id: UUID
    event_type: MaintenanceHistoryEventType
    from_status: MaintenanceStatus | None
    to_status: MaintenanceStatus | None
    assigned_to_user_id: UUID | None
    assigned_to_name: str | None
    reason: str | None
    actor_user_id: UUID | None
    actor_name: str | None
    created_at: datetime


class MaintenanceRequestItem(BaseModel):
    id: UUID
    tenant_id: UUID
    request_number: str
    campus_id: UUID
    campus_code: str
    campus_name: str
    building_id: UUID | None
    building_code: str | None
    building_name: str | None
    room_id: UUID | None
    room_code: str | None
    room_name: str | None
    asset_id: UUID | None
    asset_code: str | None
    asset_name: str | None
    category: MaintenanceCategory
    priority: MaintenancePriority
    title: str
    description: str
    blocks_scheduling: bool
    maintenance_start_at: datetime | None
    maintenance_end_at: datetime | None
    status: MaintenanceStatus
    reported_by_user_id: UUID
    reported_by_name: str | None
    assigned_to_user_id: UUID | None
    assigned_to_name: str | None
    acknowledged_at: datetime | None
    assigned_at: datetime | None
    started_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    cancelled_at: datetime | None
    resolution_notes: str | None
    created_at: datetime
    updated_at: datetime


class MaintenanceRequestDetailItem(MaintenanceRequestItem):
    history: list[MaintenanceHistoryItem]
    impacted_timetable_sessions: list[RoomScheduleImpactSlot] = Field(default_factory=list)
    impacted_examination_sessions: list[RoomScheduleImpactSlot] = Field(default_factory=list)


class MaintenanceListResponse(BaseModel):
    items: list[MaintenanceRequestItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Reporting, Linkable Staff & Audit DTOs
# ---------------------------------------------------------------------------


class MaintenanceAssigneeItem(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role_keys: list[str]


class MaintenanceAssigneeListResponse(BaseModel):
    items: list[MaintenanceAssigneeItem]


class FacilitiesCampusBreakdownItem(BaseModel):
    campus_id: UUID
    campus_code: str
    campus_name: str
    buildings: int
    rooms: int
    operational_rooms: int
    open_maintenance_requests: int


class FacilitiesSummaryResponse(BaseModel):
    total_campuses: int
    active_campuses: int
    total_buildings: int
    total_rooms: int
    operational_rooms: int
    maintenance_rooms: int
    closed_rooms: int
    total_room_capacity: int
    linked_academic_rooms: int
    unlinked_academic_rooms: int
    total_assets: int
    operational_assets: int
    open_maintenance_requests: int
    critical_open_requests: int
    campus_breakdown: list[FacilitiesCampusBreakdownItem]


class FacilityAuditEventItem(BaseModel):
    id: UUID
    tenant_id: UUID
    entity_type: str
    entity_id: UUID
    actor_user_id: UUID | None
    actor_name: str | None
    action: str
    previous_value_json: dict[str, object] | None
    new_value_json: dict[str, object] | None
    reason: str | None
    correlation_id: str | None
    created_at: datetime


class FacilityAuditListResponse(BaseModel):
    items: list[FacilityAuditEventItem]
    total: int
    limit: int
    offset: int
