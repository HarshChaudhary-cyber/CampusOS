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
