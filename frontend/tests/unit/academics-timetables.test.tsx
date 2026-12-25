import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { AcademicsApp } from "@/apps/AcademicsApp";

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
const PROG_ID = "22222222-bbbb-2222-2222-222222222222";
const COURSE_ID = "33333333-cccc-3333-3333-333333333333";
const OFFERING_ID = "44444444-dddd-4444-4444-444444444444";
const SECTION_ID = "55555555-eeee-5555-5555-555555555555";
const ROOM_ID = "66666666-aaaa-6666-6666-666666666666";
const FAC_ID = "77777777-bbbb-7777-7777-777777777777";
const TT_V1_ID = "88888888-cccc-8888-8888-888888888888";
const TT_V2_ID = "88888888-dddd-8888-8888-888888888888";
const SESS_ID = "99999999-eeee-9999-9999-999999999999";

function buildUser(roleKey: string, permissions: string[], scopeType = "INSTITUTION", scopeId: string | null = null) {
  return {
    id: "99999999-1111-1111-1111-111111111111",
    email: "staff@alpha.edu",
    full_name: "Staff User",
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

describe("AcademicsApp Timetables & Rooms UI tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("manages rooms, draft timetables, conflict review, lifecycle publication, and version fork", async () => {
    let roomCreated = false;
    let ttStatus: "draft" | "review" | "approved" | "published" = "draft";
    let ttCreated = false;
    let v2Created = false;
    let sessionCreated = false;
    let hasConflict = true;

    const makeTt = (id: string, ver: number, status: string) => ({
      id,
      tenant_id: TENANT_ID,
      academic_year_id: YEAR_ID,
      academic_year_code: "AY29",
      academic_year_name: "2029-2030",
      academic_term_id: TERM_ID,
      academic_term_code: "FALL29",
      academic_term_name: "Fall 2029",
      academic_term_status: "active",
      department_id: DEPT_ID,
      department_code: "CS",
      department_name: "Computer Science",
      program_id: PROG_ID,
      program_code: "BTCSE",
      program_name: "B.Tech CSE",
      version_number: ver,
      source_timetable_id: ver === 2 ? TT_V1_ID : null,
      name: "BTCSE Fall 2029",
      status,
      timezone: "Asia/Kolkata",
      effective_start_date: "2029-08-01",
      effective_end_date: "2029-12-15",
      notes: null,
      session_count: sessionCreated ? 1 : 0,
      blocking_conflict_count: sessionCreated && hasConflict && ver === 1 ? 1 : 0,
      submitted_for_review_at: null,
      approved_at: null,
      published_at: status === "published" ? "2029-07-15T10:00:00Z" : null,
      created_at: "2029-07-01T00:00:00Z",
      updated_at: "2029-07-01T00:00:00Z",
    });

    const makeSess = () => ({
      id: SESS_ID,
      tenant_id: TENANT_ID,
      timetable_id: v2Created ? TT_V2_ID : TT_V1_ID,
      course_offering_id: OFFERING_ID,
      course_id: COURSE_ID,
      course_code: "CS301",
      course_title: "Operating Systems",
      course_credits: 4,
      course_section_id: SECTION_ID,
      section_code: "SEC-A",
      section_name: "Lecture A",
      section_enrollment: 20,
      section_max_capacity: 60,
      faculty_user_id: FAC_ID,
      faculty_name: "Dr. Ada CS",
      room_id: ROOM_ID,
      room_code: "CS-101",
      room_name: "Smart Room 101",
      room_capacity: 60,
      day_of_week: "monday",
      start_time: hasConflict ? "09:00:00" : "10:00:00",
      end_time: hasConflict ? "10:00:00" : "11:00:00",
      effective_start_date: "2029-08-01",
      effective_end_date: "2029-12-15",
      session_type: "lecture",
      notes: null,
      created_at: "2029-07-01T00:00:00Z",
      updated_at: "2029-07-01T00:00:00Z",
    });

    const makeVal = (ttId: string, status: string) => ({
      timetable_id: ttId,
      tenant_id: TENANT_ID,
      status,
      checked_at: "2029-07-01T00:00:00Z",
      session_count: sessionCreated ? 1 : 0,
      has_blocking_conflicts: sessionCreated && hasConflict && ttId === TT_V1_ID,
      blocking_count: sessionCreated && hasConflict && ttId === TT_V1_ID ? 1 : 0,
      warning_count: 0,
      conflicts:
        sessionCreated && hasConflict && ttId === TT_V1_ID
          ? [
              {
                conflict_type: "ROOM_CONFLICT",
                severity: "blocking",
                day_of_week: "monday",
                start_time: "09:00:00",
                end_time: "10:00:00",
                affected_session_ids: [SESS_ID],
                room_id: ROOM_ID,
                room_code: "CS-101",
                faculty_user_id: null,
                faculty_name: null,
                course_section_id: SECTION_ID,
                section_codes: ["SEC-A"],
                course_codes: ["CS301"],
                affected_student_count: null,
                explanation: "Room CS-101 is double-booked on Monday 09:00-10:00.",
                suggested_resolution: "Move session to 10:00-11:00.",
              },
            ]
          : [],
    });

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? "GET").toUpperCase();

        if (url.endsWith("/auth/policy")) {
          return jsonResponse({
            allow_self_registration: false,
            require_email_verification: false,
            oidc_configured: false,
            oidc_providers: [],
          });
        }
        if (url.endsWith("/auth/me")) {
          return jsonResponse(
            buildUser("registrar", [
              "academic.structure.view",
              "academic.program.view",
              "academic.course.view",
              "academic.offering.view",
              "academic.section.view",
              "academic.room.view",
              "academic.room.manage",
              "academic.timetable.view",
              "academic.timetable.manage",
              "academic.timetable.review",
              "academic.timetable.approve",
              "academic.timetable.publish",
              "academic.timetable.conflict.view",
              "department.view",
            ])
          );
        }
        if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
        if (url.includes("/academics/years")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                id: YEAR_ID,
                tenant_id: TENANT_ID,
                name: "2029-2030",
                code: "AY29",
                start_date: "2029-07-01",
                end_date: "2030-06-30",
                status: "active",
                created_at: "2029-01-01T00:00:00Z",
                updated_at: "2029-01-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          });
        }
        if (url.includes("/academics/terms")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                id: TERM_ID,
                tenant_id: TENANT_ID,
                academic_year_id: YEAR_ID,
                academic_year_code: "AY29",
                academic_year_name: "2029-2030",
                name: "Fall 2029",
                code: "FALL29",
                start_date: "2029-08-01",
                end_date: "2029-12-15",
                status: "active",
                created_at: "2029-01-01T00:00:00Z",
                updated_at: "2029-01-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          });
        }
        if (url.includes("/academics/programs")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                id: PROG_ID,
                tenant_id: TENANT_ID,
                department_id: DEPT_ID,
                department_code: "CS",
                department_name: "Computer Science",
                code: "BTCSE",
                name: "B.Tech CSE",
                description: null,
                degree_type: "undergraduate",
                duration_semesters: 8,
                status: "active",
                created_at: "2029-01-01T00:00:00Z",
                updated_at: "2029-01-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          });
        }
        if (url.includes("/academics/courses")) {
          return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0, limit: 100, offset: 0 });
        }
        if (url.endsWith("/departments")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [{ id: DEPT_ID, code: "CS", name: "Computer Science", status: "active" }],
          });
        }
        if (url.includes("/academics/offerings/") && url.endsWith("/sections")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            offering_id: OFFERING_ID,
            items: [
              {
                id: SECTION_ID,
                tenant_id: TENANT_ID,
                offering_id: OFFERING_ID,
                section_code: "SEC-A",
                section_name: "Lecture A",
                max_capacity: 60,
                current_enrollment: 20,
                remaining_seats: 40,
                status: "open",
                faculty_user_id: null,
                room_reference: null,
                created_at: "2029-01-01T00:00:00Z",
                updated_at: "2029-01-01T00:00:00Z",
              },
            ],
            total: 1,
          });
        }
        if (url.includes("/academics/offerings")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                id: OFFERING_ID,
                tenant_id: TENANT_ID,
                department_id: DEPT_ID,
                department_code: "CS",
                department_name: "Computer Science",
                course_id: COURSE_ID,
                course_code: "CS301",
                course_title: "Operating Systems",
                course_credits: 4,
                course_type: "core",
                academic_year_id: YEAR_ID,
                academic_year_code: "AY29",
                academic_year_name: "2029-2030",
                academic_term_id: TERM_ID,
                academic_term_code: "FALL29",
                academic_term_name: "Fall 2029",
                academic_term_status: "active",
                program_id: PROG_ID,
                program_code: "BTCSE",
                program_name: "B.Tech CSE",
                status: "open",
                notes: null,
                section_count: 1,
                total_capacity: 60,
                total_enrolled: 20,
                created_at: "2029-01-01T00:00:00Z",
                updated_at: "2029-01-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          });
        }
        if (url.includes("/academics/rooms") && method === "GET") {
          const items = roomCreated
            ? [
                {
                  id: ROOM_ID,
                  tenant_id: TENANT_ID,
                  department_id: DEPT_ID,
                  department_code: "CS",
                  department_name: "Computer Science",
                  room_code: "CS-101",
                  room_name: "Smart Room 101",
                  building: "CS Block",
                  capacity: 60,
                  room_type: "classroom",
                  status: "active",
                  created_at: "2029-01-01T00:00:00Z",
                  updated_at: "2029-01-01T00:00:00Z",
                },
              ]
            : [];
          return jsonResponse({ tenant_id: TENANT_ID, items, total: items.length, limit: 100, offset: 0 });
        }
        if (url.endsWith("/academics/rooms") && method === "POST") {
          roomCreated = true;
          return jsonResponse(
            {
              id: ROOM_ID,
              tenant_id: TENANT_ID,
              department_id: DEPT_ID,
              department_code: "CS",
              department_name: "Computer Science",
              room_code: "CS-101",
              room_name: "Smart Room 101",
              building: "CS Block",
              capacity: 60,
              room_type: "classroom",
              status: "active",
              created_at: "2029-01-01T00:00:00Z",
              updated_at: "2029-01-01T00:00:00Z",
            },
            201
          );
        }
        if (url.includes("/academics/timetables/eligible-faculty")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                user_id: FAC_ID,
                full_name: "Dr. Ada CS",
                email: "ada@alpha.edu",
                scope_type: "DEPARTMENT",
                scope_id: DEPT_ID,
              },
            ],
            total: 1,
          });
        }
        if (url.includes("/academics/timetables") && url.endsWith("/versions")) {
          const items = [];
          if (v2Created) items.push(makeTt(TT_V2_ID, 2, "draft"));
          if (ttCreated) items.push(makeTt(TT_V1_ID, 1, ttStatus));
          return jsonResponse({ tenant_id: TENANT_ID, items, total: items.length });
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}`) && method === "GET") {
          return jsonResponse({
            ...makeTt(TT_V1_ID, 1, ttStatus),
            sessions: sessionCreated ? [makeSess()] : [],
            validation: makeVal(TT_V1_ID, ttStatus),
          });
        }
        if (url.endsWith(`/academics/timetables/${TT_V2_ID}`) && method === "GET") {
          return jsonResponse({
            ...makeTt(TT_V2_ID, 2, "draft"),
            sessions: [makeSess()],
            validation: makeVal(TT_V2_ID, "draft"),
          });
        }
        if (url.includes("/academics/timetables") && method === "GET") {
          const items = [];
          if (v2Created) items.push(makeTt(TT_V2_ID, 2, "draft"));
          if (ttCreated) items.push(makeTt(TT_V1_ID, 1, ttStatus));
          return jsonResponse({
            tenant_id: TENANT_ID,
            items,
            total: items.length,
            limit: 100,
            offset: 0,
          });
        }
        if (url.endsWith("/academics/timetables") && method === "POST") {
          ttCreated = true;
          return jsonResponse(makeTt(TT_V1_ID, 1, "draft"), 201);
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}/sessions`) && method === "POST") {
          sessionCreated = true;
          return jsonResponse({ session: makeSess(), validation: makeVal(TT_V1_ID, "draft") }, 201);
        }
        if (url.endsWith(`/academics/timetable-sessions/${SESS_ID}`) && method === "PATCH") {
          hasConflict = false;
          return jsonResponse({ session: makeSess(), validation: makeVal(TT_V1_ID, "draft") });
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}/submit-review`) && method === "POST") {
          ttStatus = "review";
          return jsonResponse(makeTt(TT_V1_ID, 1, "review"));
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}/approve`) && method === "POST") {
          ttStatus = "approved";
          return jsonResponse(makeTt(TT_V1_ID, 1, "approved"));
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}/publish`) && method === "POST") {
          ttStatus = "published";
          return jsonResponse(makeTt(TT_V1_ID, 1, "published"));
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}/new-version`) && method === "POST") {
          v2Created = true;
          return jsonResponse(
            {
              ...makeTt(TT_V2_ID, 2, "draft"),
              sessions: [makeSess()],
              validation: makeVal(TT_V2_ID, "draft"),
            },
            201
          );
        }
        return jsonResponse({ detail: `Unhandled ${method} ${url}` }, 404);
      })
    );

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    fireEvent.click(await screen.findByRole("tab", { name: /^Timetables & Rooms$/i }));

    // 1. Add room CS-101
    fireEvent.click(await screen.findByRole("tab", { name: /^Rooms \(/i }));
    fireEvent.change(await screen.findByPlaceholderText("AB-101"), {
      target: { value: "CS-101" },
    });
    fireEvent.change(screen.getByPlaceholderText("Smart Lecture Hall 101"), {
      target: { value: "Smart Room 101" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Room/i }));
    expect(await screen.findByText(/Academic room created/i)).toBeInTheDocument();

    // 2. Create draft timetable -> Schedule Builder -> save conflicting session -> inspect Conflict Review -> fix
    fireEvent.click(screen.getByRole("tab", { name: /Timetables & Versions/i }));
    await waitFor(() => {
      expect((screen.getByLabelText("Timetable Academic Term") as HTMLSelectElement).value).toBe(
        TERM_ID
      );
      expect((screen.getByLabelText("Timetable Department") as HTMLSelectElement).value).toBe(
        DEPT_ID
      );
    });
    fireEvent.change(screen.getByPlaceholderText("CS Fall 2029 Schedule"), {
      target: { value: "BTCSE Fall 2029" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Timetable/i }));

    expect(await screen.findByText(/Add Session to Draft/i)).toBeInTheDocument();
    await waitFor(() => {
      expect((screen.getByLabelText("Session Course Section") as HTMLSelectElement).value).toBe(
        SECTION_ID
      );
      expect((screen.getByLabelText("Session Room") as HTMLSelectElement).value).toBe(ROOM_ID);
    });
    fireEvent.click(screen.getByRole("button", { name: /Add Session/i }));

    expect(
      await screen.findByText(/Session saved to draft with 1 blocking conflict/i)
    ).toBeInTheDocument();

    // Inspect Conflict Review & jump back to fix
    fireEvent.click(screen.getByRole("tab", { name: /Conflict Review/i }));
    expect(await screen.findByText("ROOM_CONFLICT")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Fix Draft Session/i }));

    expect(await screen.findByText(/Update Draft Session/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Save Session/i }));
    expect(
      await screen.findByText(/Draft session updated cleanly with zero conflicts/i)
    ).toBeInTheDocument();

    // 3. Submit -> Approve -> Publish -> New Draft Version
    fireEvent.click(screen.getByRole("tab", { name: /Timetables & Versions/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Submit for Review/i }));
    let dlg = await screen.findByRole("alertdialog", { name: /Confirm timetable action/i });
    fireEvent.click(dlg.querySelector("button")!);
    expect(await screen.findByText(/Submitted "BTCSE Fall 2029" v1 for review/i)).toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: /Approve Timetable/i }));
    dlg = await screen.findByRole("alertdialog", { name: /Confirm timetable action/i });
    fireEvent.click(dlg.querySelector("button")!);
    expect(await screen.findByText(/Approved "BTCSE Fall 2029" v1/i)).toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: /Publish Timetable/i }));
    dlg = await screen.findByRole("alertdialog", { name: /Confirm timetable action/i });
    fireEvent.click(dlg.querySelector("button")!);
    expect(await screen.findByText(/Published "BTCSE Fall 2029" v1/i)).toBeInTheDocument();

    // Create New Draft Version from immutable published v1
    fireEvent.click(await screen.findByRole("button", { name: /New Draft Version/i }));
    dlg = await screen.findByRole("alertdialog", { name: /Confirm timetable action/i });
    fireEvent.click(dlg.querySelector("button")!);
    expect(await screen.findByText(/Created new draft version from v1/i)).toBeInTheDocument();
  });

  it("hides Publish action from Department Head lacking academic.timetable.publish", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/auth/policy")) {
          return jsonResponse({
            allow_self_registration: false,
            require_email_verification: false,
            oidc_configured: false,
            oidc_providers: [],
          });
        }
        if (url.endsWith("/auth/me")) {
          return jsonResponse(
            buildUser(
              "department_head",
              ["academic.timetable.view", "academic.timetable.approve"],
              "DEPARTMENT",
              DEPT_ID
            )
          );
        }
        if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
        if (url.includes("/academics/timetables/eligible-faculty")) {
          return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0 });
        }
        if (url.includes("/academics/timetables/") && url.endsWith("/versions")) {
          return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0 });
        }
        if (url.endsWith(`/academics/timetables/${TT_V1_ID}`)) {
          return jsonResponse({
            id: TT_V1_ID,
            tenant_id: TENANT_ID,
            academic_year_id: YEAR_ID,
            academic_year_code: "AY29",
            academic_year_name: "2029-2030",
            academic_term_id: TERM_ID,
            academic_term_code: "FALL29",
            academic_term_name: "Fall 2029",
            academic_term_status: "active",
            department_id: DEPT_ID,
            department_code: "CS",
            department_name: "Computer Science",
            program_id: PROG_ID,
            program_code: "BTCSE",
            program_name: "B.Tech CSE",
            version_number: 1,
            source_timetable_id: null,
            name: "Approved Dept Timetable",
            status: "approved",
            timezone: "Asia/Kolkata",
            effective_start_date: "2029-08-01",
            effective_end_date: "2029-12-15",
            notes: null,
            session_count: 1,
            blocking_conflict_count: 0,
            submitted_for_review_at: null,
            approved_at: "2029-07-10T00:00:00Z",
            published_at: null,
            created_at: "2029-07-01T00:00:00Z",
            updated_at: "2029-07-01T00:00:00Z",
            sessions: [],
            validation: {
              timetable_id: TT_V1_ID,
              tenant_id: TENANT_ID,
              status: "approved",
              checked_at: "2029-07-10T00:00:00Z",
              session_count: 1,
              has_blocking_conflicts: false,
              blocking_count: 0,
              warning_count: 0,
              conflicts: [],
            },
          });
        }
        if (url.includes("/academics/timetables")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                id: TT_V1_ID,
                tenant_id: TENANT_ID,
                academic_year_id: YEAR_ID,
                academic_year_code: "AY29",
                academic_year_name: "2029-2030",
                academic_term_id: TERM_ID,
                academic_term_code: "FALL29",
                academic_term_name: "Fall 2029",
                academic_term_status: "active",
                department_id: DEPT_ID,
                department_code: "CS",
                department_name: "Computer Science",
                program_id: PROG_ID,
                program_code: "BTCSE",
                program_name: "B.Tech CSE",
                version_number: 1,
                source_timetable_id: null,
                name: "Approved Dept Timetable",
                status: "approved",
                timezone: "Asia/Kolkata",
                effective_start_date: "2029-08-01",
                effective_end_date: "2029-12-15",
                notes: null,
                session_count: 1,
                blocking_conflict_count: 0,
                submitted_for_review_at: null,
                approved_at: "2029-07-10T00:00:00Z",
                published_at: null,
                created_at: "2029-07-01T00:00:00Z",
                updated_at: "2029-07-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          });
        }
        return jsonResponse({ detail: "Unexpected" }, 404);
      })
    );

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    expect(await screen.findByText("Approved Dept Timetable")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Publish Timetable/i })).not.toBeInTheDocument();
  });
});
