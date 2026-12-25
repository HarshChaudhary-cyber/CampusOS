import { apiRequest } from "@/lib/auth-client";
import {
  AcademicLifecycleStatus,
  AcademicTermItem,
  AcademicYearItem,
  AuthStatusMessage,
  CatalogEntityStatus,
  CourseItem,
  CourseOfferingCreateRequest,
  CourseOfferingItem,
  CourseOfferingStatus,
  CourseOfferingUpdateRequest,
  CourseRegistrationCreateRequest,
  CourseRegistrationDropRequest,
  CourseRegistrationItem,
  CourseSectionCreateRequest,
  CourseSectionItem,
  CourseSectionListResponse,
  CourseSectionUpdateRequest,
  CourseType,
  CurriculumCategory,
  CurriculumEntryItem,
  DegreeType,
  PaginatedResponse,
  ProgramItem,
} from "@/types/api";

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const qs = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && String(val).trim() !== "") {
      qs.set(key, String(val).trim());
    }
  }
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

// Academic Years
export async function fetchAcademicYears(params?: {
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<AcademicYearItem>> {
  return apiRequest<PaginatedResponse<AcademicYearItem>>(
    `/academics/years${buildQuery(params ?? {})}`
  );
}

export async function createAcademicYear(payload: {
  name: string;
  code: string;
  start_date: string;
  end_date: string;
}): Promise<AcademicYearItem> {
  return apiRequest<AcademicYearItem>("/academics/years", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateAcademicYear(
  yearId: string,
  payload: { name?: string; start_date?: string; end_date?: string }
): Promise<AcademicYearItem> {
  return apiRequest<AcademicYearItem>(`/academics/years/${yearId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function transitionAcademicYearStatus(
  yearId: string,
  status: AcademicLifecycleStatus
): Promise<AcademicYearItem> {
  return apiRequest<AcademicYearItem>(`/academics/years/${yearId}/status`, {
    method: "POST",
    body: { status },
    requireCsrf: true,
  });
}

// Academic Terms
export async function fetchAcademicTerms(params?: {
  academic_year_id?: string;
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<AcademicTermItem>> {
  return apiRequest<PaginatedResponse<AcademicTermItem>>(
    `/academics/terms${buildQuery(params ?? {})}`
  );
}

export async function createAcademicTerm(payload: {
  academic_year_id: string;
  name: string;
  code: string;
  start_date: string;
  end_date: string;
}): Promise<AcademicTermItem> {
  return apiRequest<AcademicTermItem>("/academics/terms", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateAcademicTerm(
  termId: string,
  payload: { name?: string; start_date?: string; end_date?: string }
): Promise<AcademicTermItem> {
  return apiRequest<AcademicTermItem>(`/academics/terms/${termId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function transitionAcademicTermStatus(
  termId: string,
  status: AcademicLifecycleStatus
): Promise<AcademicTermItem> {
  return apiRequest<AcademicTermItem>(`/academics/terms/${termId}/status`, {
    method: "POST",
    body: { status },
    requireCsrf: true,
  });
}

// Programs
export async function fetchPrograms(params?: {
  department_id?: string;
  degree_type?: string;
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ProgramItem>> {
  return apiRequest<PaginatedResponse<ProgramItem>>(
    `/academics/programs${buildQuery(params ?? {})}`
  );
}

export async function createProgram(payload: {
  department_id: string;
  name: string;
  code: string;
  description?: string | null;
  degree_type: DegreeType;
  duration_semesters: number;
  status?: CatalogEntityStatus;
}): Promise<ProgramItem> {
  return apiRequest<ProgramItem>("/academics/programs", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateProgram(
  programId: string,
  payload: {
    name?: string;
    description?: string | null;
    degree_type?: DegreeType;
    duration_semesters?: number;
    status?: CatalogEntityStatus;
  }
): Promise<ProgramItem> {
  return apiRequest<ProgramItem>(`/academics/programs/${programId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function archiveProgram(programId: string): Promise<ProgramItem> {
  return apiRequest<ProgramItem>(`/academics/programs/${programId}/archive`, {
    method: "POST",
    requireCsrf: true,
  });
}

// Courses
export async function fetchCourses(params?: {
  department_id?: string;
  course_type?: string;
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<CourseItem>> {
  return apiRequest<PaginatedResponse<CourseItem>>(
    `/academics/courses${buildQuery(params ?? {})}`
  );
}

export async function createCourse(payload: {
  department_id: string;
  code: string;
  title: string;
  description?: string | null;
  credits: number;
  course_type: CourseType;
  status?: CatalogEntityStatus;
}): Promise<CourseItem> {
  return apiRequest<CourseItem>("/academics/courses", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateCourse(
  courseId: string,
  payload: {
    title?: string;
    description?: string | null;
    credits?: number;
    course_type?: CourseType;
    status?: CatalogEntityStatus;
  }
): Promise<CourseItem> {
  return apiRequest<CourseItem>(`/academics/courses/${courseId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function archiveCourse(courseId: string): Promise<CourseItem> {
  return apiRequest<CourseItem>(`/academics/courses/${courseId}/archive`, {
    method: "POST",
    requireCsrf: true,
  });
}

// Curricula
export async function fetchCurricula(params?: {
  program_id?: string;
  curriculum_version?: number;
  semester_number?: number;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<CurriculumEntryItem>> {
  return apiRequest<PaginatedResponse<CurriculumEntryItem>>(
    `/academics/curricula${buildQuery(params ?? {})}`
  );
}

export async function createCurriculumEntry(payload: {
  program_id: string;
  course_id: string;
  curriculum_version?: number;
  academic_year_id?: string | null;
  semester_number: number;
  course_category: CurriculumCategory;
  is_mandatory?: boolean;
}): Promise<CurriculumEntryItem> {
  return apiRequest<CurriculumEntryItem>("/academics/curricula", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateCurriculumEntry(
  entryId: string,
  payload: {
    semester_number?: number;
    course_category?: CurriculumCategory;
    is_mandatory?: boolean;
  }
): Promise<CurriculumEntryItem> {
  return apiRequest<CurriculumEntryItem>(`/academics/curricula/${entryId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function deleteCurriculumEntry(entryId: string): Promise<AuthStatusMessage> {
  return apiRequest<AuthStatusMessage>(`/academics/curricula/${entryId}`, {
    method: "DELETE",
    requireCsrf: true,
  });
}

// Course Offerings
export async function fetchCourseOfferings(params?: {
  academic_term_id?: string;
  program_id?: string;
  department_id?: string;
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<CourseOfferingItem>> {
  return apiRequest<PaginatedResponse<CourseOfferingItem>>(
    `/academics/offerings${buildQuery(params ?? {})}`
  );
}

export async function fetchCourseOffering(offeringId: string): Promise<CourseOfferingItem> {
  return apiRequest<CourseOfferingItem>(`/academics/offerings/${offeringId}`);
}

export async function createCourseOffering(
  payload: CourseOfferingCreateRequest
): Promise<CourseOfferingItem> {
  return apiRequest<CourseOfferingItem>("/academics/offerings", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateCourseOffering(
  offeringId: string,
  payload: CourseOfferingUpdateRequest
): Promise<CourseOfferingItem> {
  return apiRequest<CourseOfferingItem>(`/academics/offerings/${offeringId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function transitionCourseOfferingStatus(
  offeringId: string,
  status: CourseOfferingStatus
): Promise<CourseOfferingItem> {
  return apiRequest<CourseOfferingItem>(`/academics/offerings/${offeringId}/status`, {
    method: "POST",
    body: { status },
    requireCsrf: true,
  });
}

// Course Sections
export async function fetchOfferingSections(
  offeringId: string
): Promise<CourseSectionListResponse> {
  return apiRequest<CourseSectionListResponse>(`/academics/offerings/${offeringId}/sections`);
}

export async function createOfferingSection(
  offeringId: string,
  payload: CourseSectionCreateRequest
): Promise<CourseSectionItem> {
  return apiRequest<CourseSectionItem>(`/academics/offerings/${offeringId}/sections`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateCourseSection(
  sectionId: string,
  payload: CourseSectionUpdateRequest
): Promise<CourseSectionItem> {
  return apiRequest<CourseSectionItem>(`/academics/sections/${sectionId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

// Course Registrations
export async function fetchSectionRegistrations(
  sectionId: string,
  params?: {
    status?: string;
    limit?: number;
    offset?: number;
  }
): Promise<PaginatedResponse<CourseRegistrationItem>> {
  return apiRequest<PaginatedResponse<CourseRegistrationItem>>(
    `/academics/sections/${sectionId}/registrations${buildQuery(params ?? {})}`
  );
}

export async function fetchCourseRegistrations(params?: {
  student_id?: string;
  section_id?: string;
  offering_id?: string;
  academic_term_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<CourseRegistrationItem>> {
  return apiRequest<PaginatedResponse<CourseRegistrationItem>>(
    `/academics/registrations${buildQuery(params ?? {})}`
  );
}

export async function registerStudentInSection(
  payload: CourseRegistrationCreateRequest
): Promise<CourseRegistrationItem> {
  return apiRequest<CourseRegistrationItem>("/academics/registrations", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function dropCourseRegistration(
  registrationId: string,
  payload: CourseRegistrationDropRequest = {}
): Promise<CourseRegistrationItem> {
  return apiRequest<CourseRegistrationItem>(`/academics/registrations/${registrationId}/drop`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}
