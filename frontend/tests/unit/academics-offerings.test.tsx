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
const STUDENT_ID = "66666666-ffff-6666-6666-666666666666";
const REG_ID = "77777777-aaaa-7777-7777-777777777777";

function buildUser(roleKey: string, permissions: string[]) {
  return {
    id: "99999999-1111-1111-1111-111111111111",
    email: "reg@alpha.edu",
    full_name: "Registrar User",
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

describe("AcademicsApp Offerings, Sections & Registration UI tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("manages offerings, sections, student registration, and registration drop", async () => {
    let offeringCreated = false;
    let sectionCreated = false;
    let registrationStatus: "none" | "registered" | "dropped" = "none";

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
            "academic.curriculum.view",
            "academic.offering.view",
            "academic.offering.manage",
            "academic.section.view",
            "academic.section.manage",
            "academic.registration.view",
            "academic.registration.manage",
            "academic.registration.drop",
            "sis.student.view",
            "department.view",
          ])
        );
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [
            {
              id: YEAR_ID,
              tenant_id: TENANT_ID,
              name: "2026-2027",
              code: "AY26",
              start_date: "2026-07-01",
              end_date: "2027-06-30",
              status: "active",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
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
              academic_year_code: "AY26",
              academic_year_name: "2026-2027",
              name: "Fall 2026",
              code: "FALL26",
              start_date: "2026-08-01",
              end_date: "2026-12-15",
              status: "active",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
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
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/academics/courses")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [
            {
              id: COURSE_ID,
              tenant_id: TENANT_ID,
              department_id: DEPT_ID,
              department_code: "CS",
              department_name: "Computer Science",
              code: "CS201",
              title: "Data Structures",
              description: null,
              credits: 4,
              course_type: "core",
              status: "active",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.endsWith("/access/departments")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [{ id: DEPT_ID, code: "CS", name: "Computer Science", status: "active" }],
        });
      }
      if (url.includes("/academics/offerings/") && url.endsWith("/sections") && method === "GET") {
        return jsonResponse({
          tenant_id: TENANT_ID,
          offering_id: OFFERING_ID,
          items: sectionCreated
            ? [
                {
                  id: SECTION_ID,
                  tenant_id: TENANT_ID,
                  offering_id: OFFERING_ID,
                  section_code: "SEC-A",
                  section_name: "Lecture A",
                  max_capacity: 2,
                  current_enrollment: registrationStatus === "registered" ? 1 : 0,
                  remaining_seats: registrationStatus === "registered" ? 1 : 2,
                  status: "open",
                  faculty_user_id: null,
                  room_reference: "AB-101",
                  created_at: "2026-01-01T00:00:00Z",
                  updated_at: "2026-01-01T00:00:00Z",
                },
              ]
            : [],
          total: sectionCreated ? 1 : 0,
        });
      }
      if (url.includes("/academics/offerings/") && url.endsWith("/sections") && method === "POST") {
        sectionCreated = true;
        return jsonResponse(
          {
            id: SECTION_ID,
            tenant_id: TENANT_ID,
            offering_id: OFFERING_ID,
            section_code: "SEC-A",
            section_name: "Lecture A",
            max_capacity: 2,
            current_enrollment: 0,
            remaining_seats: 2,
            status: "open",
            faculty_user_id: null,
            room_reference: "AB-101",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
          201
        );
      }
      if (url.includes("/academics/offerings") && method === "GET") {
        const items = offeringCreated
          ? [
              {
                id: OFFERING_ID,
                tenant_id: TENANT_ID,
                department_id: DEPT_ID,
                department_code: "CS",
                department_name: "Computer Science",
                course_id: COURSE_ID,
                course_code: "CS201",
                course_title: "Data Structures",
                course_credits: 4,
                course_type: "core",
                academic_year_id: YEAR_ID,
                academic_year_code: "AY26",
                academic_year_name: "2026-2027",
                academic_term_id: TERM_ID,
                academic_term_code: "FALL26",
                academic_term_name: "Fall 2026",
                academic_term_status: "active",
                program_id: PROG_ID,
                program_code: "BTCSE",
                program_name: "B.Tech CSE",
                status: "open",
                notes: null,
                section_count: sectionCreated ? 1 : 0,
                total_capacity: sectionCreated ? 2 : 0,
                total_enrolled: registrationStatus === "registered" ? 1 : 0,
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
            ]
          : [];
        return jsonResponse({ tenant_id: TENANT_ID, items, total: items.length, limit: 100, offset: 0 });
      }
      if (url.endsWith("/academics/offerings") && method === "POST") {
        offeringCreated = true;
        return jsonResponse(
          {
            id: OFFERING_ID,
            tenant_id: TENANT_ID,
            department_id: DEPT_ID,
            department_code: "CS",
            department_name: "Computer Science",
            course_id: COURSE_ID,
            course_code: "CS201",
            course_title: "Data Structures",
            course_credits: 4,
            course_type: "core",
            academic_year_id: YEAR_ID,
            academic_year_code: "AY26",
            academic_year_name: "2026-2027",
            academic_term_id: TERM_ID,
            academic_term_code: "FALL26",
            academic_term_name: "Fall 2026",
            academic_term_status: "active",
            program_id: PROG_ID,
            program_code: "BTCSE",
            program_name: "B.Tech CSE",
            status: "draft",
            notes: null,
            section_count: 0,
            total_capacity: 0,
            total_enrolled: 0,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
          201
        );
      }
      if (url.includes("/sis/students")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [
            {
              id: STUDENT_ID,
              tenant_id: TENANT_ID,
              student_number: "STU-2026-000001",
              admission_application_id: "11111111-1111-1111-1111-111111111111",
              application_number: "ADM-001",
              applicant_id: "22222222-2222-2222-2222-222222222222",
              user_id: null,
              full_name: "Ananya Sharma",
              preferred_name: null,
              status: "enrolled",
              program_id: PROG_ID,
              program_code: "BTCSE",
              program_name: "B.Tech CSE",
              department_id: DEPT_ID,
              department_code: "CS",
              academic_year_code: "AY26",
              cohort_label: "2026",
              academic_status: "active",
              enrolled_at: "2026-01-01T00:00:00Z",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/academics/registrations") && method === "GET") {
        const items =
          registrationStatus === "none"
            ? []
            : [
                {
                  id: REG_ID,
                  tenant_id: TENANT_ID,
                  student_id: STUDENT_ID,
                  student_number: "STU-2026-000001",
                  student_name: "Ananya Sharma",
                  student_status: "enrolled",
                  program_id: PROG_ID,
                  program_code: "BTCSE",
                  cohort_label: "2026",
                  offering_id: OFFERING_ID,
                  course_id: COURSE_ID,
                  course_code: "CS201",
                  course_title: "Data Structures",
                  course_credits: 4,
                  academic_term_id: TERM_ID,
                  academic_term_code: "FALL26",
                  academic_term_name: "Fall 2026",
                  section_id: SECTION_ID,
                  section_code: "SEC-A",
                  section_name: "Lecture A",
                  status: registrationStatus,
                  registered_at: "2026-01-01T00:00:00Z",
                  dropped_at: registrationStatus === "dropped" ? "2026-01-02T00:00:00Z" : null,
                  drop_reason: registrationStatus === "dropped" ? "Lab clash" : null,
                  created_at: "2026-01-01T00:00:00Z",
                  updated_at: "2026-01-01T00:00:00Z",
                },
              ];
        return jsonResponse({ tenant_id: TENANT_ID, items, total: items.length, limit: 100, offset: 0 });
      }
      if (url.endsWith("/academics/registrations") && method === "POST") {
        registrationStatus = "registered";
        return jsonResponse(
          {
            id: REG_ID,
            tenant_id: TENANT_ID,
            student_id: STUDENT_ID,
            student_number: "STU-2026-000001",
            student_name: "Ananya Sharma",
            student_status: "enrolled",
            program_id: PROG_ID,
            program_code: "BTCSE",
            cohort_label: "2026",
            offering_id: OFFERING_ID,
            course_id: COURSE_ID,
            course_code: "CS201",
            course_title: "Data Structures",
            course_credits: 4,
            academic_term_id: TERM_ID,
            academic_term_code: "FALL26",
            academic_term_name: "Fall 2026",
            section_id: SECTION_ID,
            section_code: "SEC-A",
            section_name: "Lecture A",
            status: "registered",
            registered_at: "2026-01-01T00:00:00Z",
            dropped_at: null,
            drop_reason: null,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
          201
        );
      }
      if (url.endsWith(`/academics/registrations/${REG_ID}/drop`) && method === "POST") {
        registrationStatus = "dropped";
        return jsonResponse({
          id: REG_ID,
          tenant_id: TENANT_ID,
          student_id: STUDENT_ID,
          student_number: "STU-2026-000001",
          student_name: "Ananya Sharma",
          student_status: "enrolled",
          program_id: PROG_ID,
          program_code: "BTCSE",
          cohort_label: "2026",
          offering_id: OFFERING_ID,
          course_id: COURSE_ID,
          course_code: "CS201",
          course_title: "Data Structures",
          course_credits: 4,
          academic_term_id: TERM_ID,
          academic_term_code: "FALL26",
          academic_term_name: "Fall 2026",
          section_id: SECTION_ID,
          section_code: "SEC-A",
          section_name: "Lecture A",
          status: "dropped",
          registered_at: "2026-01-01T00:00:00Z",
          dropped_at: "2026-01-02T00:00:00Z",
          drop_reason: "Lab clash",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        });
      }
      return jsonResponse({ detail: "Unexpected route" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    const offeringsTab = await screen.findByRole("tab", { name: /Offerings & Sections/i });
    fireEvent.click(offeringsTab);

    expect(await screen.findByText(/Create Course Offering/i)).toBeInTheDocument();
    await waitFor(() => {
      expect((screen.getByLabelText("Offering Course") as HTMLSelectElement).value).toBe(COURSE_ID);
      expect((screen.getByLabelText("Offering Academic Term") as HTMLSelectElement).value).toBe(
        TERM_ID
      );
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Offering/i }));

    expect(await screen.findByText(/Course offering created/i)).toBeInTheDocument();
    expect(await screen.findByText("CS201")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("SEC-A"), { target: { value: "SEC-A" } });
    fireEvent.change(screen.getByPlaceholderText("Lecture Section A"), {
      target: { value: "Lecture A" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Section/i }));
    expect(await screen.findByText(/Course section created/i)).toBeInTheDocument();

    // Switch to Student Registration tab -> register student -> drop registration
    fireEvent.click(screen.getByRole("tab", { name: /Student Registration/i }));
    expect(
      await screen.findByText(/Register Eligible Student into Course Section/i)
    ).toBeInTheDocument();

    await waitFor(() => {
      const secSelect = screen.getByLabelText("Registration Section") as HTMLSelectElement;
      expect(secSelect.value).toBe(SECTION_ID);
    });
    fireEvent.click(screen.getByRole("button", { name: /Register Student/i }));
    expect(
      await screen.findByText(/Student successfully registered in course section/i)
    ).toBeInTheDocument();
    expect(await screen.findByText("STU-2026-000001")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Drop Registration/i }));
    const confirmDialog = await screen.findByRole("alertdialog", {
      name: /Confirm offering or registration action/i,
    });
    fireEvent.change(screen.getByLabelText(/Drop Reason/i), { target: { value: "Lab clash" } });
    fireEvent.click(confirmDialog.querySelector("button")!);

    expect(await screen.findByText(/Drop reason: Lab clash/i)).toBeInTheDocument();
  });
});
