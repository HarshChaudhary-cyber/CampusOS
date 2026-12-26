export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
}

export interface DependencyCheck {
  status: string;
  detail: string;
}

export interface ReadinessResponse {
  status: string;
  checks: Record<string, DependencyCheck>;
}

export interface ApiProbeState {
  state: "loading" | "connected" | "degraded" | "unreachable";
  health: HealthResponse | null;
  readiness: ReadinessResponse | null;
  errorMessage: string | null;
}

export interface OidcProviderSummary {
  id: string;
  name: string;
  status: string;
}

export interface AuthPolicyResponse {
  allow_self_registration: boolean;
  require_email_verification: boolean;
  oidc_configured: boolean;
  oidc_providers: OidcProviderSummary[];
}

export interface ActiveRoleDescriptor {
  role_key: string;
  scope_type: string;
  scope_id: string | null;
}

export interface AuthUserResponse {
  id: string;
  email: string;
  full_name: string;
  status: string;
  email_verified: boolean;
  active_session_id: string | null;
  tenant_id: string | null;
  tenant_slug: string | null;
  tenant_name: string | null;
  active_membership_id: string | null;
  membership_status: string;
  active_roles: ActiveRoleDescriptor[];
  effective_permissions: string[];
  platform_roles: string[];
  platform_permissions: string[];
}

export interface UserMembershipSummary {
  membership_id: string;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  is_active_context: boolean;
}

export interface MembershipRoleBindingItem {
  assignment_id: string;
  role_key: string;
  role_name: string;
  scope_type: string;
  scope_id: string | null;
  assigned_at: string;
}

export interface ActiveContextResponse {
  tenant_id: string | null;
  tenant_slug: string | null;
  tenant_name: string | null;
  membership_id: string | null;
  membership_status: string;
  roles: MembershipRoleBindingItem[];
  effective_permissions: string[];
  platform_roles: string[];
  platform_permissions: string[];
}

export interface TenantMemberSummary {
  membership_id: string;
  user_id: string;
  email: string;
  full_name: string;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  approved_at: string | null;
  suspended_at: string | null;
  revoked_at: string | null;
  status_reason: string | null;
  roles: MembershipRoleBindingItem[];
}

export interface InvitationCreatedResponse {
  invitation_id: string;
  tenant_id: string;
  invited_email: string;
  role_key: string;
  scope_type: string;
  scope_id: string | null;
  expires_at: string;
  invitation_token_dev_preview: string | null;
  delivery_status: string;
}

export interface AcceptInvitationResponse {
  membership_id: string;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  status: string;
}

export interface RoleCatalogItem {
  id: string;
  key: string;
  name: string;
  scope_category: string;
  max_scope: string;
  description: string;
  permissions: string[];
}

export interface DepartmentItem {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  status: string;
}

export interface AuthzAuditEventItem {
  id: string;
  tenant_id: string | null;
  actor_user_id: string | null;
  target_user_id: string | null;
  membership_id: string | null;
  action: string;
  outcome: string;
  resource_type: string | null;
  resource_id: string | null;
  reason: string | null;
  correlation_id: string;
  occurred_at: string;
}

export interface SessionSummary {
  id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  ip_prefix: string | null;
  user_agent_summary: string | null;
  is_current: boolean;
}

export interface SessionsListResponse {
  items: SessionSummary[];
}

