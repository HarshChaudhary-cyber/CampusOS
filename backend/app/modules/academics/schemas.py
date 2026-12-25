from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

AcademicYearStatus = Literal["draft", "active", "completed", "archived"]
AcademicTermStatus = Literal["draft", "active", "completed", "archived"]
DegreeType = Literal["undergraduate", "postgraduate", "diploma", "doctoral", "certificate"]
CatalogEntityStatus = Literal["draft", "active", "archived"]
CourseType = Literal["core", "elective", "practical", "project", "seminar"]
CurriculumCategory = Literal["core", "elective", "practical", "project", "audit"]
CourseOfferingStatus = Literal["draft", "open", "closed", "archived"]
CourseSectionStatus = Literal["open", "closed", "archived"]
CourseRegistrationStatus = Literal["registered", "dropped"]


class AcademicYearCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=32)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_dates(self) -> "AcademicYearCreateRequest":
        if self.start_date >= self.end_date:
            raise ValueError("start_date must be strictly before end_date.")
        return self


class AcademicYearUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=120)
    start_date: date | None = None
    end_date: date | None = None


class AcademicLifecycleStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: AcademicYearStatus


class AcademicYearItem(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    code: str
    start_date: date
    end_date: date
    status: str
    created_at: datetime
    updated_at: datetime


class AcademicYearListResponse(BaseModel):
    tenant_id: UUID
    items: list[AcademicYearItem]
    total: int
    limit: int
    offset: int


class AcademicTermCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_year_id: UUID
    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=32)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_dates(self) -> "AcademicTermCreateRequest":
        if self.start_date >= self.end_date:
            raise ValueError("start_date must be strictly before end_date.")
        return self


class AcademicTermUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=120)
    start_date: date | None = None
    end_date: date | None = None


class AcademicTermItem(BaseModel):
    id: UUID
    tenant_id: UUID
    academic_year_id: UUID
    academic_year_code: str
    academic_year_name: str
    name: str
    code: str
    start_date: date
    end_date: date
    status: str
    created_at: datetime
    updated_at: datetime


class AcademicTermListResponse(BaseModel):
    tenant_id: UUID
    items: list[AcademicTermItem]
    total: int
    limit: int
    offset: int


class ProgramCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID
    name: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=2, max_length=32)
    description: str | None = Field(default=None, max_length=2000)
    degree_type: DegreeType
    duration_semesters: int = Field(ge=1, le=16)
    status: CatalogEntityStatus = "active"


class ProgramUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID | None = None
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    degree_type: DegreeType | None = None
    duration_semesters: int | None = Field(default=None, ge=1, le=16)
    status: CatalogEntityStatus | None = None


class ProgramItem(BaseModel):
    id: UUID
    tenant_id: UUID
    department_id: UUID
    department_code: str
    department_name: str
    name: str
    code: str
    description: str | None
    degree_type: str
    duration_semesters: int
    status: str
    created_at: datetime
    updated_at: datetime


class ProgramListResponse(BaseModel):
    tenant_id: UUID
    items: list[ProgramItem]
    total: int
    limit: int
    offset: int


class CourseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID
    code: str = Field(min_length=2, max_length=32)
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    credits: Decimal = Field(gt=Decimal("0"), le=Decimal("40"))
    course_type: CourseType
    status: CatalogEntityStatus = "active"


class CourseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID | None = None
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    credits: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("40"))
    course_type: CourseType | None = None
    status: CatalogEntityStatus | None = None


class CourseItem(BaseModel):
    id: UUID
    tenant_id: UUID
    department_id: UUID
    department_code: str
    department_name: str
    code: str
    title: str
    description: str | None
    credits: Decimal
    course_type: str
    status: str
    created_at: datetime
    updated_at: datetime


class CourseListResponse(BaseModel):
    tenant_id: UUID
    items: list[CourseItem]
    total: int
    limit: int
    offset: int


class CurriculumCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program_id: UUID
    course_id: UUID
    curriculum_version: int = Field(default=1, ge=1, le=99)
    academic_year_id: UUID | None = None
    semester_number: int = Field(ge=1, le=16)
    course_category: CurriculumCategory
    is_mandatory: bool = True


class CurriculumUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    semester_number: int | None = Field(default=None, ge=1, le=16)
    course_category: CurriculumCategory | None = None
    is_mandatory: bool | None = None


class CurriculumEntryItem(BaseModel):
    id: UUID
    tenant_id: UUID
    program_id: UUID
    program_code: str
    program_name: str
    department_id: UUID
    course_id: UUID
    course_code: str
    course_title: str
    course_credits: Decimal
    curriculum_version: int
    academic_year_id: UUID | None
    semester_number: int
    course_category: str
    is_mandatory: bool
    created_at: datetime
    updated_at: datetime


class CurriculumListResponse(BaseModel):
    tenant_id: UUID
    items: list[CurriculumEntryItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Course Offerings, Sections & Student Course Registration
# ---------------------------------------------------------------------------


class CourseOfferingCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    course_id: UUID
    academic_term_id: UUID
    program_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class CourseOfferingUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class CourseOfferingLifecycleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: CourseOfferingStatus


class CourseOfferingItem(BaseModel):
    id: UUID
    tenant_id: UUID
    department_id: UUID
    department_code: str
    department_name: str
    course_id: UUID
    course_code: str
    course_title: str
    course_credits: Decimal
    course_type: str
    academic_year_id: UUID
    academic_year_code: str
    academic_year_name: str
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    academic_term_status: str
    program_id: UUID | None
    program_code: str | None
    program_name: str | None
    status: str
    notes: str | None
    section_count: int
    total_capacity: int
    total_enrolled: int
    created_at: datetime
    updated_at: datetime


class CourseOfferingListResponse(BaseModel):
    tenant_id: UUID
    items: list[CourseOfferingItem]
    total: int
    limit: int
    offset: int


class CourseSectionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_code: str = Field(min_length=1, max_length=32)
    section_name: str = Field(min_length=2, max_length=120)
    max_capacity: int = Field(ge=1, le=2000)
    status: CourseSectionStatus = "open"
    faculty_user_id: UUID | None = None
    room_reference: str | None = Field(default=None, max_length=64)


class CourseSectionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_name: str | None = Field(default=None, min_length=2, max_length=120)
    max_capacity: int | None = Field(default=None, ge=1, le=2000)
    status: CourseSectionStatus | None = None
    faculty_user_id: UUID | None = None
    room_reference: str | None = Field(default=None, max_length=64)


class CourseSectionItem(BaseModel):
    id: UUID
    tenant_id: UUID
    offering_id: UUID
    section_code: str
    section_name: str
    max_capacity: int
    current_enrollment: int
    remaining_seats: int
    status: str
    faculty_user_id: UUID | None
    room_reference: str | None
    created_at: datetime
    updated_at: datetime


class CourseSectionListResponse(BaseModel):
    tenant_id: UUID
    offering_id: UUID
    items: list[CourseSectionItem]
    total: int


class CourseRegistrationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: UUID
    section_id: UUID


class CourseRegistrationDropRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class CourseRegistrationItem(BaseModel):
    id: UUID
    tenant_id: UUID
    student_id: UUID
    student_number: str
    student_name: str
    student_status: str
    program_id: UUID | None
    program_code: str | None
    cohort_label: str | None
    offering_id: UUID
    course_id: UUID
    course_code: str
    course_title: str
    course_credits: Decimal
    academic_term_id: UUID
    academic_term_code: str
    academic_term_name: str
    section_id: UUID
    section_code: str
    section_name: str
    status: str
    registered_at: datetime
    dropped_at: datetime | None
    drop_reason: str | None
    created_at: datetime
    updated_at: datetime


class CourseRegistrationListResponse(BaseModel):
    tenant_id: UUID
    items: list[CourseRegistrationItem]
    total: int
    limit: int
    offset: int
