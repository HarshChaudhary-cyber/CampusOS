import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { CommsWorkflowsApp } from "@/apps/CommsWorkflowsApp";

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
const USER_ID = "77777777-1111-1111-1111-111111111111";
const OTHER_USER_ID = "88888888-1111-1111-1111-111111111111";

function buildUser(roleKey: string, perms: string[]) {
  return {
    id: USER_ID,
    email: `${roleKey}@alpha.edu`,
    full_name: roleKey === "university_admin" ? "Admin Alpha" : "Student Alpha",
    status: "active",
    email_verified: true,
    tenant_id: TENANT_ID,
    tenant_slug: "alpha-univ",
    tenant_name: "Alpha University",
    active_membership_id: "mem-1",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: ["institution.view", ...perms],
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("CommsWorkflowsApp UI unit tests", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "campusos_csrf=test-csrf-token";
  });

  it("denies access cleanly when user has no communication/workflow/analytics permissions", async () => {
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
      if (url.endsWith("/auth/me")) return jsonResponse(buildUser("parent_guardian", []));
      if (url.endsWith("/memberships")) return jsonResponse([]);
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AuthProvider>
        <CommsWorkflowsApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(
        screen.getByText(/Communication & Analytics Access Not Granted/i)
      ).toBeInTheDocument();
    });
  });

  it("supports notification read state, announcement publish, task approval, and analytics rendering", async () => {
    let notifStatus: "unread" | "read" = "unread";
    let annStatus: "draft" | "published" = "draft";
    let taskStatus: "pending" | "approved" = "pending";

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
        return jsonResponse(
          buildUser("university_admin", [
            "comms.announcement.view",
            "comms.announcement.manage",
            "comms.announcement.publish",
            "comms.announcement.audience.manage",
            "comms.notification.self",
            "workflow.definition.view",
            "workflow.definition.manage",
            "workflow.task.view",
            "workflow.task.act",
            "analytics.institution.view",
          ])
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.endsWith("/comms-workflows/context-options")) {
        return jsonResponse({
          departments: [{ id: DEPT_CS_ID, code: "CS", name: "Computer Science" }],
          programs: [],
          academic_years: [],
          academic_terms: [],
          roles: ["registrar", "university_admin", "student"],
        });
      }
      if (url.includes("/comms-workflows/announcements") && method === "GET") {
        return jsonResponse({
          items: [
            {
              id: "ann-1",
              tenant_id: TENANT_ID,
              announcement_code: "ANN-2026-000001",
              title: "Convocation Schedule",
              summary: "Annual convocation dates",
              body: "Ceremony starts at 10:00 AM.",
              internal_notes: "Draft check completed",
              reviewer_comments: null,
              category: "governance",
              priority: "high",
              audience_scope: "institution",
              department_id: null,
              academic_year_id: null,
              academic_term_id: null,
              program_id: null,
              status: annStatus,
              requires_approval: false,
              requires_acknowledgement: true,
              is_mandatory: false,
              attachment_refs: [],
              publish_at: null,
              starts_at: null,
              expires_at: null,
              submitted_by_user_id: null,
              approved_by_user_id: null,
              approved_at: null,
              published_by_user_id: null,
              published_at: null,
              archived_at: null,
              workflow_instance_id: null,
              audiences: [],
              my_read_at: null,
              my_acknowledged_at: null,
              read_count: 1,
              acknowledged_count: 0,
              created_at: "2026-12-30T10:00:00Z",
              updated_at: "2026-12-30T10:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith("/comms-workflows/announcements/ann-1/publish") && method === "POST") {
        expect(init?.headers).toMatchObject({ "X-CSRF-Token": "test-csrf-token" });
        annStatus = "published";
        return jsonResponse({ id: "ann-1", status: "published" });
      }
      if (url.endsWith("/comms-workflows/notifications") && method === "GET") {
        return jsonResponse({
          items: [
            {
              id: "notif-1",
              tenant_id: TENANT_ID,
              recipient_user_id: USER_ID,
              category: "workflow_task",
              priority: "normal",
              is_mandatory: false,
              title: "Pending Review",
              body: "Approval requested",
              entity_type: "workflow_task",
              entity_id: "task-1",
              action_url: "/workspace/communications",
              dedupe_key: "wf:task-1",
              status: notifStatus,
              read_at: notifStatus === "read" ? "2026-12-30T10:05:00Z" : null,
              source_event_type: "workflow.task.assigned",
              created_at: "2026-12-30T10:00:00Z",
            },
          ],
          total: 1,
          unread_count: notifStatus === "unread" ? 1 : 0,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith("/comms-workflows/notifications/notif-1/read") && method === "POST") {
        notifStatus = "read";
        return jsonResponse({ id: "notif-1", status: "read" });
      }
      if (url.endsWith("/comms-workflows/notifications/preferences")) {
        return jsonResponse({
          id: "pref-1",
          tenant_id: TENANT_ID,
          user_id: USER_ID,
          announcements_enabled: true,
          workflow_tasks_enabled: true,
          academics_exams_enabled: true,
          finance_enabled: true,
          placement_services_enabled: true,
          digest_mode: "immediate",
          updated_at: "2026-12-30T10:00:00Z",
        });
      }
      if (url.endsWith("/comms-workflows/workflows/definitions")) {
        return jsonResponse({ items: [], total: 0 });
      }
      if (url.endsWith("/comms-workflows/workflows/tasks")) {
        return jsonResponse({
          items: [
            {
              id: "task-1",
              tenant_id: TENANT_ID,
              instance_id: "inst-1",
              step_id: "step-1",
              step_order: 1,
              assignment_type: "role",
              assigned_role_key: "university_admin",
              assigned_department_id: null,
              assigned_user_id: null,
              required_domain_permission: null,
              status: taskStatus,
              due_at: null,
              escalated_at: null,
              escalated_to_role_key: null,
              escalation_reason: null,
              acted_by_user_id: null,
              acted_at: null,
              decision_comment: null,
              decision_reason: null,
              instance_code: "WFI-2026-000001",
              instance_title: "Research Grant Request",
              target_domain: "research",
              entity_type: "research_proposal",
              entity_id: "prop-1",
              department_id: DEPT_CS_ID,
              requester_user_id: OTHER_USER_ID,
              created_at: "2026-12-30T10:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith("/comms-workflows/workflows/tasks/task-1/act") && method === "POST") {
        taskStatus = "approved";
        return jsonResponse({ id: "inst-1", status: "approved", domain_action_status: "succeeded", tasks: [], history: [] });
      }
      if (url.endsWith("/comms-workflows/workflows/instances/inst-retry/reconcile-domain-action") && method === "POST") {
        expect(init?.headers).toMatchObject({ "X-CSRF-Token": "test-csrf-token" });
        return jsonResponse({ id: "inst-retry", status: "approved", domain_action_status: "reconciled", tasks: [], history: [] });
      }
      if (url.endsWith("/comms-workflows/workflows/instances")) {
        return jsonResponse({
          items: [
            {
              id: "inst-retry",
              tenant_id: TENANT_ID,
              instance_code: "WFI-2026-000099",
              definition_id: "def-1",
              definition_version: 1,
              target_domain: "examinations",
              entity_type: "examination",
              entity_id: "exam-1",
              department_id: DEPT_CS_ID,
              title: "Exam Result Approval Retry",
              summary: null,
              status: "in_progress",
              current_step_order: 1,
              requester_user_id: OTHER_USER_ID,
              completed_at: null,
              cancelled_reason: null,
              status_reason: null,
              domain_action_status: "failed_retryable",
              domain_action_type: "examination.approved",
              domain_action_attempt_count: 1,
              domain_action_last_error: "[EXAM_MARKS_NOT_VERIFIED] Verify marks first.",
              domain_action_executed_at: null,
              tasks: [],
              history: [],
              created_at: "2026-12-30T10:00:00Z",
              updated_at: "2026-12-30T10:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url.includes("/comms-workflows/analytics/dashboard")) {
        return jsonResponse({
          scope_mode: "institution",
          department_id: null,
          window_days: 90,
          generated_at: "2026-12-30T10:00:00Z",
          deferred_metrics: [],
          metric_definitions: [],
          sections: [
            {
              category: "admissions",
              title: "Admissions Pipeline",
              available: true,
              scope: "institution",
              unavailable_reason: null,
              metrics: { total_applications: 14, approved: 9 },
            },
            {
              category: "hr",
              title: "Faculty & HR Summaries",
              available: false,
              scope: "unavailable",
              unavailable_reason: "Protected HR workforce metrics require hr.report.view.",
              metrics: {},
            },
          ],
        });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <CommsWorkflowsApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Connected Governance, Notifications & Analytics/i)).toBeInTheDocument();
    });

    // Publish announcement with CSRF
    fireEvent.click(screen.getByRole("tab", { name: /Announcements/i }));
    await waitFor(() => {
      expect(screen.getByText("Convocation Schedule")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Publish Announcement/i }));
    await waitFor(() => {
      expect(screen.getByText(/Announcement published to targeted audience/i)).toBeInTheDocument();
    });

    // Mark notification read
    fireEvent.click(screen.getByRole("tab", { name: /Inbox \(1\)/i }));
    fireEvent.click(screen.getByRole("button", { name: /^Mark Read$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Notification marked read/i)).toBeInTheDocument();
    });

    // Approve workflow task & reconcile failed retryable domain action
    fireEvent.click(screen.getByRole("tab", { name: /My Tasks/i }));
    fireEvent.click(screen.getByRole("button", { name: /Approve Task/i }));
    await waitFor(() => {
      expect(screen.getByText(/Workflow task action 'approve' recorded/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Domain: failed retryable/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Retry \/ Reconcile Domain Action/i }));
    await waitFor(() => {
      expect(screen.getByText(/Workflow domain action 'approve' reconciled/i)).toBeInTheDocument();
    });

    // Inspect Analytics available vs unavailable sections
    fireEvent.click(screen.getByRole("tab", { name: /Analytics/i }));
    expect(screen.getByText("Admissions Pipeline")).toBeInTheDocument();
    expect(
      screen.getByText(/Protected HR workforce metrics require hr.report.view/i)
    ).toBeInTheDocument();
  });
});
