from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ExamCycleType = Literal[
    "midterm",
    "end_term",
    "supplementary",
    "internal",
    "practical",
    "arrear",
    "special",
]
ExamCycleStatus = Literal[
    "draft",
    "scheduled",
    "open",
    "in_progress",
    "completed",
    "results_processing",
    "results_published",
    "archived",
]
ExamCategory = Literal[
    "written",
    "practical",
    "viva",
    "project",
    "internal",
    "combined",
]
ExamStatus = Literal[
    "draft",
    "scheduled",
    "active",
    "marks_entry",
    "verified",
    "approved",
    "published",
    "archived",
]
ExamComponentType = Literal["theory", "practical", "internal", "viva", "project"]
ExamSessionStatus = Literal["scheduled", "in_progress", "completed", "cancelled"]
CandidateEligibilityStatus = Literal[
    "pending",
    "eligible",
    "ineligible",
    "exempted",
    "withdrawn",
]
CandidateEnrollmentStatus = Literal["enrolled", "withdrawn", "barred"]
SeatingStatus = Literal["assigned", "cancelled"]
ExamMarkAttendanceStatus = Literal["present", "absent", "exempted"]
ExamMarkStatus = Literal["draft", "submitted", "verified", "moderated"]
ExamResultStatus = Literal["pass", "fail", "absent", "incomplete", "withheld"]
ExamApprovalStatus = Literal["pending", "approved", "withheld"]


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _clean_code(value: str) -> str:
    cleaned = value.strip().upper()
    if not cleaned:
        raise ValueError("Code must not be empty.")
    return cleaned


class GradingBandInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grade: str = Field(min_length=1, max_length=16)
    min_percentage: Decimal = Field(ge=Decimal("0"), le=Decimal("100"))
    max_percentage: Decimal = Field(ge=Decimal("0"), le=Decimal("100"))

    @field_validator("grade")
    @classmethod
    def _clean_grade(cls, v: str) -> str:
        cleaned = " ".join(v.split()).upper()
        if not cleaned:
            raise ValueError("Grade label must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def _check_bounds(self) -> "GradingBandInput":
        if self.min_percentage > self.max_percentage:
            raise ValueError("min_percentage cannot exceed max_percentage.")
        return self


class GradingScaleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bands: list[GradingBandInput] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def _validate_bands(self) -> "GradingScaleConfig":
        ordered = sorted(self.bands, key=lambda b: b.min_percentage, reverse=True)
        seen_labels: set[str] = set()
        for idx, band in enumerate(ordered):
            if band.grade in seen_labels:
                raise ValueError(f"Duplicate grade band '{band.grade}'.")
            seen_labels.add(band.grade)
            if idx > 0:
                higher = ordered[idx - 1]
                if band.max_percentage >= higher.min_percentage:
                    raise ValueError(
                        f"Overlapping percentage ranges between '{higher.grade}' and "
                        f"'{band.grade}'."
                    )
        self.bands = ordered
        return self


# ---------------------------------------------------------------------------
# Examination Cycle DTOs
# ---------------------------------------------------------------------------


class ExamCycleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_year_id: UUID
    academic_term_id: UUID
    name: str = Field(min_length=2, max_length=160)
    code: str = Field(min_length=2, max_length=32)
    exam_type: ExamCycleType
    start_date: date
    end_date: date
    eligibility_open_date: date | None = None
    eligibility_close_date: date | None = None
    grading_scale: GradingScaleConfig | None = None
    allow_self_approval: bool = False
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Cycle name must be at least 2 characters.")
        return cleaned

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        return _clean_code(v)

    @field_validator("notes")
    @classmethod
    def _validate_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @model_validator(mode="after")
    def _check_dates(self) -> "ExamCycleCreateRequest":
        if self.start_date > self.end_date:
            raise ValueError("Cycle start_date must be on or before end_date.")
        if (self.eligibility_open_date is None) != (self.eligibility_close_date is None):
            raise ValueError(
                "Both eligibility_open_date and eligibility_close_date must be provided together."
            )
        if (
            self.eligibility_open_date is not None
            and self.eligibility_close_date is not None
            and self.eligibility_open_date > self.eligibility_close_date
        ):
            raise ValueError("eligibility_open_date must be on or before eligibility_close_date.")
        return self


class ExamCycleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=160)
    exam_type: ExamCycleType | None = None
    start_date: date | None = None
    end_date: date | None = None
    eligibility_open_date: date | None = None
    eligibility_close_date: date | None = None
    clear_eligibility_window: bool = False
    grading_scale: GradingScaleConfig | None = None
    clear_grading_scale: bool = False
    allow_self_approval: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @field_validator("notes")
    @classmethod
    def _validate_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ExamCycleTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: ExamCycleStatus
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ExamCycleItem(BaseModel):
    id: UUID
    tenant_id: UUID
    academic_year_id: UUID
    academic_year_code: str
    academic_year_name: str
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    name: str
    code: str
    exam_type: ExamCycleType
    start_date: date
    end_date: date
    eligibility_open_date: date | None
    eligibility_close_date: date | None
    grading_scale: GradingScaleConfig | None
    allow_self_approval: bool
    status: ExamCycleStatus
    notes: str | None
    exam_count: int = 0
    approved_at: datetime | None
    approved_by_user_id: UUID | None
    published_at: datetime | None
    published_by_user_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ExamCycleListResponse(BaseModel):
    items: list[ExamCycleItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Examination & Assessment Component DTOs
# ---------------------------------------------------------------------------


class AssessmentComponentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=2, max_length=120)
    component_type: ExamComponentType = "theory"
    max_marks: Decimal = Field(gt=Decimal("0"), le=Decimal("10000"))
    passing_marks: Decimal = Field(ge=Decimal("0"), le=Decimal("10000"))
    display_order: int = Field(default=1, ge=1, le=50)
    is_required: bool = True

    @field_validator("code")
    @classmethod
    def _clean_comp_code(cls, v: str) -> str:
        return _clean_code(v)

    @field_validator("name")
    @classmethod
    def _clean_comp_name(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Component name must be at least 2 characters.")
        return cleaned

    @model_validator(mode="after")
    def _check_marks(self) -> "AssessmentComponentInput":
        if self.passing_marks > self.max_marks:
            raise ValueError("Component passing_marks cannot exceed component max_marks.")
        return self


class ExaminationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycle_id: UUID
    course_section_id: UUID
    code: str = Field(min_length=2, max_length=48)
    title: str = Field(min_length=2, max_length=200)
    category: ExamCategory = "written"
    max_marks: Decimal = Field(gt=Decimal("0"), le=Decimal("10000"))
    passing_marks: Decimal = Field(ge=Decimal("0"), le=Decimal("10000"))
    duration_minutes: int = Field(default=180, ge=10, le=720)
    primary_examiner_user_id: UUID | None = None
    instructions: str | None = Field(default=None, max_length=4000)
    components: list[AssessmentComponentInput] | None = Field(default=None, max_length=20)

    @field_validator("code")
    @classmethod
    def _clean_exam_code(cls, v: str) -> str:
        return _clean_code(v)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Examination title must be at least 2 characters.")
        return cleaned

    @field_validator("instructions")
    @classmethod
    def _clean_instructions(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @model_validator(mode="after")
    def _validate_exam(self) -> "ExaminationCreateRequest":
        if self.passing_marks > self.max_marks:
            raise ValueError("passing_marks cannot exceed max_marks.")
        if self.components is not None:
            if len(self.components) == 0:
                raise ValueError("If provided, components list must contain at least one item.")
            seen_codes: set[str] = set()
            total_comp_max = Decimal("0")
            for comp in self.components:
                if comp.code in seen_codes:
                    raise ValueError(f"Duplicate component code '{comp.code}'.")
                seen_codes.add(comp.code)
                total_comp_max += comp.max_marks
            if total_comp_max != self.max_marks:
                raise ValueError(
                    f"Sum of component max_marks ({total_comp_max}) must equal examination "
                    f"max_marks ({self.max_marks})."
                )
        return self


class ExaminationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=200)
    category: ExamCategory | None = None
    max_marks: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("10000"))
    passing_marks: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10000"))
    duration_minutes: int | None = Field(default=None, ge=10, le=720)
    primary_examiner_user_id: UUID | None = None
    clear_primary_examiner: bool = False
    instructions: str | None = Field(default=None, max_length=4000)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @field_validator("instructions")
    @classmethod
    def _clean_instructions(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ExaminationTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: ExamStatus
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class AssessmentComponentItem(BaseModel):
    id: UUID
    examination_id: UUID
    code: str
    name: str
    component_type: ExamComponentType
    max_marks: Decimal
    passing_marks: Decimal
    display_order: int
    is_required: bool
    created_at: datetime
    updated_at: datetime


class AssessmentComponentUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: list[AssessmentComponentInput] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def _unique_codes(self) -> "AssessmentComponentUpsertRequest":
        seen: set[str] = set()
        for comp in self.components:
            if comp.code in seen:
                raise ValueError(f"Duplicate component code '{comp.code}'.")
            seen.add(comp.code)
        return self


class ExaminationItem(BaseModel):
    id: UUID
    tenant_id: UUID
    cycle_id: UUID
    cycle_code: str
    cycle_name: str
    cycle_status: ExamCycleStatus
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    department_id: UUID
    department_code: str
    department_name: str
    course_id: UUID
    course_code: str
    course_title: str
    course_offering_id: UUID
    course_section_id: UUID
    section_code: str
    section_name: str
    section_faculty_user_id: UUID | None
    code: str
    title: str
    category: ExamCategory
    max_marks: Decimal
    passing_marks: Decimal
    duration_minutes: int
    primary_examiner_user_id: UUID | None
    primary_examiner_name: str | None
    instructions: str | None
    status: ExamStatus
    components: list[AssessmentComponentItem]
    candidate_count: int = 0
    eligible_count: int = 0
    published_result_count: int = 0
    created_at: datetime
    updated_at: datetime


class ExaminationListResponse(BaseModel):
    items: list[ExaminationItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Examination Session, Conflicts & Room Scheduling DTOs
# ---------------------------------------------------------------------------


class ExamSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room_id: UUID
    invigilator_user_id: UUID | None = None
    session_date: date
    start_time: time
    end_time: time
    timezone: str = Field(min_length=2, max_length=64)
    allocated_capacity: int = Field(ge=1, le=5000)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("timezone")
    @classmethod
    def _clean_tz(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("timezone is required.")
        return cleaned

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @model_validator(mode="after")
    def _check_times(self) -> "ExamSessionCreateRequest":
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be earlier than end_time.")
        return self


class ExamSessionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room_id: UUID | None = None
    invigilator_user_id: UUID | None = None
    clear_invigilator: bool = False
    session_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    timezone: str | None = Field(default=None, min_length=2, max_length=64)
    allocated_capacity: int | None = Field(default=None, ge=1, le=5000)
    status: ExamSessionStatus | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ExamConflictItem(BaseModel):
    conflict_type: Literal[
        "ROOM_CONFLICT",
        "ROOM_TIMETABLE_CONFLICT",
        "INVIGILATOR_CONFLICT",
        "INVIGILATOR_TIMETABLE_CONFLICT",
        "STUDENT_EXAM_CONFLICT",
        "DST_NONEXISTENT_TIME",
        "DST_AMBIGUOUS_TIME",
        "ROOM_CAPACITY_EXCEEDED",
        "OUTSIDE_CYCLE_DATES",
    ]
    severity: Literal["blocking", "warning"] = "blocking"
    message: str
    conflicting_entity_id: UUID | None = None
    conflicting_code: str | None = None


class ExamSessionItem(BaseModel):
    id: UUID
    tenant_id: UUID
    examination_id: UUID
    examination_code: str
    examination_title: str
    room_id: UUID
    room_code: str
    room_name: str
    room_capacity: int
    invigilator_user_id: UUID | None
    invigilator_name: str | None
    session_date: date
    start_time: time
    end_time: time
    timezone: str
    allocated_capacity: int
    assigned_seats_count: int = 0
    status: ExamSessionStatus
    notes: str | None
    created_at: datetime
    updated_at: datetime


class ExamSessionListResponse(BaseModel):
    items: list[ExamSessionItem]
    total: int
    limit: int
    offset: int


class ExamConflictCheckResponse(BaseModel):
    examination_id: UUID
    has_blocking_conflicts: bool
    conflicts: list[ExamConflictItem]


# ---------------------------------------------------------------------------
# Candidate & Eligibility DTOs
# ---------------------------------------------------------------------------


class CandidateEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_ids: list[UUID] | None = Field(default=None, max_length=500)
    default_eligible_if_registered: bool = True
    assign_hall_tickets: bool = True


class CandidateEligibilityDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eligibility_status: Literal["eligible", "ineligible", "exempted", "withdrawn"]
    reason: str = Field(min_length=3, max_length=1000)
    assign_hall_ticket: bool = True

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 3:
            raise ValueError("Reason must be at least 3 characters.")
        return cleaned


class CandidateAttendanceInfo(BaseModel):
    informational_only: bool = True
    marked_sessions: int
    attended_sessions: int
    attendance_rate: Decimal | None = None


class ExaminationCandidateItem(BaseModel):
    id: UUID
    tenant_id: UUID
    examination_id: UUID
    course_section_id: UUID
    student_id: UUID
    student_number: str
    student_full_name: str
    course_registration_id: UUID
    registration_status: str
    examination_session_id: UUID | None
    seat_code: str | None = None
    room_code: str | None = None
    hall_ticket_number: str | None
    eligibility_status: CandidateEligibilityStatus
    eligibility_reason: str | None
    eligibility_decided_at: datetime | None
    eligibility_decided_by_user_id: UUID | None
    enrollment_status: CandidateEnrollmentStatus
    attendance_visible: bool = False
    attendance_info: CandidateAttendanceInfo | None = None
    created_at: datetime
    updated_at: datetime


class ExaminationCandidateListResponse(BaseModel):
    items: list[ExaminationCandidateItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Seating Assignment DTOs
# ---------------------------------------------------------------------------


class SeatAssignmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    seat_code: str = Field(min_length=1, max_length=32)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("seat_code")
    @classmethod
    def _clean_seat(cls, v: str) -> str:
        return _clean_code(v)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class SessionSeatingAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignments: list[SeatAssignmentInput] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _unique_inputs(self) -> "SessionSeatingAssignRequest":
        seen_cands: set[UUID] = set()
        seen_seats: set[str] = set()
        for item in self.assignments:
            if item.candidate_id in seen_cands:
                raise ValueError(f"Duplicate candidate_id '{item.candidate_id}' in request.")
            if item.seat_code in seen_seats:
                raise ValueError(f"Duplicate seat_code '{item.seat_code}' in request.")
            seen_cands.add(item.candidate_id)
            seen_seats.add(item.seat_code)
        return self


class SessionSeatingAutoAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seat_prefix: str = Field(default="S-", min_length=1, max_length=12)
    candidate_ids: list[UUID] | None = Field(default=None, max_length=500)

    @field_validator("seat_prefix")
    @classmethod
    def _clean_prefix(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("seat_prefix cannot be empty.")
        return cleaned


class SeatCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 3:
            raise ValueError("Cancellation reason must be at least 3 characters.")
        return cleaned


class ExaminationSeatingItem(BaseModel):
    id: UUID
    examination_id: UUID
    examination_session_id: UUID
    candidate_id: UUID
    student_id: UUID
    student_number: str
    student_full_name: str
    hall_ticket_number: str | None
    room_id: UUID
    room_code: str
    room_name: str
    seat_code: str
    status: SeatingStatus
    notes: str | None
    assigned_at: datetime
    assigned_by_user_id: UUID | None


class ExaminationSeatingListResponse(BaseModel):
    items: list[ExaminationSeatingItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Marks Entry & Verification DTOs
# ---------------------------------------------------------------------------


class MarkEntryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    component_id: UUID
    attendance_status: ExamMarkAttendanceStatus = "present"
    marks_obtained: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10000"))
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("remarks")
    @classmethod
    def _clean_remarks(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @model_validator(mode="after")
    def _check_present_marks(self) -> "MarkEntryInput":
        if self.attendance_status == "present" and self.marks_obtained is None:
            raise ValueError("marks_obtained is required when attendance_status is 'present'.")
        if self.attendance_status in ("absent", "exempted") and self.marks_obtained is not None:
            raise ValueError(
                "marks_obtained must be omitted when attendance_status is 'absent' or 'exempted'."
            )
        return self


class BulkMarksUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[MarkEntryInput] = Field(min_length=1, max_length=1000)
    submit_for_verification: bool = False

    @model_validator(mode="after")
    def _unique_cand_comp(self) -> "BulkMarksUpsertRequest":
        seen: set[tuple[UUID, UUID]] = set()
        for entry in self.entries:
            pair = (entry.candidate_id, entry.component_id)
            if pair in seen:
                raise ValueError(
                    f"Duplicate candidate/component entry ({entry.candidate_id}, "
                    f"{entry.component_id})."
                )
            seen.add(pair)
        return self


class MarksVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_ids: list[UUID] | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ExaminationMarkItem(BaseModel):
    id: UUID
    examination_id: UUID
    component_id: UUID
    component_code: str
    component_name: str
    candidate_id: UUID
    student_id: UUID
    student_number: str
    student_full_name: str
    attendance_status: ExamMarkAttendanceStatus
    marks_obtained: Decimal | None
    max_marks_snapshot: Decimal
    status: ExamMarkStatus
    moderation_delta: Decimal | None
    moderation_reason: str | None
    remarks: str | None
    entered_by_user_id: UUID | None
    entered_at: datetime | None
    verified_by_user_id: UUID | None
    verified_at: datetime | None
    updated_at: datetime


class ExaminationMarkListResponse(BaseModel):
    items: list[ExaminationMarkItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Results, Approval, Publication, Correction & Student Self-View DTOs
# ---------------------------------------------------------------------------


class ResultCalculateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_ids: list[UUID] | None = Field(default=None, max_length=1000)


class ResultApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_ids: list[UUID] | None = Field(default=None, max_length=1000)
    withhold_candidate_ids: list[UUID] | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ResultPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_ids: list[UUID] | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class ResultCorrectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_marks_obtained: Decimal = Field(ge=Decimal("0"), le=Decimal("10000"))
    result_status: ExamResultStatus | None = None
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Correction reason must be at least 5 characters.")
        return cleaned


class ExaminationResultItem(BaseModel):
    id: UUID
    examination_id: UUID
    examination_code: str
    examination_title: str
    cycle_id: UUID
    cycle_code: str
    cycle_name: str
    course_code: str
    course_title: str
    section_code: str
    candidate_id: UUID
    student_id: UUID
    student_number: str
    student_full_name: str
    total_marks_obtained: Decimal
    max_marks: Decimal
    percentage: Decimal
    grade: str | None
    result_status: ExamResultStatus
    approval_status: ExamApprovalStatus
    calculated_at: datetime
    approved_at: datetime | None
    is_published: bool
    published_at: datetime | None
    last_corrected_at: datetime | None
    last_correction_reason: str | None


class ExaminationResultListResponse(BaseModel):
    items: list[ExaminationResultItem]
    total: int
    limit: int
    offset: int


class StudentPublishedResultItem(BaseModel):
    result_id: UUID
    examination_id: UUID
    examination_code: str
    examination_title: str
    cycle_code: str
    cycle_name: str
    exam_type: ExamCycleType
    academic_term_code: str
    academic_term_name: str
    course_code: str
    course_title: str
    section_code: str
    total_marks_obtained: Decimal
    max_marks: Decimal
    percentage: Decimal
    grade: str | None
    result_status: ExamResultStatus
    published_at: datetime
    last_corrected_at: datetime | None


class StudentPublishedResultListResponse(BaseModel):
    student_id: UUID
    student_number: str
    student_full_name: str
    items: list[StudentPublishedResultItem]
    total: int
    limit: int
    offset: int


class ExaminationSummaryReportItem(BaseModel):
    examination_id: UUID
    examination_code: str
    examination_title: str
    cycle_code: str
    course_code: str
    section_code: str
    status: ExamStatus
    candidate_count: int
    eligible_count: int
    ineligible_count: int
    pending_eligibility_count: int
    seated_count: int
    marks_verified_count: int
    result_approved_count: int
    result_published_count: int
    pass_count: int
    fail_count: int
    absent_count: int


class ExaminationSummaryReportResponse(BaseModel):
    items: list[ExaminationSummaryReportItem]
    total: int
    limit: int
    offset: int


class ExaminationAuditEventItem(BaseModel):
    id: UUID
    tenant_id: UUID
    cycle_id: UUID | None
    examination_id: UUID | None
    examination_session_id: UUID | None
    candidate_id: UUID | None
    mark_id: UUID | None
    result_id: UUID | None
    student_id: UUID | None
    actor_user_id: UUID | None
    actor_name: str | None
    action: str
    previous_value_json: dict[str, Any] | None
    new_value_json: dict[str, Any] | None
    reason: str | None
    correlation_id: str | None
    created_at: datetime


class ExaminationAuditListResponse(BaseModel):
    items: list[ExaminationAuditEventItem]
    total: int
    limit: int
    offset: int
