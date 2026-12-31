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

// ---------------------------------------------------------------------------
// Examination Management (M5 / CAMPUSOS-015)
// ---------------------------------------------------------------------------

export type ExamCycleType =
  | "midterm"
  | "end_term"
  | "supplementary"
  | "internal"
  | "practical"
  | "arrear"
  | "special";

export type ExamCycleStatus =
  | "draft"
  | "scheduled"
  | "open"
  | "in_progress"
  | "completed"
  | "results_processing"
  | "results_published"
  | "archived";

export type ExamCategory =
  | "written"
  | "practical"
  | "viva"
  | "project"
  | "internal"
  | "combined";

export type ExamStatus =
  | "draft"
  | "scheduled"
  | "active"
  | "marks_entry"
  | "verified"
  | "approved"
  | "published"
  | "archived";

export type ExamComponentType = "theory" | "practical" | "internal" | "viva" | "project";
export type ExamSessionStatus = "scheduled" | "in_progress" | "completed" | "cancelled";
export type CandidateEligibilityStatus =
  | "pending"
  | "eligible"
  | "ineligible"
  | "exempted"
  | "withdrawn";
export type CandidateEnrollmentStatus = "enrolled" | "withdrawn" | "barred";
export type SeatingStatus = "assigned" | "cancelled";
export type ExamMarkAttendanceStatus = "present" | "absent" | "exempted";
export type ExamMarkStatus = "draft" | "submitted" | "verified" | "moderated";
export type ExamResultStatus = "pass" | "fail" | "absent" | "incomplete" | "withheld";
export type ExamApprovalStatus = "pending" | "approved" | "withheld";

export interface GradingBandInput {
  grade: string;
  min_percentage: number;
  max_percentage: number;
}

export interface GradingScaleConfig {
  bands: GradingBandInput[];
}

