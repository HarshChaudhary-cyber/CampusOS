import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ExaminationsApp } from "@/apps/ExaminationsApp";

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
const CYCLE_ID = "22222222-cccc-2222-2222-222222222222";
const EXAM_ID = "33333333-dddd-3333-3333-333333333333";
const COMP_ID = "44444444-eeee-4444-4444-444444444444";
const SESS_ID = "55555555-ffff-5555-5555-555555555555";
const CAND_ID = "66666666-1111-6666-6666-666666666666";
const ROOM_ID = "77777777-2222-7777-7777-777777777777";

function buildUser(roleKey: string, permissions: string[]) {
  return {
    id: "99999999-1111-1111-1111-111111111111",
    email: `${roleKey}@alpha.edu`,
    full_name: "Test User",
    status: "active",
    email_verified: true,
    active_session_id: "88888888-1111-1111-1111-111111111111",
    tenant_id: TENANT_ID,
    tenant_slug: "alpha-u",
    tenant_name: "Alpha University",
    active_membership_id: "77777777-1111-1111-1111-111111111111",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: permissions,
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("ExaminationsApp UI unit tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("supports Exam Controller workflow across cycles, candidates, seating, marks, and results", async () => {
    let published = false;

    const cycleItem = {
      id: CYCLE_ID,
      tenant_id: TENANT_ID,
      academic_year_id: YEAR_ID,
      academic_year_code: "AY26",
      academic_year_name: "AY 2026-27",
      academic_term_id: TERM_ID,
      academic_term_code: "F26",
      academic_term_name: "Fall 2026",
      name: "Fall 2026 End Term",
      code: "END-26",
      exam_type: "end_term",
      start_date: "2026-12-01",
      end_date: "2026-12-20",
      eligibility_open_date: null,
      eligibility_close_date: null,
      grading_scale: null,
      allow_self_approval: false,
      status: "open",
      notes: null,
      exam_count: 1,
      approved_at: null,
      approved_by_user_id: null,
      published_at: null,
      published_by_user_id: null,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };

    const examItem = () => ({
      id: EXAM_ID,
      tenant_id: TENANT_ID,
      cycle_id: CYCLE_ID,
      cycle_code: "END-26",
      cycle_name: "Fall 2026 End Term",
      cycle_status: "open",
      academic_term_id: TERM_ID,
      academic_term_code: "F26",
      academic_term_name: "Fall 2026",
      department_id: DEPT_ID,
      department_code: "CS",
      department_name: "Computer Science",
      course_id: "88888888-2222-8888-8888-888888888888",
      course_code: "CS101",
      course_title: "Algorithms",
      course_offering_id: "88888888-3333-8888-8888-888888888888",
      course_section_id: "88888888-4444-8888-8888-888888888888",
      section_code: "A",
      section_name: "Section A",
      section_faculty_user_id: null,
      code: "CS101-END",
      title: "Algorithms Final",
      category: "written",
      max_marks: "100.00",
      passing_marks: "40.00",
      duration_minutes: 180,
      primary_examiner_user_id: null,
      primary_examiner_name: null,
      instructions: null,
      status: published ? "published" : "approved",
      components: [
        {
          id: COMP_ID,
          examination_id: EXAM_ID,
          code: "MAIN",
          name: "Written Exam",
          component_type: "theory",
          max_marks: "100.00",
          passing_marks: "40.00",
          display_order: 1,
          is_required: true,
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        },
      ],
      candidate_count: 1,
      eligible_count: 1,
      published_result_count: published ? 1 : 0,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    });

    const resultItem = () => ({
      id: "99999999-aaaa-9999-9999-999999999999",
      examination_id: EXAM_ID,
      examination_code: "CS101-END",
      examination_title: "Algorithms Final",
      cycle_id: CYCLE_ID,
      cycle_code: "END-26",
      cycle_name: "Fall 2026 End Term",
      course_code: "CS101",
      course_title: "Algorithms",
      section_code: "A",
      candidate_id: CAND_ID,
      student_id: "11111111-2222-3333-4444-555555555555",
      student_number: "2026-CS-001",
      student_full_name: "Aarav Sharma",
      total_marks_obtained: "86.00",
      max_marks: "100.00",
      percentage: "86.00",
      grade: null,
      result_status: "pass",
      approval_status: "approved",
      calculated_at: "2026-12-10T10:00:00Z",
      approved_at: "2026-12-10T11:00:00Z",
      is_published: published,
      published_at: published ? "2026-12-10T12:00:00Z" : null,
      last_corrected_at: null,
      last_correction_reason: null,
    });

    const ctrlPerms = [
      "exams.cycle.view",
      "exams.cycle.manage",
      "exams.exam.view",
      "exams.exam.manage",
      "exams.schedule.manage",
      "exams.candidate.view",
      "exams.eligibility.evaluate",
      "exams.seating.manage",
      "exams.marks.enter",
      "exams.marks.verify",
      "exams.results.approve",
      "exams.results.publish",
      "exams.results.correct",
      "exams.reports.view",
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse(buildUser("exam_controller", ctrlPerms));
      }
      if (url.includes("/examinations/cycles")) {
        return jsonResponse({ items: [cycleItem], total: 1, limit: 100, offset: 0 });
      }
      if (url.includes("/examinations/sessions?") || url.endsWith("/examinations/sessions")) {
        return jsonResponse({
          items: [
            {
              id: SESS_ID,
              tenant_id: TENANT_ID,
              examination_id: EXAM_ID,
              examination_code: "CS101-END",
              examination_title: "Algorithms Final",
              room_id: ROOM_ID,
              room_code: "H-101",
              room_name: "Hall 101",
              room_capacity: 40,
              invigilator_user_id: null,
              invigilator_name: null,
              session_date: "2026-12-10",
              start_time: "09:30:00",
              end_time: "12:30:00",
              timezone: "Asia/Kolkata",
              allocated_capacity: 30,
              assigned_seats_count: 1,
              status: "scheduled",
              notes: null,
              created_at: "2026-12-01T00:00:00Z",
              updated_at: "2026-12-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes(`/sessions/${SESS_ID}/seating`)) {
        return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
      }
      if (url.includes(`/${EXAM_ID}/candidates`)) {
        return jsonResponse({
          items: [
            {
              id: CAND_ID,
              tenant_id: TENANT_ID,
              examination_id: EXAM_ID,
              course_section_id: "88888888-4444-8888-8888-888888888888",
              student_id: "11111111-2222-3333-4444-555555555555",
              student_number: "2026-CS-001",
              student_full_name: "Aarav Sharma",
              course_registration_id: "11111111-9999-3333-4444-555555555555",
              registration_status: "registered",
              examination_session_id: SESS_ID,
              seat_code: "S-001",
              room_code: "H-101",
              hall_ticket_number: "CS101-END-2026-CS-001",
              eligibility_status: "eligible",
              eligibility_reason: "Registered",
              eligibility_decided_at: "2026-12-05T00:00:00Z",
              eligibility_decided_by_user_id: null,
              enrollment_status: "enrolled",
              attendance_visible: false,
              attendance_info: null,
              created_at: "2026-12-05T00:00:00Z",
              updated_at: "2026-12-05T00:00:00Z",
            },
          ],
          total: 1,
          limit: 200,
          offset: 0,
        });
      }
      if (url.includes(`/${EXAM_ID}/marks`)) {
        return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
      }
      if (url.includes(`/${EXAM_ID}/results/publish`) && method === "POST") {
        published = true;
        return jsonResponse({ items: [resultItem()], total: 1, limit: 200, offset: 0 });
      }
      if (url.includes(`/${EXAM_ID}/results`)) {
        return jsonResponse({ items: [resultItem()], total: 1, limit: 200, offset: 0 });
      }
      if (url.includes("/examinations/reports/summary")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.includes("/examinations/audit-events")) {
        return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes("/examinations")) {
        return jsonResponse({ items: [examItem()], total: 1, limit: 100, offset: 0 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <ExaminationsApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Examinations, Eligibility, Seating & Results/i)).toBeInTheDocument();
    });

    // Switch to Candidates tab and confirm unauthorized attendance is redacted ("Not in scope")
    fireEvent.click(screen.getByRole("button", { name: /^Candidates$/i }));
    await waitFor(() => {
      expect(screen.getByText("CS101-END-2026-CS-001")).toBeInTheDocument();
      expect(screen.getByText("Not in scope")).toBeInTheDocument();
    });

    // Switch to Results tab and publish results
    fireEvent.click(screen.getByRole("button", { name: /^Results$/i }));
    await waitFor(() => {
      expect(screen.getByText("Aarav Sharma")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Publish Results/i }));
    await waitFor(() => {
      expect(screen.getByText(/Results published officially and visible to students/i)).toBeInTheDocument();
    });
  });

  it("shows only published self-results for student role and blocks unauthorized users", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse(buildUser("student", ["exams.self.view"]));
      }
      if (url.includes("/examinations/my/results")) {
        return jsonResponse({
          student_id: "11111111-2222-3333-4444-555555555555",
          student_number: "2026-CS-001",
          student_full_name: "Aarav Sharma",
          items: [
            {
              result_id: "99999999-aaaa-9999-9999-999999999999",
              examination_id: EXAM_ID,
              examination_code: "CS101-END",
              examination_title: "Algorithms Final",
              cycle_code: "END-26",
              cycle_name: "Fall 2026 End Term",
              exam_type: "end_term",
              academic_term_code: "F26",
              academic_term_name: "Fall 2026",
              course_code: "CS101",
              course_title: "Algorithms",
              section_code: "A",
              total_marks_obtained: "86.00",
              max_marks: "100.00",
              percentage: "86.00",
              grade: null,
              result_status: "pass",
              published_at: "2026-12-10T12:00:00Z",
              last_corrected_at: null,
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <ExaminationsApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("My Official Examination Results")).toBeInTheDocument();
      expect(screen.getByText(/86\.00 \/ 100\.00/)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /^Cycles$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Marks$/i })).not.toBeInTheDocument();
  });

  it("cancels an active seat assignment and allows reassigning the candidate to another session", async () => {
    const sessBId = "55555555-ffff-5555-5555-555555555566";
    const seatAId = "aaaa1111-1111-1111-1111-111111111111";
    const seatBId = "bbbb2222-2222-2222-2222-222222222222";
    let seatACancelled = false;
    let seatBAssigned = false;

    const seatingRowA = () => ({
      id: seatAId,
      examination_id: EXAM_ID,
      examination_session_id: SESS_ID,
      candidate_id: CAND_ID,
      student_id: "11111111-2222-3333-4444-555555555555",
      student_number: "2026-CS-001",
      student_full_name: "Aarav Sharma",
      hall_ticket_number: "CS101-END-2026-CS-001",
      room_id: ROOM_ID,
      room_code: "H-101",
      room_name: "Hall 101",
      seat_code: "S-001",
      status: seatACancelled ? "cancelled" : "assigned",
      notes: seatACancelled ? "Moved to Room H-102" : null,
      assigned_at: "2026-12-06T09:00:00Z",
      assigned_by_user_id: null,
    });

    const seatingRowB = () => ({
      id: seatBId,
      examination_id: EXAM_ID,
      examination_session_id: sessBId,
      candidate_id: CAND_ID,
      student_id: "11111111-2222-3333-4444-555555555555",
      student_number: "2026-CS-001",
      student_full_name: "Aarav Sharma",
      hall_ticket_number: "CS101-END-2026-CS-001",
      room_id: ROOM_ID,
      room_code: "H-102",
      room_name: "Hall 102",
      seat_code: "B-01",
      status: "assigned",
      notes: null,
      assigned_at: "2026-12-06T09:05:00Z",
      assigned_by_user_id: null,
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse(
          buildUser("exam_controller", [
            "exams.cycle.view",
            "exams.exam.view",
            "exams.candidate.view",
            "exams.seating.manage",
          ])
        );
      }
      if (url.endsWith("/api/v1/memberships")) return jsonResponse({ items: [] });
      if (url.includes("/examinations/cycles")) {
        return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes("/examinations/sessions?") || url.endsWith("/examinations/sessions")) {
        return jsonResponse({
          items: [
            {
              id: SESS_ID,
              tenant_id: TENANT_ID,
              examination_id: EXAM_ID,
              examination_code: "CS101-END",
              examination_title: "Algorithms Final",
              room_id: ROOM_ID,
              room_code: "H-101",
              room_name: "Hall 101",
              room_capacity: 40,
              invigilator_user_id: null,
              invigilator_name: null,
              session_date: "2026-12-10",
              start_time: "09:30:00",
              end_time: "12:30:00",
              timezone: "Asia/Kolkata",
              allocated_capacity: 30,
              assigned_seats_count: seatACancelled ? 0 : 1,
              status: "scheduled",
              notes: null,
              created_at: "2026-12-01T00:00:00Z",
              updated_at: "2026-12-01T00:00:00Z",
            },
            {
              id: sessBId,
              tenant_id: TENANT_ID,
              examination_id: EXAM_ID,
              examination_code: "CS101-END",
              examination_title: "Algorithms Final",
              room_id: ROOM_ID,
              room_code: "H-102",
              room_name: "Hall 102",
              room_capacity: 40,
              invigilator_user_id: null,
              invigilator_name: null,
              session_date: "2026-12-11",
              start_time: "09:30:00",
              end_time: "12:30:00",
              timezone: "Asia/Kolkata",
              allocated_capacity: 30,
              assigned_seats_count: seatBAssigned ? 1 : 0,
              status: "scheduled",
              notes: null,
              created_at: "2026-12-01T00:00:00Z",
              updated_at: "2026-12-01T00:00:00Z",
            },
          ],
          total: 2,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes(`/seating/${seatAId}/cancel`) && method === "POST") {
        seatACancelled = true;
        return jsonResponse(seatingRowA());
      }
      if (url.includes(`/sessions/${SESS_ID}/seating`)) {
        return jsonResponse({ items: [seatingRowA()], total: 1, limit: 200, offset: 0 });
      }
      if (url.includes(`/sessions/${sessBId}/seating`) && method === "POST") {
        seatBAssigned = true;
        return jsonResponse({ items: [seatingRowB()], total: 1, limit: 200, offset: 0 });
      }
      if (url.includes(`/sessions/${sessBId}/seating`)) {
        return jsonResponse({
          items: seatBAssigned ? [seatingRowB()] : [],
          total: seatBAssigned ? 1 : 0,
          limit: 200,
          offset: 0,
        });
      }
      if (url.includes(`/${EXAM_ID}/candidates`)) {
        return jsonResponse({
          items: [
            {
              id: CAND_ID,
              tenant_id: TENANT_ID,
              examination_id: EXAM_ID,
              course_section_id: "88888888-4444-8888-8888-888888888888",
              student_id: "11111111-2222-3333-4444-555555555555",
              student_number: "2026-CS-001",
              student_full_name: "Aarav Sharma",
              course_registration_id: "11111111-9999-3333-4444-555555555555",
              registration_status: "registered",
              examination_session_id: seatBAssigned
                ? sessBId
                : seatACancelled
                  ? null
                  : SESS_ID,
              seat_code: seatBAssigned ? "B-01" : seatACancelled ? null : "S-001",
              room_code: seatBAssigned ? "H-102" : seatACancelled ? null : "H-101",
              hall_ticket_number: "CS101-END-2026-CS-001",
              eligibility_status: "eligible",
              eligibility_reason: "Registered",
              eligibility_decided_at: "2026-12-05T00:00:00Z",
              eligibility_decided_by_user_id: null,
              enrollment_status: "enrolled",
              attendance_visible: false,
              attendance_info: null,
              created_at: "2026-12-05T00:00:00Z",
              updated_at: "2026-12-05T00:00:00Z",
            },
          ],
          total: 1,
          limit: 200,
          offset: 0,
        });
      }
      if (url.includes(`/${EXAM_ID}/marks`)) {
        return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
      }
      if (url.includes(`/${EXAM_ID}/results`)) {
        return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
      }
      if (url.includes("/examinations")) {
        return jsonResponse({
          items: [
            {
              id: EXAM_ID,
              tenant_id: TENANT_ID,
              cycle_id: CYCLE_ID,
              cycle_code: "END-26",
              cycle_name: "Fall 2026 End Term",
              cycle_status: "open",
              academic_term_id: TERM_ID,
              academic_term_code: "F26",
              academic_term_name: "Fall 2026",
              department_id: DEPT_ID,
              department_code: "CS",
              department_name: "Computer Science",
              course_id: "33333333-1111-3333-3333-333333333333",
              course_code: "CS101",
              course_title: "Algorithms",
              course_offering_id: "44444444-1111-4444-4444-444444444444",
              course_section_id: "88888888-4444-8888-8888-888888888888",
              section_code: "A",
              section_name: "Section A",
              code: "CS101-END",
              title: "Algorithms Final",
              category: "written",
              max_marks: "100.00",
              passing_marks: "40.00",
              duration_minutes: 180,
              primary_examiner_user_id: null,
              primary_examiner_name: null,
              instructions: null,
              status: "active",
              components: [],
              candidate_count: 1,
              eligible_candidate_count: 1,
              session_count: 2,
              created_at: "2026-12-01T00:00:00Z",
              updated_at: "2026-12-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <ExaminationsApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Examinations, Eligibility, Seating & Results/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Seating$/i }));
    await waitFor(() => {
      expect(screen.getByText("S-001")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Cancel Seat/i }));
    fireEvent.change(screen.getByLabelText("Cancellation reason"), {
      target: { value: "Moved to Room H-102" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Confirm$/i }));

    await waitFor(() => {
      expect(screen.getByText(/Cancelled seat S-001\./i)).toBeInTheDocument();
      expect(screen.getByText("Moved to Room H-102")).toBeInTheDocument();
    });

    // Switch to Session B and reassign candidate
    fireEvent.change(screen.getByLabelText("Session:"), { target: { value: sessBId } });
    fireEvent.change(screen.getByLabelText("Candidate"), { target: { value: CAND_ID } });
    fireEvent.change(screen.getByLabelText("Seat Code"), { target: { value: "B-01" } });
    fireEvent.click(screen.getByRole("button", { name: /^Assign Seat$/i }));

    await waitFor(() => {
      expect(screen.getByText(/Assigned seat B-01\./i)).toBeInTheDocument();
      expect(screen.getByText("B-01")).toBeInTheDocument();
    });
  });
});
