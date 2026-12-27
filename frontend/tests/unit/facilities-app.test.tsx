import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { FacilitiesApp } from "@/apps/FacilitiesApp";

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
const CAMPUS_ID = "cccccccc-1111-1111-1111-111111111111";
const BLDG_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const FLOOR_ID = "ffffffff-1111-1111-1111-111111111111";
const ROOM_ID = "11111111-2222-3333-4444-555555555555";
const REQ_ID = "99999999-1111-1111-1111-111111111111";

function buildUser(roleKey: string, perms: string[]) {
  return {
    id: "77777777-1111-1111-1111-111111111111",
    email: `${roleKey}@alpha.edu`,
    full_name: roleKey === "university_admin" ? "Alpha Admin" : "Student User",
    status: "active",
    email_verified: true,
    tenant_id: TENANT_ID,
    active_membership_id: "mem-1",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: ["institution.view", "department.view", ...perms],
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("FacilitiesApp UI unit tests", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "campusos_csrf=test-csrf-token";
  });

  it("allows Admin to create campus, view linked room scheduling impact, and transition maintenance with CSRF", async () => {
    let campuses: Array<Record<string, unknown>> = [];
    let maintStatus = "submitted";
    let statusCalledWithCsrf = false;

    const baseRoom = {
      id: ROOM_ID,
      tenant_id: TENANT_ID,
      campus_id: CAMPUS_ID,
      campus_code: "MAIN",
      campus_name: "Main Campus",
      building_id: BLDG_ID,
      building_code: "CSB",
      building_name: "CS Block",
      floor_id: FLOOR_ID,
      floor_code: "G",
      floor_name: "Ground Floor",
      department_id: null,
      department_code: null,
      department_name: null,
      room_code: "CS-101",
      room_name: "Algorithms Hall",
      room_type: "lecture_hall",
      capacity: 80,
      operational_status: "operational",
      is_accessible: true,
      accessibility_notes: null,
      description: null,
      notes: null,
      linked_academic_room_id: "acad-1",
      academic_room_status: "active",
      open_maintenance_count: 1,
      blocking_maintenance_count: 0,
      asset_count: 0,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };

    const baseMaint = () => ({
      id: REQ_ID,
      tenant_id: TENANT_ID,
      request_number: "MNT-2026-000001",
      campus_id: CAMPUS_ID,
      campus_code: "MAIN",
      campus_name: "Main Campus",
      building_id: BLDG_ID,
      building_code: "CSB",
      building_name: "CS Block",
      room_id: ROOM_ID,
      room_code: "CS-101",
      room_name: "Algorithms Hall",
      asset_id: null,
      asset_code: null,
      asset_name: null,
      category: "electrical",
      priority: "high",
      title: "Stage lighting breaker trip",
      description: "Main breaker trips when stage lights start",
      blocks_scheduling: false,
      maintenance_start_at: null,
      maintenance_end_at: null,
      status: maintStatus,
      reported_by_user_id: "stu-1",
      reported_by_name: "Student User",
      assigned_to_user_id: null,
      assigned_to_name: null,
      acknowledged_at: null,
      assigned_at: null,
      started_at: null,
      resolved_at: null,
      closed_at: null,
      cancelled_at: null,
      resolution_notes: null,
      created_at: "2026-12-27T00:00:00Z",
      updated_at: "2026-12-27T00:00:00Z",
    });

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.endsWith("/auth/me")) {
          return jsonResponse(
            buildUser("university_admin", [
              "facilities.campus.view",
              "facilities.campus.manage",
              "facilities.building.view",
              "facilities.building.manage",
              "facilities.room.view",
              "facilities.room.manage",
              "facilities.asset.view",
              "facilities.asset.manage",
              "facilities.maintenance.view",
              "facilities.maintenance.create",
              "facilities.maintenance.manage",
              "facilities.report.view",
            ])
          );
        }
        if (url.endsWith("/memberships/me")) {
          return jsonResponse({
            items: [
              {
                membership_id: "mem-1",
                tenant_id: TENANT_ID,
                tenant_name: "Alpha University",
                tenant_slug: "alpha",
                status: "active",
                roles: [{ role_key: "university_admin", scope_type: "INSTITUTION", scope_id: null }],
              },
            ],
          });
        }
        if (url.endsWith("/auth/policy")) {
          return jsonResponse({
            allow_self_registration: false,
            require_email_verification: false,
            oidc_configured: false,
            oidc_providers: [],
          });
        }
        if (url.endsWith("/facilities/reports/summary")) {
          return jsonResponse({
            total_campuses: campuses.length,
            active_campuses: campuses.length,
            total_buildings: 1,
            total_rooms: 1,
            operational_rooms: 1,
            maintenance_rooms: 0,
            closed_rooms: 0,
            total_room_capacity: 80,
            linked_academic_rooms: 1,
            unlinked_academic_rooms: 0,
            total_assets: 0,
            operational_assets: 0,
            open_maintenance_requests: 1,
            critical_open_requests: 0,
            campus_breakdown: [],
          });
        }
        if (url.includes("/facilities/campuses") && method === "GET") {
          return jsonResponse({ items: campuses, total: campuses.length, limit: 100, offset: 0 });
        }
        if (url.endsWith("/facilities/campuses") && method === "POST") {
          const headers = new Headers(init?.headers);
          expect(headers.get("X-CSRF-Token")).toBe("test-csrf-token");
          const created = {
            id: CAMPUS_ID,
            tenant_id: TENANT_ID,
            code: "MAIN",
            name: "Main Campus",
            address: null,
            city: "Bengaluru",
            state_region: null,
            country_code: "IN",
            postal_code: null,
            location_description: null,
            timezone: "Asia/Kolkata",
            operational_status: "active",
            contact_name: null,
            contact_email: null,
            contact_phone: null,
            building_count: 1,
            room_count: 1,
            created_at: "2026-12-01T00:00:00Z",
            updated_at: "2026-12-01T00:00:00Z",
          };
          campuses = [created];
          return jsonResponse(created, 201);
        }
        if (url.includes("/facilities/buildings") && method === "GET") {
          return jsonResponse({
            items: [
              {
                id: BLDG_ID,
                tenant_id: TENANT_ID,
                campus_id: CAMPUS_ID,
                campus_code: "MAIN",
                campus_name: "Main Campus",
                code: "CSB",
                name: "CS Block",
                description: null,
                total_floors: 4,
                building_type: "academic",
                operational_status: "active",
                contact_name: null,
                contact_email: null,
                contact_phone: null,
                floor_count: 1,
                room_count: 1,
                created_at: "2026-12-01T00:00:00Z",
                updated_at: "2026-12-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          });
        }
        if (url.endsWith(`/facilities/buildings/${BLDG_ID}/floors`)) {
          return jsonResponse({
            items: [
              {
                id: FLOOR_ID,
                tenant_id: TENANT_ID,
                campus_id: CAMPUS_ID,
                building_id: BLDG_ID,
                floor_code: "G",
                display_name: "Ground Floor",
                sort_order: 0,
                description: null,
                operational_status: "active",
                room_count: 1,
                created_at: "2026-12-01T00:00:00Z",
                updated_at: "2026-12-01T00:00:00Z",
              },
            ],
            total: 1,
          });
        }
        if (url.includes("/facilities/rooms?") || url.endsWith("/facilities/rooms")) {
          return jsonResponse({ items: [baseRoom], total: 1, limit: 100, offset: 0 });
        }
        if (url.endsWith(`/facilities/rooms/${ROOM_ID}/maintenance-impact`)) {
          return jsonResponse({
            facility_room_id: ROOM_ID,
            linked_academic_room_id: "acad-1",
            room_code: "CS-101",
            operational_status: "operational",
            scheduling_available: true,
            unavailable_reason: null,
            impacted_timetable_sessions: [],
            impacted_examination_sessions: [],
            active_blocking_maintenance: [],
          });
        }
        if (url.endsWith("/facilities/academic-rooms/unlinked")) {
          return jsonResponse({ items: [], total: 0 });
        }
        if (url.includes("/facilities/assets")) {
          return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
        }
        if (url.includes("/facilities/maintenance/requests") && method === "GET" && !url.includes(REQ_ID)) {
          return jsonResponse({ items: [baseMaint()], total: 1, limit: 100, offset: 0 });
        }
        if (url.endsWith(`/facilities/maintenance/requests/${REQ_ID}`) && method === "GET") {
          return jsonResponse({
            ...baseMaint(),
            history: [
              {
                id: "h-1",
                maintenance_request_id: REQ_ID,
                event_type: "created",
                from_status: null,
                to_status: maintStatus,
                assigned_to_user_id: null,
                assigned_to_name: null,
                reason: "Submitted",
                actor_user_id: "stu-1",
                actor_name: "Student User",
                created_at: "2026-12-27T00:00:00Z",
              },
            ],
            impacted_timetable_sessions: [],
            impacted_examination_sessions: [],
          });
        }
        if (url.endsWith(`/facilities/maintenance/requests/${REQ_ID}/transition`)) {
          const headers = new Headers(init?.headers);
          statusCalledWithCsrf = headers.get("X-CSRF-Token") === "test-csrf-token";
          maintStatus = "acknowledged";
          return jsonResponse({
            ...baseMaint(),
            history: [],
            impacted_timetable_sessions: [],
            impacted_examination_sessions: [],
          });
        }
        if (url.endsWith("/facilities/maintenance/assignees")) {
          return jsonResponse({ items: [] });
        }
        if (url.includes("/departments")) {
          return jsonResponse({ items: [] });
        }
        if (url.includes("/facilities/audit-events")) {
          return jsonResponse({ items: [], total: 0, limit: 40, offset: 0 });
        }
        return jsonResponse({});
      })
    );

    render(
      <AuthProvider>
        <FacilitiesApp />
      </AuthProvider>
    );

    await waitFor(() =>
      expect(screen.getByText(/Campus Infrastructure Breakdown/i)).toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole("button", { name: /^Campuses$/i }));
    fireEvent.change(screen.getByLabelText(/^Campus Code$/i), { target: { value: "MAIN" } });
    fireEvent.change(screen.getByLabelText(/^Campus Name$/i), { target: { value: "Main Campus" } });
    fireEvent.click(screen.getByRole("button", { name: /^Create Campus$/i }));
    await waitFor(() => expect(screen.getByText(/MAIN — Main Campus/i)).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /^Rooms & Scheduling$/i }));
    await waitFor(() => expect(screen.getByText(/CS-101 — Algorithms Hall/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Inspect Impact/i }));
    await waitFor(() => expect(screen.getByText(/Scheduling Available/i)).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /^Maintenance$/i }));
    fireEvent.click(screen.getByText(/MNT-2026-000001 — Stage lighting breaker trip/i));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Acknowledge$/i })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /^Acknowledge$/i }));
    await waitFor(() => expect(statusCalledWithCsrf).toBe(true));
  });

  it("renders AccessDeniedState when role has zero facilities permissions", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          return jsonResponse(buildUser("hr_staff", ["hr.employee.view"]));
        }
        if (url.endsWith("/memberships/me")) {
          return jsonResponse({
            items: [
              {
                membership_id: "mem-hr",
                tenant_id: TENANT_ID,
                tenant_name: "Alpha University",
                tenant_slug: "alpha",
                status: "active",
                roles: [{ role_key: "hr_staff", scope_type: "INSTITUTION", scope_id: null }],
              },
            ],
          });
        }
        if (url.endsWith("/auth/policy")) {
          return jsonResponse({
            allow_self_registration: false,
            require_email_verification: false,
            oidc_configured: false,
            oidc_providers: [],
          });
        }
        return jsonResponse({});
      })
    );

    render(
      <AuthProvider>
        <FacilitiesApp />
      </AuthProvider>
    );

    await waitFor(() =>
      expect(screen.getByText(/Campus Facilities Access Restricted/i)).toBeInTheDocument()
    );
  });
});