export interface ExamCycleItem {
  id: string;
  tenant_id: string;
  academic_year_id: string;
  academic_year_code: string;
  academic_year_name: string;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  name: string;
  code: string;
  exam_type: ExamCycleType;
  start_date: string;
  end_date: string;
  eligibility_open_date: string | null;
  eligibility_close_date: string | null;
  grading_scale: GradingScaleConfig | null;
  allow_self_approval: boolean;
  status: ExamCycleStatus;
  notes: string | null;
  exam_count: number;
  approved_at: string | null;
  approved_by_user_id: string | null;
  published_at: string | null;
  published_by_user_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExamCycleCreateRequest {
  academic_year_id: string;
  academic_term_id: string;
  name: string;
  code: string;
  exam_type: ExamCycleType;
  start_date: string;
  end_date: string;
  eligibility_open_date?: string | null;
  eligibility_close_date?: string | null;
  grading_scale?: GradingScaleConfig | null;
  allow_self_approval?: boolean;
  notes?: string | null;
}

export interface AssessmentComponentInput {
  code: string;
  name: string;
  component_type?: ExamComponentType;
  max_marks: number;
  passing_marks: number;
  display_order?: number;
  is_required?: boolean;
}

export interface AssessmentComponentItem {
  id: string;
  examination_id: string;
  code: string;
  name: string;
  component_type: ExamComponentType;
  max_marks: string;
  passing_marks: string;
  display_order: number;
  is_required: boolean;
  created_at: string;
  updated_at: string;
}

export interface ExaminationItem {
  id: string;
  tenant_id: string;
  cycle_id: string;
  cycle_code: string;
  cycle_name: string;
  cycle_status: ExamCycleStatus;
  academic_term_id: string;
  academic_term_code: string;
  academic_term_name: string;
  department_id: string;
  department_code: string;
  department_name: string;
  course_id: string;
  course_code: string;
  course_title: string;
  course_offering_id: string;
  course_section_id: string;
  section_code: string;
  section_name: string;
  section_faculty_user_id: string | null;
  code: string;
  title: string;
  category: ExamCategory;
  max_marks: string;
  passing_marks: string;
  duration_minutes: number;
  primary_examiner_user_id: string | null;
  primary_examiner_name: string | null;
  instructions: string | null;
  status: ExamStatus;
  components: AssessmentComponentItem[];
  candidate_count: number;
  eligible_count: number;
  published_result_count: number;
  created_at: string;
  updated_at: string;
}

export interface ExaminationCreateRequest {
  cycle_id: string;
  course_section_id: string;
  code: string;
  title: string;
  category?: ExamCategory;
  max_marks: number;
  passing_marks: number;
  duration_minutes?: number;
  primary_examiner_user_id?: string | null;
  instructions?: string | null;
  components?: AssessmentComponentInput[];
}

export interface ExamSessionItem {
  id: string;
  tenant_id: string;
  examination_id: string;
  examination_code: string;
  examination_title: string;
  room_id: string;
  room_code: string;
  room_name: string;
  room_capacity: number;
  invigilator_user_id: string | null;
  invigilator_name: string | null;
  session_date: string;
  start_time: string;
  end_time: string;
  timezone: string;
  allocated_capacity: number;
  assigned_seats_count: number;
  status: ExamSessionStatus;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExamSessionCreateRequest {
  room_id: string;
  invigilator_user_id?: string | null;
  session_date: string;
  start_time: string;
  end_time: string;
  timezone: string;
  allocated_capacity: number;
  notes?: string | null;
}

export interface ExamConflictItem {
  conflict_type: string;
  severity: "blocking" | "warning";
  message: string;
  conflicting_entity_id: string | null;
  conflicting_code: string | null;
}

export interface ExamConflictCheckResponse {
  examination_id: string;
  has_blocking_conflicts: boolean;
  conflicts: ExamConflictItem[];
}

export interface CandidateAttendanceInfo {
  informational_only: boolean;
  marked_sessions: number;
  attended_sessions: number;
  attendance_rate: string | null;
}

export interface ExaminationCandidateItem {
  id: string;
  tenant_id: string;
  examination_id: string;
  course_section_id: string;
  student_id: string;
  student_number: string;
  student_full_name: string;
  course_registration_id: string;
  registration_status: string;
  examination_session_id: string | null;
  seat_code: string | null;
  room_code: string | null;
  hall_ticket_number: string | null;
  eligibility_status: CandidateEligibilityStatus;
  eligibility_reason: string | null;
  eligibility_decided_at: string | null;
  eligibility_decided_by_user_id: string | null;
  enrollment_status: CandidateEnrollmentStatus;
  attendance_visible: boolean;
  attendance_info: CandidateAttendanceInfo | null;
  created_at: string;
  updated_at: string;
}

export interface ExaminationSeatingItem {
  id: string;
  examination_id: string;
  examination_session_id: string;
  candidate_id: string;
  student_id: string;
  student_number: string;
  student_full_name: string;
  hall_ticket_number: string | null;
  room_id: string;
  room_code: string;
  room_name: string;
  seat_code: string;
  status: SeatingStatus;
  notes: string | null;
  assigned_at: string;
  assigned_by_user_id: string | null;
}

export interface MarkEntryInput {
  candidate_id: string;
  component_id: string;
  attendance_status: ExamMarkAttendanceStatus;
  marks_obtained?: number | null;
  remarks?: string | null;
}

export interface ExaminationMarkItem {
  id: string;
  examination_id: string;
  component_id: string;
  component_code: string;
  component_name: string;
  candidate_id: string;
  student_id: string;
  student_number: string;
  student_full_name: string;
  attendance_status: ExamMarkAttendanceStatus;
  marks_obtained: string | null;
  max_marks_snapshot: string;
  status: ExamMarkStatus;
  moderation_delta: string | null;
  moderation_reason: string | null;
  remarks: string | null;
  entered_by_user_id: string | null;
  entered_at: string | null;
  verified_by_user_id: string | null;
  verified_at: string | null;
  updated_at: string;
}

export interface ExaminationResultItem {
  id: string;
  examination_id: string;
  examination_code: string;
  examination_title: string;
  cycle_id: string;
  cycle_code: string;
  cycle_name: string;
  course_code: string;
  course_title: string;
  section_code: string;
  candidate_id: string;
  student_id: string;
  student_number: string;
  student_full_name: string;
  total_marks_obtained: string;
  max_marks: string;
  percentage: string;
  grade: string | null;
  result_status: ExamResultStatus;
  approval_status: ExamApprovalStatus;
  calculated_at: string;
  approved_at: string | null;
  is_published: boolean;
  published_at: string | null;
  last_corrected_at: string | null;
  last_correction_reason: string | null;
}

export interface StudentPublishedResultItem {
  result_id: string;
  examination_id: string;
  examination_code: string;
  examination_title: string;
  cycle_code: string;
  cycle_name: string;
  exam_type: ExamCycleType;
  academic_term_code: string;
  academic_term_name: string;
  course_code: string;
  course_title: string;
  section_code: string;
  total_marks_obtained: string;
  max_marks: string;
  percentage: string;
  grade: string | null;
  result_status: ExamResultStatus;
  published_at: string;
  last_corrected_at: string | null;
}

export interface StudentPublishedResultListResponse {
  student_id: string;
  student_number: string;
  student_full_name: string;
  items: StudentPublishedResultItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ExaminationSummaryReportItem {
  examination_id: string;
  examination_code: string;
  examination_title: string;
  cycle_code: string;
  course_code: string;
  section_code: string;
  status: ExamStatus;
  candidate_count: number;
  eligible_count: number;
  ineligible_count: number;
  pending_eligibility_count: number;
  seated_count: number;
  marks_verified_count: number;
  result_approved_count: number;
  result_published_count: number;
  pass_count: number;
  fail_count: number;
  absent_count: number;
}

export interface ExaminationAuditEventItem {
  id: string;
  tenant_id: string;
  cycle_id: string | null;
  examination_id: string | null;
  examination_session_id: string | null;
  candidate_id: string | null;
  mark_id: string | null;
  result_id: string | null;
  student_id: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  action: string;
  previous_value_json: Record<string, unknown> | null;
  new_value_json: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}


// ---------------------------------------------------------------------------
// Finance & Fees Management Foundation (CAMPUSOS-016)
// ---------------------------------------------------------------------------

export type FinanceCategoryStatus = "active" | "inactive";
export type FeeStructureStatus = "draft" | "active" | "archived";
export type FeeAssignmentStatus = "assigned" | "invoiced" | "waived" | "cancelled";
export type FeeInvoiceStatus =
  | "draft"
  | "issued"
  | "partially_paid"
  | "paid"
  | "overdue"
  | "cancelled";
export type FeeAdjustmentType = "waiver" | "discount" | "late_fee" | "correction";
export type FeePaymentMethod =
  | "cash"
  | "bank_transfer"
  | "card_external"
  | "upi_external"
  | "cheque"
  | "other_manual";
export type FeePaymentStatus = "pending_verification" | "verified" | "rejected" | "reversed";
export type FeeReceiptStatus = "issued" | "reversed";

export interface FinancePolicyItem {
  tenant_id: string;
  default_currency: string;
  allow_self_payment_verification: boolean;
  updated_by_user_id: string | null;
  updated_at: string | null;
}

export interface FeeCategoryItem {
  id: string;
  code: string;
  name: string;
  description: string | null;
  is_mandatory_default: boolean;
  status: FinanceCategoryStatus;
  created_at: string;
  updated_at: string;
}

export interface FeeStructureItem {
  id: string;
  fee_category_id: string;
  category_code: string;
  category_name: string;
  academic_year_id: string;
  academic_year_code: string;
  academic_year_name: string;
  academic_term_id: string | null;
  academic_term_code: string | null;
  program_id: string | null;
  program_code: string | null;
  program_name: string | null;
  name: string;
  description: string | null;
  currency: string;
  amount: string;
  effective_from: string;
  effective_to: string | null;
  is_mandatory: boolean;
  status: FeeStructureStatus;
  created_at: string;
  updated_at: string;
}

export interface FeeAssignmentItem {
  id: string;
  student_id: string;
  student_number: string;
  student_name: string;
  student_academic_association_id: string;
  fee_structure_id: string;
  fee_category_id: string;
  academic_year_id: string;
  academic_term_id: string | null;
  program_id: string | null;
  program_code: string | null;
  structure_name_snapshot: string;
  category_code_snapshot: string;
  currency: string;
  amount_snapshot: string;
  due_date: string | null;
  status: FeeAssignmentStatus;
  bulk_batch_id: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface BulkAssignmentExclusion {
  student_id: string;
  student_number: string;
  student_name: string;
  reason: string;
}

export interface FeeBulkAssignmentResponse {
  fee_structure_id: string;
  dry_run: boolean;
  bulk_batch_id: string | null;
  assigned_count: number;
  excluded_count: number;
  assigned: FeeAssignmentItem[];
  excluded: BulkAssignmentExclusion[];
}

export interface FeeInvoiceLineItem {
  id: string;
  student_fee_assignment_id: string | null;
  fee_category_id: string;
  category_code_snapshot: string;
  category_name_snapshot: string;
  description_snapshot: string;
  currency: string;
  quantity: number;
  unit_amount: string;
  line_total: string;
}

export interface FeeInvoiceAdjustmentItem {
  id: string;
  adjustment_type: FeeAdjustmentType;
  currency: string;
  amount: string;
  reason: string;
  created_by_user_id: string | null;
  created_at: string;
}

export interface FeeInvoiceItem {
  id: string;
  invoice_number: string | null;
  student_id: string;
  student_number: string;
  student_name: string;
  academic_year_id: string | null;
  academic_term_id: string | null;
  program_id: string | null;
  program_code: string | null;
  issue_date: string | null;
  due_date: string;
  is_overdue: boolean;
  currency: string;
  subtotal_amount: string;
  adjustment_amount: string;
  total_amount: string;
  paid_amount: string;
  outstanding_amount: string;
  status: FeeInvoiceStatus;
  notes: string | null;
  issued_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  items: FeeInvoiceLineItem[];
  adjustments: FeeInvoiceAdjustmentItem[];
  created_at: string;
  updated_at: string;
}

export interface FeeAllocationItem {
  id: string;
  payment_id: string;
  invoice_id: string;
  invoice_number: string | null;
  currency: string;
  amount: string;
  status: "active" | "reversed";
  created_at: string;
  reversed_at: string | null;
  reversal_reason: string | null;
}

export interface FeeReceiptSummary {
  id: string;
  receipt_number: string;
  payment_id: string;
  student_id: string;
  student_number: string;
  student_name: string;
  currency: string;
  amount: string;
  payment_method: FeePaymentMethod;
  payment_date: string;
  external_reference: string | null;
  status: FeeReceiptStatus;
  issued_at: string;
  reversed_at: string | null;
  reversal_reason: string | null;
  notice: string;
}

export interface FeePaymentItem {
  id: string;
  student_id: string;
  student_number: string;
  student_name: string;
  target_invoice_id: string | null;
  currency: string;
  amount: string;
  allocated_amount: string;
  refunded_amount: string;
  unallocated_amount: string;
  payment_date: string;
  payment_method: FeePaymentMethod;
  external_reference: string | null;
  payer_name: string | null;
  notes: string | null;
  status: FeePaymentStatus;
  recorded_by_user_id: string;
  verified_by_user_id: string | null;
  verified_at: string | null;
  verification_note: string | null;
  rejection_reason: string | null;
  reversed_by_user_id: string | null;
  reversed_at: string | null;
  reversal_reason: string | null;
  receipt: FeeReceiptSummary | null;
  allocations: FeeAllocationItem[];
  created_at: string;
  updated_at: string;
}

export interface CurrencySummaryItem {
  currency: string;
  total_invoiced: string;
  verified_paid: string;
  pending_verification_amount: string;
  unallocated_credit: string;
  refunded_amount: string;
  outstanding_balance: string;
  overdue_balance: string;
}

export interface StudentFeeStatementResponse {
  student_id: string;
  student_number: string;
  student_name: string;
  student_status: string;
  currency_summaries: CurrencySummaryItem[];
  assignments: FeeAssignmentItem[];
  invoices: FeeInvoiceItem[];
  verified_payments: FeePaymentItem[];
  pending_payments: FeePaymentItem[];
  other_payments: FeePaymentItem[];
  receipts: FeeReceiptSummary[];
}

export interface FinanceSummaryReportResponse {
  currency_summaries: CurrencySummaryItem[];
  invoice_counts_by_status: Record<string, number>;
  payment_counts_by_status: Record<string, number>;
  overdue_invoice_count: number;
  active_fee_structures_count: number;
}

export interface FinanceAuditEventItem {
  id: string;
  entity_type: string;
  entity_id: string;
  student_id: string | null;
  actor_user_id: string | null;
  action: string;
  previous_value_json: Record<string, unknown> | null;
  new_value_json: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}


// ---------------------------------------------------------------------------
// Faculty & HR Management Foundation (CAMPUSOS-017)
// ---------------------------------------------------------------------------

export type EmployeeType = "faculty" | "administrative" | "technical" | "support" | "other";
export type EmploymentStatus = "draft" | "active" | "on_leave" | "suspended" | "terminated";
export type EmploymentType = "permanent" | "contract" | "visiting" | "temporary" | "other";
export type AcademicRank =
  | "professor"
  | "associate_professor"
  | "assistant_professor"
  | "lecturer"
  | "visiting_faculty"
  | "emeritus"
  | "other";
export type FacultyStatus = "active" | "on_leave" | "inactive" | "retired";
export type EmploymentHistoryEventType =
  | "initial_appointment"
  | "profile_update"
  | "designation_change"
  | "department_transfer"
  | "employment_type_change"
  | "status_change"
  | "leave_change"
  | "suspension"
  | "termination"
  | "reactivation";

export interface FacultyProfileSummary {
  id: string;
  employee_id: string;
  department_id: string;
  department_code: string;
  department_name: string;
  academic_rank: AcademicRank;
  highest_qualification: string | null;
  specialization: string | null;
  research_interests: string | null;
  professional_bio: string | null;
  orcid_or_scholar_id: string | null;
  faculty_joining_date: string;
  faculty_status: FacultyStatus;
  is_eligible_for_teaching: boolean;
  created_at: string;
  updated_at: string;
}

export interface FacultyProfileItem extends FacultyProfileSummary {
  employee_number: string;
  full_name: string;
  preferred_name: string | null;
  work_email: string | null;
  user_id: string | null;
  employment_status: EmploymentStatus;
  designation: string;
}

export interface EmployeeItem {
  id: string;
  employee_number: string;
  user_id: string | null;
  membership_id: string | null;
  department_id: string;
  department_code: string;
  department_name: string;
  reporting_manager_employee_id: string | null;
  reporting_manager_name: string | null;
  full_name: string;
  preferred_name: string | null;
  employee_type: EmployeeType;
  employment_status: EmploymentStatus;
  employment_type: EmploymentType;
  designation: string;
  job_title: string;
  work_email: string | null;
  work_phone: string | null;
  office_location: string | null;
  joining_date: string;
  employment_end_date: string | null;
  has_faculty_profile: boolean;
  faculty_status: FacultyStatus | null;
  created_at: string;
  updated_at: string;
}

export interface EmployeeDetailItem extends EmployeeItem {
  notes: string | null;
  faculty_profile: FacultyProfileSummary | null;
}

export interface EmploymentHistoryItem {
  id: string;
  employee_id: string;
  event_type: EmploymentHistoryEventType;
  effective_date: string;
  previous_values_json: Record<string, unknown> | null;
  new_values_json: Record<string, unknown> | null;
  reason: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  created_at: string;
}

export interface EligibleFacultyHrItem {
  employee_id: string;
  employee_number: string;
  user_id: string;
  full_name: string;
  work_email: string | null;
  department_id: string;
  department_code: string;
  department_name: string;
  academic_rank: AcademicRank;
  specialization: string | null;
}

export interface LinkableUserItem {
  user_id: string;
  membership_id: string;
  email: string;
  full_name: string;
  role_keys: string[];
  already_linked_employee_id: string | null;
}

export interface DepartmentHeadcountItem {
  department_id: string;
  department_code: string;
  department_name: string;
  total_employees: number;
  active_employees: number;
  active_faculty: number;
}

export interface HrReportSummaryResponse {
  total_employees: number;
  active_employees: number;
  on_leave_employees: number;
  suspended_employees: number;
  terminated_employees: number;
  draft_employees: number;
  active_faculty_profiles: number;
  unlinked_staff_count: number;
  department_breakdown: DepartmentHeadcountItem[];
}

export interface HrAuditEventItem {
  id: string;
  entity_type: "employee" | "faculty_profile";
  entity_id: string;
  actor_user_id: string | null;
  action: string;
  previous_value_json: Record<string, unknown> | null;
  new_value_json: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}


export interface MyHrProfileResponse {
  employee: EmployeeDetailItem | null;
  history: EmploymentHistoryItem[];
}

export type CampusOperationalStatus = "active" | "inactive" | "maintenance" | "closed";
export type BuildingType =
  | "academic"
  | "administrative"
  | "laboratory"
  | "library"
  | "auditorium_complex"
  | "sports_complex"
  | "mixed_use"
  | "utility"
  | "other";
export type FacilityRoomType =
  | "classroom"
  | "lecture_hall"
  | "laboratory"
  | "computer_lab"
  | "seminar_room"
  | "auditorium"
  | "meeting_room"
  | "library_space"
  | "sports_facility"
  | "office"
  | "other";
export type FacilityRoomStatus = "operational" | "maintenance" | "closed" | "decommissioned";
export type AssetCategory =
  | "av_equipment"
  | "it_hardware"
  | "lab_instrument"
  | "hvac"
  | "electrical"
  | "furniture"
  | "safety_equipment"
  | "sports_gear"
  | "other";
export type AssetOperationalStatus = "operational" | "maintenance" | "out_of_service" | "retired";
export type MaintenanceCategory =
  | "electrical"
  | "plumbing"
  | "hvac"
  | "civil_structural"
  | "it_av"
  | "lab_equipment"
  | "cleaning_sanitation"
  | "safety_security"
  | "furniture"
  | "other";
export type MaintenancePriority = "low" | "medium" | "high" | "critical";
export type MaintenanceStatus =
  | "submitted"
  | "acknowledged"
  | "assigned"
  | "in_progress"
  | "resolved"
  | "closed"
  | "cancelled";
export type MaintenanceHistoryEventType =
  | "created"
  | "acknowledged"
  | "assigned"
  | "started"
  | "resolved"
  | "reopened"
  | "closed"
  | "cancelled"
  | "note_added";

export interface FacilityCampusItem {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  address: string | null;
  city: string | null;
  state_region: string | null;
  country_code: string | null;
  postal_code: string | null;
  location_description: string | null;
  timezone: string;
  operational_status: CampusOperationalStatus;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  building_count: number;
  room_count: number;
  created_at: string;
  updated_at: string;
}

export interface FacilityBuildingItem {
  id: string;
  tenant_id: string;
  campus_id: string;
  campus_code: string;
  campus_name: string;
  code: string;
  name: string;
  description: string | null;
  total_floors: number;
  building_type: BuildingType;
  operational_status: CampusOperationalStatus;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  floor_count: number;
  room_count: number;
  created_at: string;
  updated_at: string;
}

export interface FacilityFloorItem {
  id: string;
  tenant_id: string;
  campus_id: string;
  building_id: string;
  floor_code: string;
  display_name: string;
  sort_order: number;
  description: string | null;
  operational_status: CampusOperationalStatus;
  room_count: number;
  created_at: string;
  updated_at: string;
}

export interface FacilityRoomItem {
  id: string;
  tenant_id: string;
  campus_id: string;
  campus_code: string;
  campus_name: string;
  building_id: string;
  building_code: string;
  building_name: string;
  floor_id: string;
  floor_code: string;
  floor_name: string;
  department_id: string | null;
  department_code: string | null;
  department_name: string | null;
  room_code: string;
  room_name: string;
  room_type: FacilityRoomType;
  capacity: number;
  operational_status: FacilityRoomStatus;
  is_accessible: boolean;
  accessibility_notes: string | null;
  description: string | null;
  notes: string | null;
  linked_academic_room_id: string | null;
  academic_room_status: string | null;
  open_maintenance_count: number;
  blocking_maintenance_count: number;
  asset_count: number;
  created_at: string;
  updated_at: string;
}

export interface UnlinkedAcademicRoomItem {
  id: string;
  room_code: string;
  room_name: string;
  building: string | null;
  room_type: string;
  capacity: number;
  status: string;
  department_id: string | null;
}

export interface RoomScheduleImpactSlot {
  schedule_kind: "timetable_session" | "examination_session";
  schedule_id: string;
  parent_id: string;
  parent_status: string;
  code_or_name: string;
  course_code: string;
  day_or_date: string;
  start_time: string;
  end_time: string;
  timezone: string;
}

export interface MaintenanceRequestItem {
  id: string;
  tenant_id: string;
  request_number: string;
  campus_id: string;
  campus_code: string;
  campus_name: string;
  building_id: string | null;
  building_code: string | null;
  building_name: string | null;
  room_id: string | null;
  room_code: string | null;
  room_name: string | null;
  asset_id: string | null;
  asset_code: string | null;
  asset_name: string | null;
  category: MaintenanceCategory;
  priority: MaintenancePriority;
  title: string;
  description: string;
  blocks_scheduling: boolean;
  maintenance_start_at: string | null;
  maintenance_end_at: string | null;
  status: MaintenanceStatus;
  reported_by_user_id: string;
  reported_by_name: string | null;
  assigned_to_user_id: string | null;
  assigned_to_name: string | null;
  acknowledged_at: string | null;
  assigned_at: string | null;
  started_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  cancelled_at: string | null;
  resolution_notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface MaintenanceImpactResponse {
  facility_room_id: string;
  linked_academic_room_id: string | null;
  room_code: string;
  operational_status: FacilityRoomStatus;
  scheduling_available: boolean;
  unavailable_reason: string | null;
  impacted_timetable_sessions: RoomScheduleImpactSlot[];
  impacted_examination_sessions: RoomScheduleImpactSlot[];
  active_blocking_maintenance: MaintenanceRequestItem[];
}

export interface FacilityAssetItem {
  id: string;
  tenant_id: string;
  asset_code: string;
  campus_id: string;
  campus_code: string;
  campus_name: string;
  building_id: string | null;
  building_code: string | null;
  building_name: string | null;
  room_id: string | null;
  room_code: string | null;
  room_name: string | null;
  name: string;
  category: AssetCategory;
  manufacturer: string | null;
  model_number: string | null;
  serial_number: string | null;
  installation_date: string | null;
  operational_status: AssetOperationalStatus;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface MaintenanceHistoryItem {
  id: string;
  maintenance_request_id: string;
  event_type: MaintenanceHistoryEventType;
  from_status: MaintenanceStatus | null;
  to_status: MaintenanceStatus | null;
  assigned_to_user_id: string | null;
  assigned_to_name: string | null;
  reason: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  created_at: string;
}

export interface MaintenanceRequestDetailItem extends MaintenanceRequestItem {
  history: MaintenanceHistoryItem[];
  impacted_timetable_sessions: RoomScheduleImpactSlot[];
  impacted_examination_sessions: RoomScheduleImpactSlot[];
}

export interface MaintenanceAssigneeItem {
  user_id: string;
  full_name: string;
  email: string;
  role_keys: string[];
}

export interface FacilitiesCampusBreakdownItem {
  campus_id: string;
  campus_code: string;
  campus_name: string;
  buildings: number;
  rooms: number;
  operational_rooms: number;
  open_maintenance_requests: number;
}

export interface FacilitiesSummaryResponse {
  total_campuses: number;
  active_campuses: number;
  total_buildings: number;
  total_rooms: number;
  operational_rooms: number;
  maintenance_rooms: number;
  closed_rooms: number;
  total_room_capacity: number;
  linked_academic_rooms: number;
  unlinked_academic_rooms: number;
  total_assets: number;
  operational_assets: number;
  open_maintenance_requests: number;
  critical_open_requests: number;
  campus_breakdown: FacilitiesCampusBreakdownItem[];
}

export interface FacilityAuditEventItem {
  id: string;
  tenant_id: string;
  entity_type: string;
  entity_id: string;
  actor_user_id: string | null;
  actor_name: string | null;
  action: string;
  previous_value_json: Record<string, unknown> | null;
  new_value_json: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}


// ------------------------------------------------------------------
// CAMPUSOS-019 — Placement & Career Management Foundation
// ------------------------------------------------------------------

export type EmployerRelationshipStatus =
  | "prospective"
  | "active_partner"
  | "preferred"
  | "on_hold"
  | "inactive";

export type PlacementActiveStatus = "active" | "inactive";

export type PlacementOpportunityType =
  | "full_time"
  | "internship"
  | "graduate_trainee"
  | "apprenticeship"
  | "contract"
  | "other";

export type PlacementWorkMode = "onsite" | "hybrid" | "remote";
export type CompensationInterval = "annual" | "monthly" | "hourly" | "total" | "unpaid";

export type OpportunityStatus =
  | "draft"
  | "open"
  | "closed"
  | "filled"
  | "cancelled"
  | "archived";

export type DriveStatus =
  | "draft"
  | "scheduled"
  | "open"
  | "in_progress"
  | "completed"
  | "cancelled"
  | "archived";

export type PlacementEligibilityStatus = "eligible" | "ineligible" | "requires_review";

export type PlacementApplicationStatus =
  | "draft"
  | "submitted"
  | "shortlisted"
  | "rejected"
  | "selected"
  | "offer_issued"
  | "offer_accepted"
  | "offer_declined"
  | "placed"
  | "withdrawn";

export type InterviewStageType =
  | "screening"
  | "aptitude_test"
  | "technical"
  | "hr"
  | "case_study"
  | "panel"
  | "other";

export type InterviewMode = "in_person" | "online_link" | "phone" | "panel_room" | "other";
export type InterviewStatus = "scheduled" | "rescheduled" | "completed" | "cancelled" | "no_show";
export type InterviewOutcome = "pending" | "passed" | "failed" | "on_hold";

export type OfferStatus =
  | "pending_student_response"
  | "accepted"
  | "declined"
  | "withdrawn"
  | "expired"
  | "verified_placed";

export type OutcomeVerificationStatus = "pending_verification" | "verified" | "revoked";

export interface EmployerContactItem {
  id: string;
  tenant_id: string;
  employer_id: string;
  full_name: string;
  designation: string | null;
  email: string | null;
  phone: string | null;
  is_primary: boolean;
  status: PlacementActiveStatus;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface EmployerItem {
  id: string;
  tenant_id: string;
  employer_code: string;
  name: string;
  industry: string;
  website: string | null;
  business_email: string | null;
  business_phone: string | null;
  city: string | null;
  state_region: string | null;
  country_code: string | null;
  address: string | null;
  description: string | null;
  relationship_status: EmployerRelationshipStatus;
  status: PlacementActiveStatus;
  contacts: EmployerContactItem[];
  created_at: string;
  updated_at: string;
}

export interface PlacementOpportunityItem {
  id: string;
  tenant_id: string;
  opportunity_code: string;
  employer_id: string;
  employer_name: string;
  employer_industry: string;
  academic_year_id: string | null;
  department_id: string | null;
  title: string;
  description: string | null;
  opportunity_type: PlacementOpportunityType;
  work_mode: PlacementWorkMode;
  location: string | null;
  required_skills: string[];
  eligible_department_ids: string[];
  eligible_program_ids: string[];
  eligible_cohorts: string[];
  min_cgpa: string | null;
  min_percentage_score: string | null;
  max_active_backlogs: number | null;
  compensation_amount: string | null;
  compensation_currency: string | null;
  compensation_interval: CompensationInterval;
  vacancy_count: number | null;
  accepted_count: number;
  remaining_vacancies: number | null;
  applications_open_at: string;
  applications_close_at: string;
  status: OpportunityStatus;
  scope_classification?: "institution_wide" | "department_scoped";
  criteria_version: number;
  created_at: string;
  updated_at: string;
}

export interface DriveLinkedOpportunitySummary {
  id: string;
  opportunity_code: string;
  title: string;
  employer_name: string;
  opportunity_type: PlacementOpportunityType;
  status: OpportunityStatus;
  scope_classification?: "institution_wide" | "department_scoped";
}

export interface PlacementDriveItem {
  id: string;
  tenant_id: string;
  drive_code: string;
  employer_id: string | null;
  employer_name: string | null;
  academic_year_id: string | null;
  name: string;
  description: string | null;
  application_open_at: string;
  application_close_at: string;
  drive_start_date: string | null;
  drive_end_date: string | null;
  instructions: string | null;
  participating_department_ids: string[];
  participating_program_ids: string[];
  eligible_cohorts: string[];
  min_cgpa_override: string | null;
  min_percentage_override: string | null;
  max_backlogs_override: number | null;
  opportunities: DriveLinkedOpportunitySummary[];
  status: DriveStatus;
  scope_classification?: "institution_wide" | "department_scoped";
  criteria_version: number;
  created_at: string;
  updated_at: string;
}

export interface EligibilityReasonItem {
  rule: string;
  status: "passed" | "failed" | "unknown_requires_review";
  message: string;
  observed_value: string | null;
  required_value: string | null;
}

export interface EligibilityEvaluationResponse {
  student_id: string;
  student_number: string;
  opportunity_id: string;
  drive_id: string | null;
  eligibility_status: PlacementEligibilityStatus;
  preliminary_status?: PlacementEligibilityStatus;
  requires_staff_verification?: boolean;
  verification_notice?: string | null;
  criteria_version: number;
  evaluated_criteria: Record<string, unknown>;
  reasons: EligibilityReasonItem[];
  can_submit_application: boolean;
}

export interface PlacementApplicationItem {
  id: string;
  tenant_id: string;
  application_number: string;
  opportunity_id: string;
  opportunity_code: string;
  opportunity_title: string;
  employer_id: string;
  employer_name: string;
  drive_id: string | null;
  drive_code: string | null;
  drive_name: string | null;
  student_id: string;
  student_number: string;
  student_name: string;
  department_id: string;
  department_code: string;
  program_id: string;
  program_code: string;
  eligibility_status: PlacementEligibilityStatus;
  eligibility_reasons: EligibilityReasonItem[];
  evaluated_criteria_version: number;
  evaluated_criteria: Record<string, unknown>;
  is_eligibility_verified?: boolean;
  pending_staff_verification?: boolean;
  eligibility_verified_by_user_id?: string | null;
  eligibility_verified_at?: string | null;
  eligibility_verification_notes: string | null;
  status: PlacementApplicationStatus;
  student_statement: string | null;
  staff_review_notes: string | null;
  submitted_at: string | null;
  shortlisted_at: string | null;
  rejected_at: string | null;
  selected_at: string | null;
  withdrawn_at: string | null;
  decision_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface PlacementApplicationStatusHistoryItem {
  id: string;
  from_status: string | null;
  to_status: string;
  reason: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  created_at: string;
}

export interface InterviewStageItem {
  id: string;
  tenant_id: string;
  opportunity_id: string;
  drive_id: string | null;
  stage_order: number;
  name: string;
  stage_type: InterviewStageType;
  description: string | null;
  is_mandatory: boolean;
  status: "active" | "archived";
  created_at: string;
}

export interface PlacementInterviewItem {
  id: string;
  tenant_id: string;
  application_id: string;
  application_number: string;
  opportunity_id: string;
  opportunity_title: string;
  student_id: string;
  student_name: string;
  student_number: string;
  stage_id: string;
  stage_name: string;
  stage_order: number;
  interviewer_user_id: string | null;
  interviewer_name: string | null;
  scheduled_start_at: string;
  scheduled_end_at: string;
  mode: InterviewMode;
  location_or_instructions: string | null;
  student_instructions: string | null;
  status: InterviewStatus;
  outcome: InterviewOutcome;
  staff_notes: string | null;
  outcome_recorded_at: string | null;
  created_at: string;
}

export interface PlacementOfferItem {
  id: string;
  tenant_id: string;
  offer_number: string;
  application_id: string;
  application_number: string;
  opportunity_id: string;
  opportunity_title: string;
  employer_id: string;
  employer_name: string;
  student_id: string;
  student_number: string;
  student_name: string;
  compensation_amount: string | null;
  compensation_currency: string | null;
  compensation_interval: CompensationInterval;
  offer_date: string;
  response_deadline: string;
  offer_terms_summary: string | null;
  status: OfferStatus;
  student_response_at: string | null;
  student_response_note: string | null;
  verified_by_user_id: string | null;
  verified_at: string | null;
  staff_notes: string | null;
  created_at: string;
}

export interface PlacementOutcomeItem {
  id: string;
  tenant_id: string;
  outcome_number: string;
  offer_id: string;
  offer_number: string;
  application_id: string;
  opportunity_id: string;
  opportunity_title: string;
  employer_id: string;
  employer_name: string;
  student_id: string;
  student_number: string;
  student_name: string;
  department_id: string;
  department_code: string;
  program_id: string;
  program_code: string;
  outcome_category: PlacementOpportunityType;
  verification_status: OutcomeVerificationStatus;
  verified_compensation_amount: string | null;
  verified_compensation_currency: string | null;
  joining_date: string | null;
  verification_notes: string | null;
  verified_by_user_id: string | null;
  verified_at: string | null;
  correction_reason: string | null;
  last_corrected_at: string | null;
  created_at: string;
}

export interface PlacementApplicationDetailResponse {
  application: PlacementApplicationItem;
  history: PlacementApplicationStatusHistoryItem[];
  interviews: PlacementInterviewItem[];
  active_offer: PlacementOfferItem | null;
}

export interface PlacementDepartmentBreakdownItem {
  department_id: string;
  department_code: string;
  department_name: string;
  total_applications: number;
  shortlisted_count: number;
  offers_accepted: number;
  verified_placements: number;
}

export interface PlacementSummaryResponse {
  active_employers: number;
  open_opportunities: number;
  active_drives: number;
  total_applications: number;
  shortlisted_applications: number;
  offers_issued: number;
  offers_accepted: number;
  verified_placements: number;
  verified_internships: number;
  department_breakdown: PlacementDepartmentBreakdownItem[];
}

export interface PlacementAuditEventItem {
  id: string;
  entity_type: string;
  entity_id: string;
  actor_user_id: string | null;
  actor_name: string | null;
  action: string;
  previous_value_json: Record<string, unknown> | null;
  new_value_json: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}


// ------------------------------------------------------------------
// CAMPUSOS-020 — Student Services & Support Management Foundation
// ------------------------------------------------------------------

export type ServiceCategoryStatus = "active" | "inactive";
export type ServiceRequestPriority = "low" | "normal" | "high" | "urgent";
export type ServiceStudentPriority = "low" | "normal" | "high";
export type ServiceRequestStatus =
  | "submitted"
  | "triaged"
  | "in_progress"
  | "waiting_for_student"
  | "resolved"
  | "closed"
  | "withdrawn"
  | "cancelled";
export type ServiceMessageVisibility = "public" | "internal_note";
export type ServiceMessageSenderRole = "student" | "staff" | "system";

export interface ServiceDepartmentOptionItem {
  id: string;
  code: string;
  name: string;
}

export interface ServiceCategoryItem {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  description: string | null;
  department_id: string | null;
  department_code: string | null;
  department_name: string | null;
  default_priority: ServiceRequestPriority;
  display_order: number;
  status: ServiceCategoryStatus;
  created_at: string;
  updated_at: string;
}

export interface ServiceMessageItem {
  id: string;
  request_id: string;
  author_user_id: string | null;
  author_name: string | null;
  sender_role: ServiceMessageSenderRole;
  visibility: ServiceMessageVisibility;
  body: string;
  created_at: string;
}

export interface ServiceStatusHistoryItem {
  id: string;
  from_status: string | null;
  to_status: string;
  actor_user_id: string | null;
  actor_name: string | null;
  reason: string | null;
  public_reason?: string | null;
  created_at: string;
}

export interface ServiceAssignmentHistoryItem {
  id: string;
  event_type: "assigned" | "reassigned" | "unassigned";
  from_department_id: string | null;
  to_department_id: string | null;
  from_department_name: string | null;
  to_department_name: string | null;
  from_assignee_user_id: string | null;
  to_assignee_user_id: string | null;
  from_assignee_name: string | null;
  to_assignee_name: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  reason: string | null;
  created_at: string;
}

export interface ServiceRequestItem {
  id: string;
  tenant_id: string;
  request_number: string;
  category_id: string;
  category_code: string;
  category_name: string;
  student_id: string;
  student_number: string;
  student_name: string;
  department_id: string | null;
  department_code: string | null;
  department_name: string | null;
  assigned_service_team: string;
  assigned_to_user_id: string | null;
  assigned_to_name: string | null;
  assigned_at: string | null;
  subject: string;
  description: string;
  priority: ServiceRequestPriority;
  status: ServiceRequestStatus;
  resolution_summary: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  withdrawn_at: string | null;
  cancelled_at: string | null;
  status_reason: string | null;
  public_status_reason?: string | null;
  reopen_count: number;
  last_reopened_at: string | null;
  can_student_reply: boolean;
  can_student_withdraw: boolean;
  can_student_reopen: boolean;
  created_at: string;
  updated_at: string;
}

export interface ServiceRequestDetailResponse {
  request: ServiceRequestItem;
  messages: ServiceMessageItem[];
  status_history: ServiceStatusHistoryItem[];
  assignment_history: ServiceAssignmentHistoryItem[];
}

export interface ServiceAssigneeCandidateItem {
  user_id: string;
  full_name: string;
  email: string;
  role_key: string;
  role_name: string;
  scope_type: string;
  scope_id: string | null;
}

export interface ServiceCategoryBreakdownItem {
  category_id: string;
  category_code: string;
  category_name: string;
  total_requests: number;
  open_requests: number;
}

export interface StudentServicesSummaryResponse {
  total_requests: number;
  submitted_count: number;
  triaged_count: number;
  in_progress_count: number;
  waiting_for_student_count: number;
  resolved_count: number;
  closed_count: number;
  withdrawn_count: number;
  cancelled_count: number;
  unassigned_active_count: number;
  urgent_active_count: number;
  active_categories_count: number;
  category_breakdown: ServiceCategoryBreakdownItem[];
}

export interface ServiceAuditEventItem {
  id: string;
  tenant_id: string;
  entity_type: string;
  entity_id: string;
  actor_user_id: string | null;
  actor_name: string | null;
  action: string;
  previous_value: Record<string, unknown> | null;
  new_value: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}


// ---------------------------------------------------------------------------
// Research & Institutional Development Management (CAMPUSOS-021)
// ---------------------------------------------------------------------------

export type ResearchCategory =
  | "basic_research"
  | "applied_research"
  | "experimental_development"
  | "institutional_grant"
  | "consultancy"
  | "innovation";

export type ResearchProjectStatus =
  | "draft"
  | "submitted"
  | "under_review"
  | "approved"
  | "active"
  | "suspended"
  | "completed"
  | "rejected"
  | "cancelled";

export type ResearchConfidentialityLevel = "public" | "internal" | "confidential" | "restricted";

export type ResearchParticipantType = "faculty" | "employee" | "student" | "external_collaborator";

export type ResearchTeamRole =
  | "principal_investigator"
  | "co_investigator"
  | "researcher"
  | "student_researcher"
  | "external_collaborator"
  | "advisor";

export type ResearchProposalStatus = "draft" | "submitted" | "under_review" | "approved" | "rejected";
export type ResearchProposalDecision = "approved" | "rejected";

export type ResearchFundingType =
  | "internal_seed"
  | "government_grant"
  | "industry_sponsored"
  | "international_grant"
  | "philanthropic"
  | "consultancy"
  | "other";

export type ResearchFundingStatus = "draft" | "active" | "on_hold" | "completed" | "cancelled";

export type ResearchBudgetHead =
  | "equipment"
  | "consumables"
  | "travel"
  | "fellowship_stipend"
  | "manpower"
  | "publication_fee"
  | "overhead"
  | "other";

export type ResearchAllocationStatus = "active" | "exhausted" | "closed";

export type ResearchMilestoneStatus =
  | "pending"
  | "in_progress"
  | "submitted"
  | "completed"
  | "cancelled";

export type ResearchMilestoneSubmissionState =
  | "not_submitted"
  | "submitted"
  | "approved"
  | "revision_requested";

export type ResearchOutputType =
  | "journal_article"
  | "conference_paper"
  | "book"
  | "book_chapter"
  | "patent_reference"
  | "dataset"
  | "other";

export type ResearchPublicationVerificationStatus =
  | "unverified"
  | "pending_verification"
  | "verified"
  | "needs_revision"
  | "rejected";

export interface ResearchDepartmentOption {
  id: string;
  code: string;
  name: string;
}

export interface ResearchAcademicOptionsResponse {
  programs: Array<{ id: string; code: string; name: string; department_id: string }>;
  terms: Array<{ id: string; code: string; name: string; academic_year_id: string }>;
}

export interface ResearchParticipantCandidateItem {
  user_id: string;
  membership_id: string;
  full_name: string;
  email: string;
  participant_type: "faculty" | "employee" | "student";
  employee_id: string | null;
  faculty_profile_id: string | null;
  student_id: string | null;
  student_number: string | null;
  department_id: string | null;
  designation: string | null;
}

export interface ResearchProjectItem {
  id: string;
  tenant_id: string;
  project_code: string;
  title: string;
  abstract: string;
  detailed_description: string | null;
  internal_notes: string | null;
  research_area: string;
  research_category: ResearchCategory;
  department_id: string;
  department_code: string | null;
  department_name: string | null;
  academic_program_id: string | null;
  academic_program_code: string | null;
  academic_program_name: string | null;
  academic_term_id: string | null;
  academic_term_code: string | null;
  academic_term_name: string | null;
  pi_user_id: string;
  pi_name: string | null;
  pi_membership_id: string;
  pi_employee_id: string | null;
  pi_faculty_profile_id: string | null;
  start_date: string;
  planned_end_date: string;
  actual_completion_date: string | null;
  status: ResearchProjectStatus;
  confidentiality_level: ResearchConfidentialityLevel;
  status_reason: string | null;
  submitted_at: string | null;
  approved_at: string | null;
  activated_at: string | null;
  suspended_at: string | null;
  completed_at: string | null;
  rejected_at: string | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchTeamMemberItem {
  id: string;
  tenant_id: string;
  project_id: string;
  participant_type: ResearchParticipantType;
  role_in_project: ResearchTeamRole;
  user_id: string | null;
  member_name: string;
  member_email: string | null;
  membership_id: string | null;
  employee_id: string | null;
  faculty_profile_id: string | null;
  student_id: string | null;
  student_number: string | null;
  external_name: string | null;
  external_email: string | null;
  external_affiliation: string | null;
  external_orcid: string | null;
  start_date: string;
  end_date: string | null;
  is_active: boolean;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchProjectStatusHistoryItem {
  id: string;
  from_status: string | null;
  to_status: string;
  actor_user_id: string | null;
  actor_name: string | null;
  reason: string | null;
  created_at: string;
}

export interface ResearchProjectDetailResponse {
  project: ResearchProjectItem;
  team_members: ResearchTeamMemberItem[];
  status_history: ResearchProjectStatusHistoryItem[];
}

export interface ResearchProposalItem {
  id: string;
  tenant_id: string;
  proposal_code: string;
  project_id: string | null;
  project_code: string | null;
  project_title: string | null;
  department_id: string;
  department_code: string | null;
  department_name: string | null;
  submitted_by_user_id: string;
  submitted_by_name: string | null;
  title: string;
  abstract: string;
  research_area: string;
  estimated_budget: string;
  requested_funding_amount: string;
  currency: string;
  version_number: number;
  submission_date: string | null;
  submitted_at: string | null;
  status: ResearchProposalStatus;
  assigned_reviewer_user_id: string | null;
  assigned_reviewer_name: string | null;
  review_decision: ResearchProposalDecision | null;
  decision_reason: string | null;
  applicant_feedback: string | null;
  internal_reviewer_notes: string | null;
  decided_by_user_id: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchProposalVersionItem {
  id: string;
  version_number: number;
  title: string;
  abstract: string;
  research_area: string;
  estimated_budget: string;
  requested_funding_amount: string;
  currency: string;
  created_at: string;
}

export interface ResearchProposalReviewHistoryItem {
  id: string;
  version_number: number;
  event_type: string;
  from_status: string | null;
  to_status: string;
  decision: string | null;
  decision_reason: string | null;
  applicant_feedback: string | null;
  internal_reviewer_notes: string | null;
  reviewer_user_id: string | null;
  reviewer_name: string | null;
  actor_user_id: string | null;
  actor_name: string | null;
  created_at: string;
}

export interface ResearchProposalDetailResponse {
  proposal: ResearchProposalItem;
  versions: ResearchProposalVersionItem[];
  reviews: ResearchProposalReviewHistoryItem[];
}

export interface ResearchFundingAllocationItem {
  id: string;
  tenant_id: string;
  award_id: string;
  budget_head: ResearchBudgetHead;
  description: string | null;
  fiscal_year: string | null;
  allocated_amount: string;
  utilized_amount: string;
  remaining_amount: string;
  currency: string;
  status: ResearchAllocationStatus;
  created_at: string;
  updated_at: string;
}

export interface ResearchFundingAwardItem {
  id: string;
  tenant_id: string;
  award_code: string;
  project_id: string;
  project_code: string | null;
  project_title: string | null;
  proposal_id: string | null;
  department_id: string;
  department_code: string | null;
  department_name: string | null;
  funding_source: string;
  funding_type: ResearchFundingType;
  sponsor_name: string;
  award_reference_number: string;
  awarded_amount: string;
  allocated_total: string;
  utilized_total: string;
  unallocated_amount: string;
  currency: string;
  start_date: string;
  end_date: string;
  status: ResearchFundingStatus;
  finance_cost_center_code: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchFundingAwardDetailResponse {
  award: ResearchFundingAwardItem;
  allocations: ResearchFundingAllocationItem[];
}

export interface ResearchMilestoneItem {
  id: string;
  tenant_id: string;
  project_id: string;
  project_code: string | null;
  project_title: string | null;
  title: string;
  description: string | null;
  responsible_member_id: string | null;
  responsible_member_name: string | null;
  planned_due_date: string;
  actual_completion_date: string | null;
  status: ResearchMilestoneStatus;
  submission_state: ResearchMilestoneSubmissionState;
  deliverable_description: string | null;
  evidence_reference_code: string | null;
  evidence_summary: string | null;
  review_feedback: string | null;
  submitted_at: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchPublicationAuthorItem {
  id: string;
  team_member_id: string | null;
  user_id: string | null;
  author_name: string;
  author_order: number;
  is_corresponding: boolean;
  affiliation: string | null;
}

export interface ResearchPublicationItem {
  id: string;
  tenant_id: string;
  output_code: string;
  project_id: string | null;
  project_code: string | null;
  project_title: string | null;
  department_id: string;
  department_code: string | null;
  department_name: string | null;
  title: string;
  output_type: ResearchOutputType;
  publication_date: string | null;
  publication_year: number | null;
  doi: string | null;
  external_identifier: string | null;
  venue_name: string | null;
  publisher: string | null;
  volume_issue_pages: string | null;
  public_summary: string | null;
  is_public_metadata: boolean;
  internal_notes: string | null;
  verification_status: ResearchPublicationVerificationStatus;
  verification_notes: string | null;
  verified_by_user_id: string | null;
  verified_at: string | null;
  authors: ResearchPublicationAuthorItem[];
  created_at: string;
  updated_at: string;
}

export interface ResearchSummaryResponse {
  total_projects: number;
  active_projects: number;
  pending_review_projects: number;
  total_proposals: number;
  pending_review_proposals: number;
  total_funding_awards: number;
  total_milestones: number;
  pending_milestone_reviews: number;
  total_publications: number;
  verified_publications: number;
  funding_totals_by_currency: Array<{
    currency: string;
    awarded_total: string;
    allocated_total: string;
    utilized_total: string;
  }>;
}

export interface ResearchReportsResponse {
  summary: ResearchSummaryResponse;
  projects_by_status: Record<string, number>;
  proposals_by_status: Record<string, number>;
  publications_by_type: Record<string, number>;
  publications_by_verification: Record<string, number>;
  department_breakdown: Array<{
    department_id: string;
    department_code: string;
    department_name: string;
    project_count: number;
    active_project_count: number;
    proposal_count: number;
    verified_publication_count: number;
  }>;
}

export interface ResearchAuditEventItem {
  id: string;
  entity_type: string;
  entity_id: string;
  actor_user_id: string | null;
  actor_name: string | null;
  action: string;
  previous_value_json: Record<string, unknown> | null;
  new_value_json: Record<string, unknown> | null;
  reason: string | null;
  correlation_id: string | null;
  created_at: string;
}

// --- Communication, Workflows & Analytics (CAMPUSOS-022) ---

export type AnnouncementCategory =
  | "general"
  | "academic"
  | "examination"
  | "finance"
  | "placement"
  | "student_services"
  | "research"
  | "governance"
  | "emergency";

export type AnnouncementPriority = "low" | "normal" | "high" | "urgent";
export type AnnouncementAudienceScope = "institution" | "department" | "role" | "program";
export type AnnouncementStatus =
  | "draft"
  | "pending_approval"
  | "approved"
  | "scheduled"
  | "published"
  | "archived"
  | "rejected";
export type AudienceTargetType = "all_institution" | "department" | "role" | "program";

export type NotificationCategory =
  | "announcement"
  | "workflow_task"
  | "academic"
  | "examination"
  | "finance"
  | "placement"
  | "student_service"
  | "research"
  | "security"
  | "system";
export type NotificationStatus = "unread" | "read";
export type NotificationDigestMode = "immediate" | "daily_summary" | "in_app_only";

export type WorkflowDomain =
  | "admissions"
  | "examinations"
  | "finance"
  | "research"
  | "announcement"
  | "general";
export type WorkflowDefinitionStatus = "draft" | "active" | "deprecated";
export type WorkflowAssignmentType = "role" | "department_role" | "specific_user";
export type WorkflowEntityType =
  | "comms_announcement"
  | "admission_application"
  | "examination"
  | "fee_payment"
  | "research_proposal"
  | "institutional_request";
export type WorkflowInstanceStatus =
  | "in_progress"
  | "returned_for_correction"
  | "approved"
  | "rejected"
  | "cancelled";
export type WorkflowTaskStatus =
  | "pending"
  | "approved"
  | "rejected"
  | "returned"
  | "cancelled"
  | "escalated";
export type DomainActionStatus =
  | "not_required"
  | "pending"
  | "succeeded"
  | "failed_retryable"
  | "reconciled";

export interface AnnouncementAttachmentRef {
  ref_code: string;
  label: string;
  mime_type: string;
  size_bytes?: number | null;
}

export interface AnnouncementAudienceItem {
  id: string;
  target_type: AudienceTargetType;
  department_id: string | null;
  role_key: string | null;
  program_id: string | null;
  created_at: string;
}

export interface AnnouncementItem {
  id: string;
  tenant_id: string;
  announcement_code: string;
  title: string;
  summary: string | null;
  body: string;
  internal_notes: string | null;
  reviewer_comments: string | null;
  category: AnnouncementCategory;
  priority: AnnouncementPriority;
  audience_scope: AnnouncementAudienceScope;
  department_id: string | null;
  academic_year_id: string | null;
  academic_term_id: string | null;
  program_id: string | null;
  status: AnnouncementStatus;
  requires_approval: boolean;
  requires_acknowledgement: boolean;
  is_mandatory: boolean;
  attachment_refs: AnnouncementAttachmentRef[];
  publish_at: string | null;
  starts_at: string | null;
  expires_at: string | null;
  submitted_by_user_id: string | null;
  approved_by_user_id: string | null;
  approved_at: string | null;
  published_by_user_id: string | null;
  published_at: string | null;
  archived_at: string | null;
  workflow_instance_id: string | null;
  audiences: AnnouncementAudienceItem[];
  my_read_at: string | null;
  my_acknowledged_at: string | null;
  read_count: number;
  acknowledged_count: number;
  created_at: string;
  updated_at: string;
}

export interface NotificationItem {
  id: string;
  tenant_id: string;
  recipient_user_id: string;
  category: NotificationCategory;
  priority: AnnouncementPriority;
  is_mandatory: boolean;
  title: string;
  body: string;
  entity_type: string | null;
  entity_id: string | null;
  action_url: string | null;
  dedupe_key: string;
  status: NotificationStatus;
  read_at: string | null;
  source_event_type: string;
  created_at: string;
}

export interface NotificationListResponse extends PaginatedResponse<NotificationItem> {
  unread_count: number;
}

export interface NotificationPreferenceResponse {
  id: string | null;
  tenant_id: string;
  user_id: string;
  announcements_enabled: boolean;
  workflow_tasks_enabled: boolean;
  academics_exams_enabled: boolean;
  finance_enabled: boolean;
  placement_services_enabled: boolean;
  digest_mode: NotificationDigestMode;
  updated_at: string | null;
}

export interface WorkflowStepItem {
  id: string;
  definition_id: string;
  step_order: number;
  step_key: string;
  name: string;
  assignment_type: WorkflowAssignmentType;
  assigned_role_key: string | null;
  assigned_department_id: string | null;
  assigned_user_id: string | null;
  required_domain_permission: string | null;
  min_approvals: number;
  allow_return_for_correction: boolean;
  escalation_hours: number | null;
  escalate_to_role_key: string | null;
}

export interface WorkflowDefinitionItem {
  id: string;
  tenant_id: string;
  definition_key: string;
  version_number: number;
  name: string;
  description: string | null;
  target_domain: WorkflowDomain;
  status: WorkflowDefinitionStatus;
  require_maker_checker: boolean;
  sla_hours: number;
  steps: WorkflowStepItem[];
  created_at: string;
  updated_at: string;
}

export interface WorkflowTaskItem {
  id: string;
  tenant_id: string;
  instance_id: string;
  step_id: string;
  step_order: number;
  assignment_type: WorkflowAssignmentType;
  assigned_role_key: string | null;
  assigned_department_id: string | null;
  assigned_user_id: string | null;
  required_domain_permission: string | null;
  status: WorkflowTaskStatus;
  due_at: string | null;
  escalated_at: string | null;
  escalated_to_role_key: string | null;
  escalation_reason: string | null;
  acted_by_user_id: string | null;
  acted_at: string | null;
  decision_comment: string | null;
  decision_reason: string | null;
  instance_code: string | null;
  instance_title: string | null;
  target_domain: WorkflowDomain | null;
  entity_type: WorkflowEntityType | null;
  entity_id: string | null;
  department_id: string | null;
  requester_user_id: string | null;
  created_at: string;
}

export interface WorkflowHistoryItem {
  id: string;
  instance_id: string;
  task_id: string | null;
  event_type: string;
  from_status: string | null;
  to_status: string;
  step_order: number;
  actor_user_id: string;
  comment: string | null;
  reason: string | null;
  created_at: string;
}

export interface WorkflowInstanceItem {
  id: string;
  tenant_id: string;
  instance_code: string;
  definition_id: string;
  definition_version: number;
  target_domain: WorkflowDomain;
  entity_type: WorkflowEntityType;
  entity_id: string;
  department_id: string | null;
  title: string;
  summary: string | null;
  status: WorkflowInstanceStatus;
  current_step_order: number;
  requester_user_id: string;
  completed_at: string | null;
  cancelled_reason: string | null;
  status_reason?: string | null;
  domain_action_status?: DomainActionStatus;
  domain_action_type?: string | null;
  domain_action_attempt_count?: number;
  domain_action_last_error?: string | null;
  domain_action_executed_at?: string | null;
  tasks: WorkflowTaskItem[];
  history: WorkflowHistoryItem[];
  created_at: string;
  updated_at: string;
}

export interface CommsWorkflowAuditEventItem {
  id: string;
  entity_type: string;
  entity_id: string;
  action: string;
  actor_user_id: string;
  reason: string | null;
  previous_snapshot: Record<string, unknown> | null;
  new_snapshot: Record<string, unknown> | null;
  correlation_id: string;
  created_at: string;
}

export interface MetricDefinitionItem {
  key: string;
  category: string;
  label: string;
  formula: string;
  unit: string;
}

export interface AnalyticsCategorySection {
  category: string;
  title: string;
  available: boolean;
  scope: "institution" | "department" | "self" | "unavailable";
  unavailable_reason: string | null;
  metrics: Record<string, number | string | null>;
}

export interface AnalyticsDashboardResponse {
  scope_mode: "institution" | "department" | "self";
  department_id: string | null;
  window_days: number;
  generated_at: string;
  deferred_metrics: string[];
  metric_definitions: MetricDefinitionItem[];
  sections: AnalyticsCategorySection[];
}

export interface CwfContextOptionsResponse {
  departments: Array<{ id: string; code: string; name: string }>;
  programs: Array<{ id: string; code: string; name: string; department_id: string }>;
  academic_years: Array<{ id: string; code: string; name: string }>;
  academic_terms: Array<{ id: string; code: string; name: string }>;
  roles: string[];
}
