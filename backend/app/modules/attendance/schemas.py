from datetime import date, datetime, time
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AttendanceSessionStatus = Literal["open", "submitted", "locked"]
AttendanceMarkStatus = Literal["present", "absent", "late", "excused"]
AttendanceAuditAction = Literal[
    "session_opened",
    "records_marked",
    "session_submitted",
    "session_locked",
    "session_reopened",
    "record_corrected",
]


def _normalize_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


class AttendanceSummaryCounts(BaseModel):
    eligible_count: int
    marked_count: int
    unmarked_count: int
    present_count: int
    absent_count: int
    late_count: int
    excused_count: int


class ScheduledOccurrenceItem(BaseModel):
    timetable_id: UUID
    timetable_name: str
    timetable_timezone: str
    timetable_session_id: UUID
    academic_year_id: UUID
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    department_id: UUID
    department_code: str
    department_name: str
    course_offering_id: UUID
    course_code: str
    course_title: str
    course_section_id: UUID
    section_code: str
    section_name: str
    room_id: UUID
    room_code: str
    room_name: str
    faculty_user_id: UUID | None
    faculty_name: str | None
    session_type: str
    day_of_week: str
    occurrence_date: date
    scheduled_start_time: time
    scheduled_end_time: time
    eligible_student_count: int
    attendance_session_id: UUID | None
    attendance_status: AttendanceSessionStatus | None
    summary: AttendanceSummaryCounts | None
    can_open: bool
    can_mark: bool


class ScheduledOccurrenceListResponse(BaseModel):
    items: list[ScheduledOccurrenceItem]
    total: int
    limit: int
    offset: int


class AttendanceSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timetable_session_id: UUID
    occurrence_date: date
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _normalize_optional_text(v)


class AttendanceRecordMarkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: UUID
    status: AttendanceMarkStatus
    remark: str | None = Field(default=None, max_length=500)

    @field_validator("remark")
    @classmethod
    def _clean_remark(cls, v: str | None) -> str | None:
        return _normalize_optional_text(v)


class AttendanceRecordsUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    records: list[AttendanceRecordMarkInput] = Field(..., min_length=1, max_length=500)

    @model_validator(mode="after")
    def _validate_unique_students(self) -> "AttendanceRecordsUpsertRequest":
        seen: set[UUID] = set()
        for item in self.records:
            if item.student_id in seen:
                raise ValueError(
                    f"Duplicate student_id '{item.student_id}' in attendance marking batch."
                )
            seen.add(item.student_id)
        return self


class AttendanceReopenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 5:
            raise ValueError("Correction/reopen reason must be at least 5 non-space characters.")
        return cleaned


class AttendanceCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=5, max_length=1000)
    corrections: list[AttendanceRecordMarkInput] = Field(..., min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 5:
            raise ValueError("Correction reason must be at least 5 non-space characters.")
        return cleaned

    @model_validator(mode="after")
    def _validate_unique_students(self) -> "AttendanceCorrectionRequest":
        seen: set[UUID] = set()
        for item in self.corrections:
            if item.student_id in seen:
                raise ValueError(
                    f"Duplicate student_id '{item.student_id}' in attendance correction batch."
                )
            seen.add(item.student_id)
        return self


class AttendanceRosterEntry(BaseModel):
    student_id: UUID
    student_number: str
    student_name: str
    institutional_email: str | None
    student_status: str
    course_registration_id: UUID
    registration_status: str
    registration_active: bool
    attendance_record_id: UUID | None
    attendance_status: AttendanceMarkStatus | None
    remark: str | None
    marked_at: datetime | None
    marked_by_user_id: UUID | None
    marked_by_name: str | None
    last_corrected_at: datetime | None
    last_corrected_by_user_id: UUID | None
    last_corrected_by_name: str | None
    last_correction_reason: str | None


class AttendanceAuditEventItem(BaseModel):
    id: UUID
    tenant_id: UUID
    attendance_session_id: UUID
    attendance_record_id: UUID | None
    student_id: UUID | None
    student_number: str | None
    student_name: str | None
    actor_user_id: UUID | None
    actor_name: str | None
    action: AttendanceAuditAction
    previous_status: str | None
    new_status: str | None
    reason: str | None
    metadata_json: dict[str, Any] | None
    correlation_id: str | None
    created_at: datetime


class AttendanceAuditListResponse(BaseModel):
    items: list[AttendanceAuditEventItem]
    total: int


class AttendanceSessionItem(BaseModel):
    id: UUID
    tenant_id: UUID
    academic_year_id: UUID
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    department_id: UUID
    department_code: str
    department_name: str
    timetable_id: UUID
    timetable_name: str
    timetable_session_id: UUID
    course_offering_id: UUID
    course_code: str
    course_title: str
    course_section_id: UUID
    section_code: str
    section_name: str
    faculty_user_id: UUID | None
    faculty_name: str | None
    occurrence_date: date
    scheduled_start_time: time
    scheduled_end_time: time
    timezone: str
    status: AttendanceSessionStatus
    notes: str | None
    opened_at: datetime
    opened_by_user_id: UUID | None
    submitted_at: datetime | None
    submitted_by_user_id: UUID | None
    locked_at: datetime | None
    locked_by_user_id: UUID | None
    last_reopened_at: datetime | None
    last_reopened_by_user_id: UUID | None
    last_reopen_reason: str | None
    created_at: datetime
    updated_at: datetime
    summary: AttendanceSummaryCounts


class AttendanceSessionDetailItem(AttendanceSessionItem):
    roster: list[AttendanceRosterEntry]
    audit_events: list[AttendanceAuditEventItem]
    can_mark: bool
    can_submit: bool
    can_lock: bool
    can_correct: bool


class AttendanceSessionListResponse(BaseModel):
    items: list[AttendanceSessionItem]
    total: int
    limit: int
    offset: int


class SectionAttendanceSummaryItem(BaseModel):
    course_offering_id: UUID
    course_code: str
    course_title: str
    course_section_id: UUID
    section_code: str
    section_name: str
    department_id: UUID
    department_code: str
    department_name: str
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    total_sessions: int
    open_sessions: int
    submitted_sessions: int
    locked_sessions: int
    total_marked_records: int
    present_count: int
    late_count: int
    excused_count: int
    absent_count: int
    attendance_rate_percent: float | None


class StudentAttendanceSummaryItem(BaseModel):
    student_id: UUID
    student_number: str
    student_name: str
    course_offering_id: UUID
    course_code: str
    course_title: str
    course_section_id: UUID
    section_code: str
    total_marked_sessions: int
    present_count: int
    late_count: int
    excused_count: int
    absent_count: int
    attended_count: int
    attendance_rate_percent: float | None


class AttendanceCourseSummariesResponse(BaseModel):
    sections: list[SectionAttendanceSummaryItem]
    students: list[StudentAttendanceSummaryItem]


class StudentSelfAttendanceResponse(BaseModel):
    student_id: UUID | None
    student_number: str | None
    student_name: str | None
    course_summaries: list[StudentAttendanceSummaryItem]
    recent_records: list[dict[str, Any]]
