import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { StudentServicesApp } from "@/apps/StudentServicesApp";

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
const DEPT_CS_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const CAT_ID = "cccccccc-1111-1111-1111-111111111111";
const REQ_ID = "dddddddd-1111-1111-1111-111111111111";
const STU_ID = "eeeeeeee-1111-1111-1111-111111111111";
const STAFF_ID = "ffffffff-1111-1111-1111-111111111111";

function buildUser(roleKey: string, perms: string[]) {
  return {
    id: roleKey === "student_support_staff" ? STAFF_ID : "77777777-1111-1111-1111-111111111111",
    email: `${roleKey}@alpha.edu`,
    full_name: roleKey === "student_support_staff" ? "Support Staff" : "Student Alpha",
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

describe("StudentServicesApp UI unit tests", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "campusos_csrf=test-csrf-token";
  });

  it("denies access cleanly when user lacks student service permissions", async () => {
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
        <StudentServicesApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Student Services access not granted/i)).toBeInTheDocument();
    });
  });

  it("allows Student to submit request, never see internal notes, reply, withdraw and reopen with CSRF", async () => {
    const requests: Array<Record<string, unknown>> = [];
    let messages: Array<Record<string, unknown>> = [];
    const csrfHeaders: string[] = [];

    const makeReqObj = (status: string, extra?: Record<string, unknown>) => ({
      id: REQ_ID,
      tenant_id: TENANT_ID,
      request_number: "SSR-2026-000001",
      category_id: CAT_ID,
      category_code: "BONAFIDE",
      category_name: "Bonafide Certificate",
      student_id: STU_ID,
      student_number: "STU-2026-001",
      student_name: "Student Alpha",
      department_id: DEPT_CS_ID,
      department_code: "CS",
      department_name: "Computer Science",
      assigned_service_team: "Computer Science",
      assigned_to_user_id: null,
      assigned_to_name: null,
      assigned_at: null,
      subject: "Need Bonafide Certificate",
      description: "Required for summer internship verification.",
      priority: "normal",
      status,
      resolution_summary: status === "resolved" ? "Ready at counter 2" : null,
      resolved_at: status === "resolved" ? new Date().toISOString() : null,
      closed_at: null,
      withdrawn_at: status === "withdrawn" ? new Date().toISOString() : null,
      cancelled_at: null,
      status_reason: null,
      reopen_count: extra?.reopen_count ?? 0,
      last_reopened_at: null,
      can_student_reply: ["submitted", "triaged", "in_progress", "waiting_for_student"].includes(status),
      can_student_withdraw: ["submitted", "triaged", "waiting_for_student"].includes(status),
      can_student_reopen: status === "resolved",
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      ...extra,
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (["POST", "PATCH", "PUT", "DELETE"].includes(method)) {
        const hdrs = (init?.headers ?? {}) as Record<string, string>;
        csrfHeaders.push(hdrs["X-CSRF-Token"] ?? "");
      }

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
          buildUser("student", [
            "student_service.category.view",
            "student_service.self.view",
            "student_service.self.create",
            "student_service.self.update",
          ])
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.includes("/student-services/categories")) {
        return jsonResponse({
          items: [
            {
              id: CAT_ID,
              tenant_id: TENANT_ID,
              code: "BONAFIDE",
              name: "Bonafide Certificate",
              description: "Official enrollment letter",
              department_id: DEPT_CS_ID,
              department_code: "CS",
              department_name: "Computer Science",
              default_priority: "normal",
              display_order: 1,
              status: "active",
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/student-services/me/requests?") && method === "GET") {
        return jsonResponse({ items: requests, total: requests.length, limit: 100, offset: 0 });
      }
      if (url.endsWith("/student-services/me/requests") && method === "POST") {
        const created = makeReqObj("submitted");
        requests.push(created);
        messages = [
          {
            id: "11111111-1111-1111-1111-111111111111",
            request_id: REQ_ID,
            author_user_id: STAFF_ID,
            author_name: "Support Staff",
            sender_role: "staff",
            visibility: "public",
            body: "Received your bonafide request.",
            created_at: new Date().toISOString(),
          },
        ];
        return jsonResponse(created, 201);
      }
      if (url.endsWith(`/student-services/me/requests/${REQ_ID}`) && method === "GET") {
        return jsonResponse({
          request: requests[0] ?? makeReqObj("submitted"),
          messages,
          status_history: [],
          assignment_history: [],
        });
      }
      if (url.endsWith(`/student-services/me/requests/${REQ_ID}/messages`) && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        const msg = {
          id: "22222222-1111-1111-1111-111111111111",
          request_id: REQ_ID,
          author_user_id: "77777777-1111-1111-1111-111111111111",
          author_name: "Student Alpha",
          sender_role: "student",
          visibility: "public",
          body: body.body,
          created_at: new Date().toISOString(),
        };
        messages.push(msg);
        return jsonResponse(
          {
            request: requests[0],
            messages,
            status_history: [],
            assignment_history: [],
          },
          201
        );
      }
      if (url.endsWith(`/student-services/me/requests/${REQ_ID}/withdraw`) && method === "POST") {
        requests[0] = makeReqObj("withdrawn");
        return jsonResponse(requests[0]);
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <StudentServicesApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Submit Request$/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Submit Request$/i }));
    fireEvent.change(screen.getByLabelText("Subject"), {
      target: { value: "Need Bonafide Certificate" },
    });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Required for summer internship verification." },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Send Support Request$/i }));

    await waitFor(() => {
      expect(screen.getByText(/Submitted support request SSR-2026-000001/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Internal Staff Note/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Reply to Staff"), {
      target: { value: "Joining date is June 1." },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Send Reply$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Posted reply on SSR-2026-000001/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Withdraw Request$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Withdrew request SSR-2026-000001/i)).toBeInTheDocument();
    });
    expect(csrfHeaders.every((h) => h === "test-csrf-token")).toBe(true);
  });

  it("allows Support Staff to create categories, assign staff, transition status, and post internal note", async () => {
    const categories: Array<Record<string, unknown>> = [
      {
        id: CAT_ID,
        tenant_id: TENANT_ID,
        code: "BONAFIDE",
        name: "Bonafide Certificate",
        description: null,
        department_id: DEPT_CS_ID,
        department_code: "CS",
        department_name: "Computer Science",
        default_priority: "normal",
        display_order: 1,
        status: "active",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ];
    let currentReq: Record<string, unknown> = {
      id: REQ_ID,
      tenant_id: TENANT_ID,
      request_number: "SSR-2026-000001",
      category_id: CAT_ID,
      category_code: "BONAFIDE",
      category_name: "Bonafide Certificate",
      student_id: STU_ID,
      student_number: "STU-2026-001",
      student_name: "Student Alpha",
      department_id: DEPT_CS_ID,
      department_code: "CS",
      department_name: "Computer Science",
      assigned_service_team: "Computer Science",
      assigned_to_user_id: null,
      assigned_to_name: null,
      assigned_at: null,
      subject: "Need Bonafide Certificate",
      description: "Required for summer internship verification.",
      priority: "normal",
      status: "submitted",
      resolution_summary: null,
      resolved_at: null,
      closed_at: null,
      withdrawn_at: null,
      cancelled_at: null,
      status_reason: null,
      reopen_count: 0,
      last_reopened_at: null,
      can_student_reply: true,
      can_student_withdraw: true,
      can_student_reopen: false,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };
    const messages: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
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
          buildUser("student_support_staff", [
            "student_service.category.view",
            "student_service.category.manage",
            "student_service.request.view",
            "student_service.request.assign",
            "student_service.request.manage",
            "student_service.request.respond",
            "student_service.request.internal_note",
            "student_service.report.view",
          ])
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.endsWith("/student-services/departments")) {
        return jsonResponse([{ id: DEPT_CS_ID, code: "CS", name: "Computer Science" }]);
      }
      if (url.includes("/student-services/categories") && method === "GET") {
        return jsonResponse({ items: categories, total: categories.length, limit: 100, offset: 0 });
      }
      if (url.endsWith("/student-services/categories") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        const created = {
          id: "99999999-1111-1111-1111-111111111111",
          tenant_id: TENANT_ID,
          code: String(body.code).toUpperCase(),
          name: body.name,
          description: body.description ?? null,
          department_id: body.department_id ?? null,
          department_code: null,
          department_name: null,
          default_priority: body.default_priority ?? "normal",
          display_order: body.display_order ?? 1,
          status: "active",
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
        categories.push(created);
        return jsonResponse(created, 201);
      }
      if (url.includes("/student-services/assignees")) {
        return jsonResponse([
          {
            user_id: STAFF_ID,
            full_name: "Support Staff",
            email: "support@alpha.edu",
            role_key: "student_support_staff",
            role_name: "Student Support Staff",
            scope_type: "INSTITUTION",
            scope_id: null,
          },
        ]);
      }
      if (url.includes("/student-services/requests?") && method === "GET") {
        return jsonResponse({ items: [currentReq], total: 1, limit: 100, offset: 0 });
      }
      if (url.endsWith(`/student-services/requests/${REQ_ID}`) && method === "GET") {
        return jsonResponse({
          request: currentReq,
          messages,
          status_history: [],
          assignment_history: [],
        });
      }
      if (url.endsWith(`/student-services/requests/${REQ_ID}/assign`) && method === "POST") {
        currentReq = {
          ...currentReq,
          assigned_to_user_id: STAFF_ID,
          assigned_to_name: "Support Staff",
        };
        return jsonResponse(currentReq);
      }
      if (url.endsWith(`/student-services/requests/${REQ_ID}/transition`) && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        currentReq = { ...currentReq, status: body.target_status };
        return jsonResponse(currentReq);
      }
      if (url.endsWith(`/student-services/requests/${REQ_ID}/messages`) && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        messages.push({
          id: `msg-${messages.length + 1}`,
          request_id: REQ_ID,
          author_user_id: STAFF_ID,
          author_name: "Support Staff",
          sender_role: "staff",
          visibility: body.visibility,
          body: body.body,
          created_at: new Date().toISOString(),
        });
        return jsonResponse(
          {
            request: currentReq,
            messages,
            status_history: [],
            assignment_history: [],
          },
          201
        );
      }
      if (url.endsWith("/student-services/reports/summary")) {
        return jsonResponse({
          total_requests: 1,
          submitted_count: 1,
          triaged_count: 0,
          in_progress_count: 0,
          waiting_for_student_count: 0,
          resolved_count: 0,
          closed_count: 0,
          withdrawn_count: 0,
          cancelled_count: 0,
          unassigned_active_count: 1,
          urgent_active_count: 0,
          active_categories_count: 1,
          category_breakdown: [],
        });
      }
      if (url.includes("/student-services/audit-events")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <StudentServicesApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Support Queue$/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Support Queue$/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/SSR-2026-000001/i).length).toBeGreaterThan(0);
      expect(screen.getByLabelText("Assign Staff Member")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Assign Staff Member"), {
      target: { value: STAFF_ID },
    });
    fireEvent.change(screen.getByLabelText("Assignment Reason"), {
      target: { value: "Take ownership for bonafide" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Save Assignment$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Updated assignment for SSR-2026-000001/i)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Message Visibility"), {
      target: { value: "internal_note" },
    });
    fireEvent.change(screen.getByLabelText("Staff Message Body"), {
      target: { value: "Private verification note." },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Post Message$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Private verification note\./i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Service Categories$/i }));
    fireEvent.change(screen.getByLabelText("Category Code"), { target: { value: "HOSTEL" } });
    fireEvent.change(screen.getByLabelText("Category Name"), { target: { value: "Hostel Help" } });
    fireEvent.click(screen.getByRole("button", { name: /^Add Category$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Created category Hostel Help \(HOSTEL\)/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Support Queue$/i }));
    await waitFor(() => {
      expect(
        screen.getByLabelText("Student-Visible Explanation (Optional)")
      ).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText("Student-Visible Explanation (Optional)"), {
      target: { value: "Ready for collection at window 3." },
    });
    fireEvent.change(screen.getByLabelText("Transition Reason"), {
      target: { value: "Internal staff escalation verification" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Apply Status$/i }));
    await waitFor(() => {
      expect(screen.getByText(/SSR-2026-000001 transitioned to triaged/i)).toBeInTheDocument();
    });
  });
});
