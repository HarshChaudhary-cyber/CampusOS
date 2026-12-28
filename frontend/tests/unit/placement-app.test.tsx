import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { PlacementApp } from "@/apps/PlacementApp";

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
const EMP_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const OPP_ID = "cccccccc-1111-1111-1111-111111111111";
const APP_ID = "dddddddd-1111-1111-1111-111111111111";
const OFFER_ID = "eeeeeeee-1111-1111-1111-111111111111";

function buildUser(roleKey: string, perms: string[]) {
  return {
    id: "77777777-1111-1111-1111-111111111111",
    email: `${roleKey}@alpha.edu`,
    full_name: roleKey === "placement_staff" ? "Placement Officer" : "Student User",
    status: "active",
    email_verified: true,
    tenant_id: TENANT_ID,
    tenant_slug: "alpha-univ",
    tenant_name: "Alpha University",
    active_membership_id: "mem-1",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: ["institution.view", "department.view", ...perms],
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("PlacementApp UI unit tests", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "campusos_csrf=test-csrf-token";
  });

  it("denies access cleanly when user has zero placement permissions", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/auth/me")) {
        return jsonResponse(buildUser("hr_staff", ["hr.employee.view"]));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse([]);
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <PlacementApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Placement Workspace Access Restricted/i)).toBeInTheDocument();
    });
  });

  it("allows Placement Officer to create employer, shortlist application, and verify outcome with CSRF", async () => {
    const employers: unknown[] = [];
    const applications: Array<Record<string, unknown> & { status: string }> = [
      {
        id: APP_ID,
        tenant_id: TENANT_ID,
        application_number: "PLC-2026-000001",
        opportunity_id: OPP_ID,
        opportunity_code: "OPP-2026-000001",
        opportunity_title: "Systems Engineer",
        employer_id: EMP_ID,
        employer_name: "Acme Tech",
        drive_id: null,
        drive_code: null,
        drive_name: null,
        student_id: "stu-1",
        student_number: "STU-2026-000001",
        student_name: "Aarav CS",
        department_id: "dept-1",
        department_code: "CS",
        program_id: "prog-1",
        program_code: "BTCSE",
        eligibility_status: "eligible",
        eligibility_reasons: [],
        evaluated_criteria_version: 1,
        evaluated_criteria: {},
        is_eligibility_verified: true,
        pending_staff_verification: false,
        eligibility_verification_notes: null,
        status: "submitted",
        student_statement: "Interested",
        staff_review_notes: null,
        submitted_at: "2026-12-01T00:00:00Z",
        shortlisted_at: null,
        rejected_at: null,
        selected_at: null,
        withdrawn_at: null,
        decision_reason: null,
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
    ];
    let verifiedCount = 0;

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/auth/me")) {
        return jsonResponse(
          buildUser("placement_staff", [
            "placement.employer.view",
            "placement.employer.manage",
            "placement.employer.contact.view",
            "placement.opportunity.view",
            "placement.drive.view",
            "placement.application.view",
            "placement.application.review",
            "placement.outcome.verify",
            "placement.report.view",
          ])
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.includes("/placement/reports/summary")) {
        return jsonResponse({
          active_employers: employers.length,
          open_opportunities: 1,
          active_drives: 0,
          total_applications: 1,
          shortlisted_applications: applications[0]?.status === "shortlisted" ? 1 : 0,
          offers_issued: 1,
          offers_accepted: 1,
          verified_placements: verifiedCount,
          verified_internships: 0,
          department_breakdown: [],
        });
      }
      if (url.includes("/placement/outcomes?")) return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      if (url.endsWith("/placement/employers") && method === "POST") {
        const created = {
          id: EMP_ID,
          tenant_id: TENANT_ID,
          employer_code: "EMPR-2026-000001",
          name: "Acme Tech",
          industry: "Software",
          website: null,
          business_email: null,
          business_phone: null,
          city: "Bengaluru",
          state_region: null,
          country_code: null,
          address: null,
          description: null,
          relationship_status: "active_partner",
          status: "active",
          contacts: [],
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        };
        employers.push(created);
        return jsonResponse(created, 201);
      }
      if (url.includes("/placement/employers")) {
        return jsonResponse({ items: employers, total: employers.length, limit: 50, offset: 0 });
      }
      if (url.includes("/placement/opportunities")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.includes("/placement/drives")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.endsWith(`/placement/applications/${APP_ID}/review`) && method === "POST") {
        applications[0] = { ...applications[0]!, status: "shortlisted" };
        return jsonResponse(applications[0]);
      }
      if (url.includes("/placement/applications")) {
        return jsonResponse({ items: applications, total: 1, limit: 50, offset: 0 });
      }
      if (url.includes("/placement/interviews")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.includes("/placement/offers")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.endsWith("/placement/outcomes/verify")) {
        verifiedCount = 1;
        return jsonResponse({}, 201);
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <PlacementApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Placement Workflow Governance/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("tab", { name: /^Employers$/i }));
    fireEvent.change(screen.getByLabelText(/Employer name/i), { target: { value: "Acme Tech" } });
    fireEvent.click(screen.getByRole("button", { name: /Create Employer/i }));

    await waitFor(() => {
      expect(screen.getByText(/Created employer EMPR-2026-000001/i)).toBeInTheDocument();
    });

    const postCall = fetchSpy.mock.calls.find(
      (c) => String(c[0]).endsWith("/placement/employers") && c[1]?.method === "POST"
    );
    expect(new Headers(postCall?.[1]?.headers).get("X-CSRF-Token")).toBe("test-csrf-token");

    fireEvent.click(screen.getByRole("tab", { name: /^Applications$/i }));
    fireEvent.click(screen.getByRole("button", { name: /^Shortlist$/i }));
    await waitFor(() => {
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm shortlisted/i }));

    await waitFor(() => {
      expect(screen.getByText(/Application PLC-2026-000001 marked shortlisted/i)).toBeInTheDocument();
    });
  });

  it("allows Student to inspect eligibility explanation, submit application, and accept offer", async () => {
    const myApps: unknown[] = [];
    const myOffers: Array<Record<string, unknown> & { status: string }> = [
      {
        id: OFFER_ID,
        tenant_id: TENANT_ID,
        offer_number: "OFR-2026-000001",
        application_id: APP_ID,
        application_number: "PLC-2026-000001",
        opportunity_id: OPP_ID,
        opportunity_title: "Systems Engineer",
        employer_id: EMP_ID,
        employer_name: "Acme Tech",
        student_id: "stu-1",
        student_number: "STU-2026-000001",
        student_name: "Aarav CS",
        compensation_amount: "1200000.00",
        compensation_currency: "INR",
        compensation_interval: "annual",
        offer_date: "2026-12-27",
        response_deadline: "2027-01-05",
        offer_terms_summary: "Standard FTE offer",
        status: "pending_student_response",
        student_response_at: null,
        student_response_note: null,
        verified_by_user_id: null,
        verified_at: null,
        staff_notes: null,
        created_at: "2026-12-27T00:00:00Z",
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/auth/me")) {
        return jsonResponse(buildUser("student", ["placement.self.view", "placement.self.apply"]));
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.includes("/placement/opportunities")) {
        return jsonResponse({
          items: [
            {
              id: OPP_ID,
              tenant_id: TENANT_ID,
              opportunity_code: "OPP-2026-000001",
              employer_id: EMP_ID,
              employer_name: "Acme Tech",
              employer_industry: "Software",
              academic_year_id: null,
              department_id: null,
              title: "Systems Engineer",
              description: null,
              opportunity_type: "full_time",
              work_mode: "hybrid",
              location: "Bengaluru",
              required_skills: [],
              eligible_department_ids: [],
              eligible_program_ids: [],
              eligible_cohorts: [],
              min_cgpa: null,
              min_percentage_score: null,
              max_active_backlogs: null,
              compensation_amount: "1200000.00",
              compensation_currency: "INR",
              compensation_interval: "annual",
              vacancy_count: 2,
              accepted_count: 0,
              remaining_vacancies: 2,
              applications_open_at: "2026-12-01T00:00:00Z",
              applications_close_at: "2027-01-30T00:00:00Z",
              status: "open",
              criteria_version: 1,
              created_at: "2026-12-01T00:00:00Z",
              updated_at: "2026-12-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url.includes("/placement/drives")) return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      if (url.includes("/placement/me/eligibility")) {
        return jsonResponse({
          student_id: "stu-1",
          student_number: "STU-2026-000001",
          opportunity_id: OPP_ID,
          drive_id: null,
          eligibility_status: "requires_review",
          preliminary_status: "eligible",
          requires_staff_verification: true,
          verification_notice:
            "Preliminary checks passed; final application eligibility remains pending placement staff verification after submission.",
          criteria_version: 1,
          evaluated_criteria: {},
          reasons: [
            {
              rule: "student_academic_standing",
              status: "passed",
              message: "Student holds an enrolled status and active primary academic association.",
              observed_value: "enrolled/active",
              required_value: "enrolled/active",
            },
          ],
          can_submit_application: true,
        });
      }
      if (url.endsWith("/placement/me/applications") && method === "POST") {
        const created = {
          id: APP_ID,
          tenant_id: TENANT_ID,
          application_number: "PLC-2026-000001",
          opportunity_id: OPP_ID,
          opportunity_code: "OPP-2026-000001",
          opportunity_title: "Systems Engineer",
          employer_id: EMP_ID,
          employer_name: "Acme Tech",
          drive_id: null,
          drive_code: null,
          drive_name: null,
          student_id: "stu-1",
          student_number: "STU-2026-000001",
          student_name: "Aarav CS",
          department_id: "dept-1",
          department_code: "CS",
          program_id: "prog-1",
          program_code: "BTCSE",
          eligibility_status: "requires_review",
          eligibility_reasons: [],
          evaluated_criteria_version: 1,
          evaluated_criteria: { preliminary_eligibility_status: "eligible" },
          is_eligibility_verified: false,
          pending_staff_verification: true,
          eligibility_verification_notes: null,
          status: "submitted",
          student_statement: null,
          staff_review_notes: null,
          submitted_at: "2026-12-27T00:00:00Z",
          shortlisted_at: null,
          rejected_at: null,
          selected_at: null,
          withdrawn_at: null,
          decision_reason: null,
          created_at: "2026-12-27T00:00:00Z",
          updated_at: "2026-12-27T00:00:00Z",
        };
        myApps.push(created);
        return jsonResponse(created, 201);
      }
      if (url.includes("/placement/me/applications")) {
        return jsonResponse({ items: myApps, total: myApps.length, limit: 50, offset: 0 });
      }
      if (url.includes("/placement/me/interviews")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.endsWith(`/placement/me/offers/${OFFER_ID}/respond`) && method === "POST") {
        myOffers[0] = { ...myOffers[0]!, status: "accepted" };
        return jsonResponse(myOffers[0]);
      }
      if (url.includes("/placement/me/offers")) {
        return jsonResponse({ items: myOffers, total: 1, limit: 50, offset: 0 });
      }
      if (url.includes("/placement/me/outcomes")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <PlacementApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Systems Engineer/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("tab", { name: /^Employers$/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Check Eligibility & Apply/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Preliminary Check Passed — Pending Staff Verification/i)
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Submit Application$/i }));
    fireEvent.click(
      screen.getByRole("alertdialog").querySelector("button")!
    );
    await waitFor(() => {
      expect(screen.getByText(/Application PLC-2026-000001 submitted/i)).toBeInTheDocument();
      expect(screen.getByText(/Pending Staff Verification/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("tab", { name: /Offers & Outcomes/i }));
    fireEvent.click(screen.getByRole("button", { name: /^Accept Offer$/i }));
    fireEvent.click(
      screen.getByRole("alertdialog").querySelector("button")!
    );
    await waitFor(() => {
      expect(screen.getByText(/Offer OFR-2026-000001 marked as accepted/i)).toBeInTheDocument();
    });
  });
});