export interface AuthStatusMessage {
  status: string;
  detail: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface RegisterPayload {
  email: string;
  full_name: string;
  password: string;
}

export interface ChangePasswordPayload {
  current_password: string;
  new_password: string;
}

export type AcademicLifecycleStatus = "draft" | "active" | "completed" | "archived";
export type CatalogEntityStatus = "draft" | "active" | "archived";
export type DegreeType = "undergraduate" | "postgraduate" | "diploma" | "doctoral" | "certificate";
export type CourseType = "core" | "elective" | "practical" | "project" | "seminar";
export type CurriculumCategory = "core" | "elective" | "practical" | "project" | "audit";

export interface AcademicYearItem {
  id: string;
  tenant_id: string;
  name: string;
  code: string;
  start_date: string;
  end_date: string;
  status: AcademicLifecycleStatus;
  created_at: string;
  updated_at: string;
}

export interface AcademicTermItem {
  id: string;
  tenant_id: string;
  academic_year_id: string;
  academic_year_code: string;
  academic_year_name: string;
  name: string;
  code: string;
  start_date: string;
  end_date: string;
  status: AcademicLifecycleStatus;
  created_at: string;
  updated_at: string;
}

export interface ProgramItem {
  id: string;
  tenant_id: string;
  department_id: string;
  department_code: string;
  department_name: string;
  name: string;
  code: string;
  description: string | null;
  degree_type: DegreeType;
  duration_semesters: number;
  status: CatalogEntityStatus;
  created_at: string;
  updated_at: string;
}

export interface CourseItem {
  id: string;
  tenant_id: string;
  department_id: string;
  department_code: string;
  department_name: string;
  code: string;
  title: string;
  description: string | null;
  credits: number;
  course_type: CourseType;
  status: CatalogEntityStatus;
  created_at: string;
  updated_at: string;
}

export interface CurriculumEntryItem {
  id: string;
  tenant_id: string;
  program_id: string;
  program_code: string;
  program_name: string;
  department_id: string;
  course_id: string;
  course_code: string;
  course_title: string;
  course_credits: number;
  curriculum_version: number;
  academic_year_id: string | null;
  academic_year_code: string | null;
  semester_number: number;
  course_category: CurriculumCategory;
  is_mandatory: boolean;
  created_at: string;
  updated_at: string;
}

export interface PaginatedResponse<T> {
  tenant_id: string;
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export type AdmissionCycleStatus = "draft" | "scheduled" | "open" | "closed" | "archived";
export type ApplicantStatus = "active" | "inactive" | "archived";
export type ApplicationStatus =
  | "draft"
  | "submitted"
  | "under_review"
  | "approved"
  | "rejected"
  | "withdrawn";
export type FormFieldType =
  | "text"
  | "textarea"
  | "number"
  | "integer"
  | "boolean"
  | "date"
  | "select";

export interface FormFieldSchema {
  key: string;
  label: string;
  field_type: FormFieldType;
  required: boolean;
  options?: string[] | null;
  min_length?: number | null;
  max_length?: number | null;
  min_value?: number | null;
  max_value?: number | null;
  help_text?: string | null;
}

export interface FormSchemaDefinition {
  fields: FormFieldSchema[];
}

export interface CycleProgramInput {
  program_id: string;
  intake_capacity?: number | null;
  is_active?: boolean;
}

export interface CycleProgramItem {
  program_id: string;
  program_code: string;
  program_name: string;
  department_id: string;
  intake_capacity: number | null;
  is_active: boolean;
}

export interface AdmissionCycleSummaryItem {
  id: string;
  tenant_id: string;
  academic_year_id: string | null;
  academic_year_code: string | null;
  academic_year_name: string | null;
  name: string;
  code: string;
  start_date: string;
  end_date: string;
  application_open_date: string;
  application_close_date: string;
  status: AdmissionCycleStatus;
  program_count: number;
  created_at: string;
  updated_at: string;
}

export interface AdmissionCycleDetailItem extends AdmissionCycleSummaryItem {
  description: string | null;
  admin_notes: string | null;
  form_schema: FormSchemaDefinition;
  programs: CycleProgramItem[];
  opened_at: string | null;
  closed_at: string | null;
  archived_at: string | null;
}

export interface ApplicantSummaryItem {
  id: string;
  tenant_id: string;
  full_name: string;
  normalized_email: string;
  status: ApplicantStatus;
  created_at: string;
  updated_at: string;
}

export interface ApplicantDetailItem extends ApplicantSummaryItem {
  phone_number: string | null;
  date_of_birth: string | null;
  contact_address: string | null;
  city: string | null;
  state: string | null;
  country_code: string | null;
  guardian_name: string | null;
  guardian_phone: string | null;
}

export interface ApplicationStatusHistoryItem {
  id: string;
  from_status: ApplicationStatus | null;
  to_status: ApplicationStatus;
  changed_by_user_id: string | null;
  notes: string | null;
  correlation_id: string | null;
  created_at: string;
}

export interface ApplicationSummaryItem {
  id: string;
  tenant_id: string;
  application_number: string;
  cycle_id: string;
  cycle_code: string;
  cycle_name: string;
  applicant_id: string;
  applicant_name: string;
  applicant_email: string;
  program_id: string;
  program_code: string;
  program_name: string;
  department_id: string;
  status: ApplicationStatus;
  converted_student_id?: string | null;
  converted_student_number?: string | null;
  submitted_at: string | null;
  reviewed_at: string | null;
  decision_at: string | null;
  withdrawn_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApplicationDetailItem extends ApplicationSummaryItem {
  submitted_data: Record<string, unknown>;
  submitted_by_user_id: string | null;
  reviewed_by_user_id: string | null;
  review_notes: string | null;
  decision_by_user_id: string | null;
  decision_notes: string | null;
  withdrawn_by_user_id: string | null;
  withdrawal_reason: string | null;
  created_by_user_id: string | null;
  updated_by_user_id: string | null;
  status_history: ApplicationStatusHistoryItem[];
}

export type StudentStatus = "enrolled" | "on_leave" | "graduated" | "withdrawn" | "suspended";
export type AcademicAssociationStatus = "active" | "completed" | "deferred" | "discontinued";

export interface StudentAcademicAssociationItem {
  id: string;
  student_id: string;
  department_id: string;
  department_code: string;
  department_name: string;
  program_id: string;
  program_code: string;
  program_name: string;
  academic_year_id: string | null;
  academic_year_code: string | null;
  academic_year_name: string | null;
  academic_term_id: string | null;
  academic_term_code: string | null;
  academic_term_name: string | null;
  cohort_label: string;
  academic_status: AcademicAssociationStatus;
  is_primary: boolean;
  effective_from: string;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface StudentSummaryItem {
  id: string;
  tenant_id: string;
  student_number: string;
  full_name: string;
  preferred_name: string | null;
  status: StudentStatus;
  enrolled_at: string;
  program_id: string;
  program_code: string;
  program_name: string;
  department_id: string;
  department_code: string;
  department_name: string;
  academic_year_id: string | null;
  academic_year_code: string | null;
  cohort_label: string;
  academic_status: AcademicAssociationStatus;
  created_at: string;
  updated_at: string;
}

export interface StudentDetailItem extends StudentSummaryItem {
  admission_application_id: string;
  application_number: string;
  cycle_id: string;
  cycle_code: string;
  cycle_name: string;
  applicant_id: string;
  user_id: string | null;
  institutional_email: string | null;
  phone_number: string | null;
  emergency_contact_name: string | null;
  emergency_contact_phone: string | null;
  created_by_user_id: string | null;
  updated_by_user_id: string | null;
  academic_associations: StudentAcademicAssociationItem[];
}

export interface StudentConvertRequest {
  application_id: string;
  academic_year_id?: string | null;
  academic_term_id?: string | null;
  preferred_name?: string | null;
  institutional_email?: string | null;
  notes?: string | null;
}

export interface StudentUpdateRequest {
  preferred_name?: string | null;
  institutional_email?: string | null;
  phone_number?: string | null;
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  status?: StudentStatus;
}

export interface StudentAcademicUpdateRequest {
  academic_year_id?: string | null;
  academic_term_id?: string | null;
  cohort_label?: string | null;
  academic_status?: AcademicAssociationStatus;
  notes?: string | null;
}

export interface StudentAcademicAssociationListResponse {
  tenant_id: string;
  student_id: string;
  items: StudentAcademicAssociationItem[];
}

export type CourseOfferingStatus = "draft" | "open" | "closed" | "archived";
export type CourseSectionStatus = "open" | "closed" | "archived";
export type CourseRegistrationStatus = "registered" | "dropped";

export interface CourseOfferingItem {
  id: string;
  tenant_id: string;
  department_id: string;
  department_code: string;
  department_name: string;
  course_id: string;
  course_code: string;
  course_title: string;
  course_credits: number;
  course_type: string;
  academic_year_id: string;
  academic_year_code: string;
  academic_year_name: string;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  academic_term_status: string;
  program_id: string | null;
  program_code: string | null;
  program_name: string | null;
  status: CourseOfferingStatus;
  notes: string | null;
  section_count: number;
  total_capacity: number;
  total_enrolled: number;
  created_at: string;
  updated_at: string;
}

export interface CourseOfferingCreateRequest {
  course_id: string;
  academic_term_id: string;
  program_id?: string | null;
  notes?: string | null;
}

export interface CourseOfferingUpdateRequest {
  program_id?: string | null;
  notes?: string | null;
}

export interface CourseSectionItem {
  id: string;
  tenant_id: string;
  offering_id: string;
  section_code: string;
  section_name: string;
  max_capacity: number;
  current_enrollment: number;
  remaining_seats: number;
  status: CourseSectionStatus;
  faculty_user_id: string | null;
  room_reference: string | null;
  created_at: string;
  updated_at: string;
}

export interface CourseSectionListResponse {
  tenant_id: string;
  offering_id: string;
  items: CourseSectionItem[];
  total: number;
}

export interface CourseSectionCreateRequest {
  section_code: string;
  section_name: string;
  max_capacity: number;
  status?: CourseSectionStatus;
  faculty_user_id?: string | null;
  room_reference?: string | null;
}

export interface CourseSectionUpdateRequest {
  section_name?: string;
  max_capacity?: number;
  status?: CourseSectionStatus;
  faculty_user_id?: string | null;
  room_reference?: string | null;
}

export interface CourseRegistrationItem {
  id: string;
  tenant_id: string;
  student_id: string;
  student_number: string;
  student_name: string;
  student_status: string;
  program_id: string | null;
  program_code: string | null;
  cohort_label: string | null;
  offering_id: string;
  course_id: string;
  course_code: string;
  course_title: string;
  course_credits: number;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  section_id: string;
  section_code: string;
  section_name: string;
  status: CourseRegistrationStatus;
  registered_at: string;
  dropped_at: string | null;
  drop_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface CourseRegistrationCreateRequest {
  student_id: string;
  section_id: string;
}

export interface CourseRegistrationDropRequest {
  reason?: string | null;
}

export type RoomType =
  | "lecture_hall"
  | "classroom"
  | "laboratory"
  | "seminar_room"
  | "auditorium";
export type RoomStatus = "active" | "inactive" | "maintenance" | "archived";
export type TimetableStatus = "draft" | "review" | "approved" | "published";
export type DayOfWeek =
  | "monday"
  | "tuesday"
  | "wednesday"
  | "thursday"
  | "friday"
  | "saturday"
  | "sunday";
export type SessionType = "lecture" | "tutorial" | "practical" | "laboratory" | "seminar";
export type ConflictSeverity = "blocking" | "warning";

export interface AcademicRoomItem {
  id: string;
  tenant_id: string;
  department_id: string | null;
  department_code: string | null;
  department_name: string | null;
  room_code: string;
  room_name: string;
  building: string | null;
  capacity: number;
  room_type: RoomType;
  status: RoomStatus;
  created_at: string;
  updated_at: string;
}

export interface RoomAvailabilitySlot {
  timetable_id: string;
  timetable_name: string;
  timetable_status: TimetableStatus;
  timetable_version: number;
  timezone: string;
  session_id: string;
  course_code: string;
  section_code: string;
  day_of_week: DayOfWeek;
  start_time: string;
  end_time: string;
  effective_start_date: string;
  effective_end_date: string;
  session_type: SessionType;
}

export interface RoomAvailabilityResponse {
  room_id: string;
  room_code: string;
  room_name: string;
  slots: RoomAvailabilitySlot[];
}

export interface EligibleFacultyItem {
  user_id: string;
  full_name: string;
  email: string;
  scope_type: string;
  scope_id: string | null;
}

export interface ScheduleConflictItem {
  conflict_type: string;
  severity: ConflictSeverity;
  day_of_week: DayOfWeek;
  start_time: string;
  end_time: string;
  affected_session_ids: string[];
  room_id: string | null;
  room_code: string | null;
  faculty_user_id: string | null;
  faculty_name: string | null;
  course_section_id: string | null;
  section_codes: string[];
  course_codes: string[];
  affected_student_count: number | null;
  explanation: string;
  suggested_resolution: string;
}

export interface TimetableValidationResponse {
  timetable_id: string;
  tenant_id: string;
  status: TimetableStatus;
  checked_at: string;
  session_count: number;
  has_blocking_conflicts: boolean;
  blocking_count: number;
  warning_count: number;
  conflicts: ScheduleConflictItem[];
}

export interface TimetableSessionItem {
  id: string;
  tenant_id: string;
  timetable_id: string;
  course_offering_id: string;
  course_id: string;
  course_code: string;
  course_title: string;
  course_credits: number;
  course_section_id: string;
  section_code: string;
  section_name: string;
  section_enrollment: number;
  section_max_capacity: number;
  faculty_user_id: string | null;
  faculty_name: string | null;
  room_id: string;
  room_code: string;
  room_name: string;
  room_capacity: number;
  day_of_week: DayOfWeek;
  start_time: string;
  end_time: string;
  effective_start_date: string;
  effective_end_date: string;
  session_type: SessionType;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface TimetableSessionWriteResponse {
  session: TimetableSessionItem;
  validation: TimetableValidationResponse;
}

export interface TimetableItem {
  id: string;
  tenant_id: string;
  academic_year_id: string;
  academic_year_code: string;
  academic_year_name: string;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  academic_term_status: string;
  department_id: string;
  department_code: string;
  department_name: string;
  program_id: string | null;
  program_code: string | null;
  program_name: string | null;
  version_number: number;
  source_timetable_id: string | null;
  name: string;
  status: TimetableStatus;
  timezone: string;
  effective_start_date: string;
  effective_end_date: string;
  notes: string | null;
  session_count: number;
  blocking_conflict_count: number;
  submitted_for_review_at: string | null;
  approved_at: string | null;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface TimetableDetailItem extends TimetableItem {
  sessions: TimetableSessionItem[];
  validation: TimetableValidationResponse;
}

export type AttendanceSessionStatus = "open" | "submitted" | "locked";
export type AttendanceMarkStatus = "present" | "absent" | "late" | "excused";
export type AttendanceAuditAction =
  | "session_opened"
  | "records_marked"
  | "session_submitted"
  | "session_locked"
  | "session_reopened"
  | "record_corrected";

export interface AttendanceSummaryCounts {
  eligible_count: number;
  marked_count: number;
  unmarked_count: number;
  present_count: number;
  absent_count: number;
  late_count: number;
  excused_count: number;
}

export interface ScheduledOccurrenceItem {
  timetable_id: string;
  timetable_name: string;
  timetable_timezone: string;
  timetable_session_id: string;
  academic_year_id: string;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  department_id: string;
  department_code: string;
  department_name: string;
  course_offering_id: string;
  course_code: string;
  course_title: string;
  course_section_id: string;
  section_code: string;
  section_name: string;
  room_id: string;
  room_code: string;
  room_name: string;
  faculty_user_id: string | null;
  faculty_name: string | null;
  session_type: string;
  day_of_week: string;
  occurrence_date: string;
  scheduled_start_time: string;
  scheduled_end_time: string;
  eligible_student_count: number;
  attendance_session_id: string | null;
  attendance_status: AttendanceSessionStatus | null;
  summary: AttendanceSummaryCounts | null;
  can_open: boolean;
  can_mark: boolean;
}

export interface AttendanceRosterEntry {
  student_id: string;
  student_number: string;
  student_name: string;
  institutional_email: string | null;
  student_status: string;
  course_registration_id: string;
  registration_status: string;
  registration_active: boolean;
  attendance_record_id: string | null;
  attendance_status: AttendanceMarkStatus | null;
  remark: string | null;
  marked_at: string | null;
  marked_by_user_id: string | null;
  marked_by_name: string | null;
  last_corrected_at: string | null;
  last_corrected_by_user_id: string | null;
  last_corrected_by_name: string | null;
  last_correction_reason: string | null;
}

export interface AttendanceAuditEventItem {
  id: string;
  tenant_id: string;
  attendance_session_id: string;
  attendance_record_id: string | null;
  student_id: string | null;
  student_number: string | null;
  student_name: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  action: AttendanceAuditAction;
  previous_status: string | null;
  new_status: string | null;
  reason: string | null;
  metadata_json: Record<string, unknown> | null;
  correlation_id: string | null;
  created_at: string;
}

export interface AttendanceSessionItem {
  id: string;
  tenant_id: string;
  academic_year_id: string;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  department_id: string;
  department_code: string;
  department_name: string;
  timetable_id: string;
  timetable_name: string;
  timetable_session_id: string;
  course_offering_id: string;
  course_code: string;
  course_title: string;
  course_section_id: string;
  section_code: string;
  section_name: string;
  faculty_user_id: string | null;
  faculty_name: string | null;
  occurrence_date: string;
  scheduled_start_time: string;
  scheduled_end_time: string;
  timezone: string;
  status: AttendanceSessionStatus;
  notes: string | null;
  opened_at: string;
  opened_by_user_id: string | null;
  submitted_at: string | null;
  submitted_by_user_id: string | null;
  locked_at: string | null;
  locked_by_user_id: string | null;
  last_reopened_at: string | null;
  last_reopened_by_user_id: string | null;
  last_reopen_reason: string | null;
  created_at: string;
  updated_at: string;
  summary: AttendanceSummaryCounts;
}

export interface AttendanceSessionDetailItem extends AttendanceSessionItem {
  roster: AttendanceRosterEntry[];
  audit_events: AttendanceAuditEventItem[];
  can_mark: boolean;
  can_submit: boolean;
  can_lock: boolean;
  can_correct: boolean;
}

export interface AttendanceSessionCreateRequest {
  timetable_session_id: string;
  occurrence_date: string;
  notes?: string | null;
}

export interface AttendanceRecordMarkInput {
  student_id: string;
  status: AttendanceMarkStatus;
  remark?: string | null;
}

export interface AttendanceRecordsUpsertRequest {
  records: AttendanceRecordMarkInput[];
}

export interface AttendanceReopenRequest {
  reason: string;
}

export interface AttendanceCorrectionRequest {
  reason: string;
  corrections: AttendanceRecordMarkInput[];
}

export interface SectionAttendanceSummaryItem {
  course_offering_id: string;
  course_code: string;
  course_title: string;
  course_section_id: string;
  section_code: string;
  section_name: string;
  department_id: string;
  department_code: string;
  department_name: string;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  total_sessions: number;
  open_sessions: number;
  submitted_sessions: number;
  locked_sessions: number;
  total_marked_records: number;
  present_count: number;
  late_count: number;
  excused_count: number;
  absent_count: number;
  attendance_rate_percent: number | null;
}

export interface StudentAttendanceSummaryItem {
  student_id: string;
  student_number: string;
  student_name: string;
  course_offering_id: string;
  course_code: string;
  course_title: string;
  course_section_id: string;
  section_code: string;
  total_marked_sessions: number;
  present_count: number;
  late_count: number;
  excused_count: number;
  absent_count: number;
  attended_count: number;
  attendance_rate_percent: number | null;
}

export interface AttendanceCourseSummariesResponse {
  sections: SectionAttendanceSummaryItem[];
  students: StudentAttendanceSummaryItem[];
}

export interface StudentSelfRecordItem {
  attendance_record_id: string;
  attendance_session_id: string;
  occurrence_date: string;
  scheduled_start_time: string;
  scheduled_end_time: string;
  session_status: AttendanceSessionStatus;
  course_code: string;
  course_title: string;
  section_code: string;
  status: AttendanceMarkStatus;
  remark: string | null;
  marked_at: string;
}

export interface StudentSelfAttendanceResponse {
  student_id: string | null;
  student_number: string | null;
  student_name: string | null;
  course_summaries: StudentAttendanceSummaryItem[];
  recent_records: StudentSelfRecordItem[];
}
