import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { AttendanceApp } from "@/apps/AttendanceApp";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: vi.fn(),
    push: vi.fn(),
  }),
}));

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as Response;
}

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const DEPT_ID = "dddddddd-1111-1111-1111-111111111111";
const YEAR_ID = "11111111-aaaa-1111-1111-111111111111";
const TERM_ID = "11111111-bbbb-1111-1111-111111111111";
const OFFERING_ID = "44444444-dddd-4444-4444-444444444444";
const SECTION_ID = "55555555-eeee-5555-5555-555555555555";
const ROOM_ID = "66666666-aaaa-6666-6666-666666666666";
const FAC_ID = "77777777-bbbb-7777-7777-777777777777";
const TT_ID = "88888888-cccc-8888-8888-888888888888";
const TT_SESS_ID = "99999999-eeee-9999-9999-999999999999";
const ATT_SESS_ID = "aaaa1111-2222-3333-4444-555555555555";
const STU_1_ID = "11111111-1111-1111-1111-111111111111";
const STU_2_ID = "22222222-2222-2222-2222-222222222222";

function buildUser(
  roleKey: string,
  permissions: string[],
  scopeType = "DEPARTMENT",
  scopeId: string | null = DEPT_ID,
  userId = FAC_ID
) {
  return {
    id: userId,
    email: `${roleKey}@alpha.edu`,
    full_name: "Dr. Priya CS Faculty",
    status: "active",
    email_verified: true,
    active_session_id: "88888888-1111-1111-1111-111111111111",
    tenant_id: TENANT_ID,
    tenant_slug: "alpha-u",
    tenant_name: "Alpha University",
    active_membership_id: "77777777-1111-1111-1111-111111111111",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: scopeType, scope_id: scopeId }],
    effective_permissions: permissions,
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("AttendanceApp UI unit tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("opens scheduled class, marks students without auto-absent, submits, locks, and applies audited correction", async () => {
    let sessionOpened = false;
    let sessStatus: "open" | "submitted" | "locked" = "open";
    let stu1Status: "present" | "absent" | "late" | "excused" | null = null;
    let stu2Status: "present" | "absent" | "late" | "excused" | null = null;
    let correctionReason: string | null = null;

    const currentDetail = () => {
      const counts = {
        eligible_count: 2,
        marked_count: (stu1Status ? 1 : 0) + (stu2Status ? 1 : 0),
        unmarked_count: (stu1Status ? 0 : 1) + (stu2Status ? 0 : 1),
        present_count: [stu1Status, stu2Status].filter((x) => x === "present").length,
        absent_count: [stu1Status, stu2Status].filter((x) => x === "absent").length,
        late_count: [stu1Status, stu2Status].filter((x) => x === "late").length,
        excused_count: [stu1Status, stu2Status].filter((x) => x === "excused").length,
      };
      return {
        id: ATT_SESS_ID,
        tenant_id: TENANT_ID,
        academic_year_id: YEAR_ID,
        academic_term_id: TERM_ID,
        academic_term_code: "MON2029",
        academic_term_name: "Monsoon 2029",
        department_id: DEPT_ID,
        department_code: "CS",
        department_name: "Computer Science",
        timetable_id: TT_ID,
        timetable_name: "CS Sem 1 v1",
        timetable_session_id: TT_SESS_ID,
        course_offering_id: OFFERING_ID,
        course_code: "CS301",
        course_title: "Algorithms",
        course_section_id: SECTION_ID,
        section_code: "SEC-A",
        section_name: "Section A",
        faculty_user_id: FAC_ID,
        faculty_name: "Dr. Priya CS Faculty",
        occurrence_date: "2026-12-28",
        scheduled_start_time: "09:00:00",
        scheduled_end_time: "10:00:00",
        timezone: "Asia/Kolkata",
        status: sessStatus,
        notes: null,
        opened_at: "2026-12-26T09:00:00Z",
        opened_by_user_id: FAC_ID,
        submitted_at: sessStatus !== "open" ? "2026-12-26T09:10:00Z" : null,
        submitted_by_user_id: sessStatus !== "open" ? FAC_ID : null,
        locked_at: sessStatus === "locked" ? "2026-12-26T09:15:00Z" : null,
        locked_by_user_id: sessStatus === "locked" ? FAC_ID : null,
        last_reopened_at: null,
        last_reopened_by_user_id: null,
        last_reopen_reason: null,
        created_at: "2026-12-26T09:00:00Z",
        updated_at: "2026-12-26T09:10:00Z",
        summary: counts,
        roster: [
          {
            student_id: STU_1_ID,
            student_number: "STU-2026-000001",
            student_name: "Aarav Sharma",
            institutional_email: "aarav@alpha.edu",
            student_status: "enrolled",
            course_registration_id: "33333333-1111-1111-1111-111111111111",
            registration_status: "registered",
            registration_active: true,
            attendance_record_id: stu1Status ? "44444444-1111-1111-1111-111111111111" : null,
            attendance_status: stu1Status,
            remark: null,
            marked_at: stu1Status ? "2026-12-26T09:05:00Z" : null,
            marked_by_user_id: FAC_ID,
            marked_by_name: "Dr. Priya CS Faculty",
            last_corrected_at: null,
            last_corrected_by_user_id: null,
            last_corrected_by_name: null,
            last_correction_reason: null,
          },
          {
            student_id: STU_2_ID,
            student_number: "STU-2026-000002",
            student_name: "Diya Patel",
            institutional_email: "diya@alpha.edu",
            student_status: "enrolled",
            course_registration_id: "33333333-2222-2222-2222-222222222222",
            registration_status: "registered",
            registration_active: true,
            attendance_record_id: stu2Status ? "44444444-2222-2222-2222-222222222222" : null,
            attendance_status: stu2Status,
            remark: null,
            marked_at: stu2Status ? "2026-12-26T09:05:00Z" : null,
            marked_by_user_id: FAC_ID,
            marked_by_name: "Dr. Priya CS Faculty",
            last_corrected_at: correctionReason ? "2026-12-26T09:20:00Z" : null,
            last_corrected_by_user_id: correctionReason ? FAC_ID : null,
            last_corrected_by_name: correctionReason ? "HOD CS" : null,
            last_correction_reason: correctionReason,
          },
        ],
        audit_events: [
          {
            id: "55555555-1111-1111-1111-111111111111",
            tenant_id: TENANT_ID,
            attendance_session_id: ATT_SESS_ID,
            attendance_record_id: null,
            student_id: null,
            student_number: null,
            student_name: null,
            actor_user_id: FAC_ID,
            actor_name: "Dr. Priya CS Faculty",
            action: correctionReason ? "record_corrected" : "session_opened",
            previous_status: null,
            new_status: sessStatus,
            reason: correctionReason,
            metadata_json: null,
            correlation_id: "corr-1",
            created_at: "2026-12-26T09:00:00Z",
          },
        ],
        can_mark: sessStatus === "open",
        can_submit: sessStatus === "open",
        can_lock: sessStatus === "submitted",
        can_correct: sessStatus !== "open",
      };
    };

    const user = buildUser("department_head", [
      "department.view",
      "attendance.session.view",
      "attendance.session.create",
      "attendance.record.mark",
      "attendance.session.submit",
      "attendance.session.lock",
      "attendance.record.correct",
      "attendance.report.view",
    ]);

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/auth/me")) return jsonResponse(user);
      if (url.endsWith("/departments")) {
        return jsonResponse({
          items: [{ id: DEPT_ID, tenant_id: TENANT_ID, code: "CS", name: "Computer Science", status: "active" }],
          total: 1,
        });
      }
      if (url.includes("/attendance/occurrences")) {
        return jsonResponse({
          items: [
            {
              timetable_id: TT_ID,
              timetable_name: "CS Sem 1 v1",
              timetable_timezone: "Asia/Kolkata",
              timetable_session_id: TT_SESS_ID,
              academic_year_id: YEAR_ID,
              academic_term_id: TERM_ID,
              academic_term_code: "MON2029",
              academic_term_name: "Monsoon 2029",
              department_id: DEPT_ID,
              department_code: "CS",
              department_name: "Computer Science",
              course_offering_id: OFFERING_ID,
              course_code: "CS301",
              course_title: "Algorithms",
              course_section_id: SECTION_ID,
              section_code: "SEC-A",
              section_name: "Section A",
              room_id: ROOM_ID,
              room_code: "AB-101",
              room_name: "Main Hall",
              faculty_user_id: FAC_ID,
              faculty_name: "Dr. Priya CS Faculty",
              session_type: "lecture",
              day_of_week: "monday",
              occurrence_date: "2026-12-28",
              scheduled_start_time: "09:00:00",
              scheduled_end_time: "10:00:00",
              eligible_student_count: 2,
              attendance_session_id: sessionOpened ? ATT_SESS_ID : null,
              attendance_status: sessionOpened ? sessStatus : null,
              summary: sessionOpened ? currentDetail().summary : null,
              can_open: !sessionOpened,
              can_mark: sessionOpened && sessStatus === "open",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if ((url.endsWith("/attendance/sessions") || url.includes("/attendance/sessions?")) && method === "GET") {
        const d = currentDetail();
        return jsonResponse({
          items: sessionOpened ? [d] : [],
          total: sessionOpened ? 1 : 0,
          limit: 100,
          offset: 0,
        });
      }
      if (url.endsWith("/attendance/sessions") && method === "POST") {
        sessionOpened = true;
        return jsonResponse(currentDetail(), 201);
      }
      if (url.endsWith(`/attendance/sessions/${ATT_SESS_ID}/records`) && method === "PUT") {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          records: Array<{ student_id: string; status: "present" | "absent" | "late" | "excused" }>;
        };
        for (const r of body.records) {
          if (r.student_id === STU_1_ID) stu1Status = r.status;
          if (r.student_id === STU_2_ID) stu2Status = r.status;
        }
        return jsonResponse(currentDetail());
      }
      if (url.endsWith(`/attendance/sessions/${ATT_SESS_ID}/submit`) && method === "POST") {
        sessStatus = "submitted";
        return jsonResponse(currentDetail());
      }
      if (url.endsWith(`/attendance/sessions/${ATT_SESS_ID}/lock`) && method === "POST") {
        sessStatus = "locked";
        return jsonResponse(currentDetail());
      }
      if (url.endsWith(`/attendance/sessions/${ATT_SESS_ID}/correct`) && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          reason: string;
          corrections: Array<{ student_id: string; status: "present" | "absent" | "late" | "excused" }>;
        };
        correctionReason = body.reason;
        for (const c of body.corrections) {
          if (c.student_id === STU_1_ID) stu1Status = c.status;
          if (c.student_id === STU_2_ID) stu2Status = c.status;
        }
        return jsonResponse(currentDetail());
      }
      if (url.includes("/attendance/summaries/courses")) {
        return jsonResponse({ sections: [], students: [] });
      }
      return jsonResponse({ detail: `Unmocked ${method} ${url}` }, 404);
    });

    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <AttendanceApp />
      </AuthProvider>
    );

    expect(await screen.findByText(/CS301 · SEC-A/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Open Attendance/i }));

    // Summary tile label + 2 unmarked student badges (never auto-marked absent)
    expect(await screen.findByText("Aarav Sharma")).toBeInTheDocument();
    expect(screen.getAllByText("Unmarked").length).toBe(3);

    fireEvent.click(screen.getByRole("button", { name: /Mark All Present/i }));
    fireEvent.click(screen.getByRole("button", { name: /Save Attendance Marks/i }));
    expect(await screen.findByText(/Saved attendance marks for 2 student/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Submit Attendance Session/i }));
    expect(await screen.findByText(/Submitted attendance session/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Lock Session$/i }));
    fireEvent.click(screen.getByRole("button", { name: /Confirm Lock/i }));
    expect(await screen.findByText(/Locked attendance session/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Mandatory Correction Reason/i), {
      target: { value: "Approved medical leave note verified" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Apply Audited Correction/i }));

    await waitFor(() => {
      expect(screen.getByText(/Audited attendance correction saved/i)).toBeInTheDocument();
      expect(screen.getByText(/record_corrected/i)).toBeInTheDocument();
    });

    vi.unstubAllGlobals();
  });
});
