import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const CAMPUS_ID = "cccccccc-1111-1111-1111-111111111111";
const BLDG_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const FLOOR_ID = "ffffffff-1111-1111-1111-111111111111";
const ROOM_ID = "11111111-2222-3333-4444-555555555555";
const REQ_ID = "99999999-1111-1111-1111-111111111111";
const MAINT_UID = "77777777-3333-3333-3333-333333333333";

async function setupMockFacilitiesRoutes(page: Page) {
  let roomStatus = "operational";
  let maintStatus = "submitted";

  const makeRoom = () => ({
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
    room_name: "Algorithms Lecture Hall",
    room_type: "lecture_hall",
    capacity: 80,
    operational_status: roomStatus,
    is_accessible: true,
    accessibility_notes: null,
    description: null,
    notes: null,
    linked_academic_room_id: "acad-1",
    academic_room_status: roomStatus === "operational" ? "active" : "maintenance",
    open_maintenance_count: maintStatus === "closed" ? 0 : 1,
    blocking_maintenance_count: 0,
    asset_count: 1,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  });

  const makeMaint = () => ({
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
    room_name: "Algorithms Lecture Hall",
    asset_id: null,
    asset_code: null,
    asset_name: null,
    category: "electrical",
    priority: "high",
    title: "Projector power supply failure",
    description: "Main ceiling drop unit fails to power on",
    blocks_scheduling: false,
    maintenance_start_at: null,
    maintenance_end_at: null,
    status: maintStatus,
    reported_by_user_id: "stu-1",
    reported_by_name: "Student Alpha",
    assigned_to_user_id: maintStatus === "submitted" ? null : MAINT_UID,
    assigned_to_name: maintStatus === "submitted" ? null : "Maintenance Staff Alpha",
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

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();

    if (url.endsWith("/auth/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "77777777-1111-1111-1111-111111111111",
          email: "admin@alpha.edu",
          full_name: "Alpha Admin",
          status: "active",
          email_verified: true,
          tenant_id: TENANT_ID,
          active_membership_id: "mem-admin-1",
          membership_status: "active",
          active_roles: [{ role_key: "university_admin", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "department.view",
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
          ],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/memberships/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              membership_id: "mem-admin-1",
              tenant_id: TENANT_ID,
              tenant_name: "Alpha University",
              tenant_slug: "alpha",
              status: "active",
              roles: [{ role_key: "university_admin", scope_type: "INSTITUTION", scope_id: null }],
            },
          ],
        }),
      });
    }
    if (url.endsWith("/auth/policy")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        }),
      });
    }
    if (url.endsWith("/facilities/reports/summary")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total_campuses: 1,
          active_campuses: 1,
          total_buildings: 1,
          total_rooms: 1,
          operational_rooms: roomStatus === "operational" ? 1 : 0,
          maintenance_rooms: roomStatus === "maintenance" ? 1 : 0,
          closed_rooms: 0,
          total_room_capacity: 80,
          linked_academic_rooms: 1,
          unlinked_academic_rooms: 0,
          total_assets: 1,
          operational_assets: 1,
          open_maintenance_requests: 1,
          critical_open_requests: 0,
          campus_breakdown: [
            {
              campus_id: CAMPUS_ID,
              campus_code: "MAIN",
              campus_name: "Main Campus",
              buildings: 1,
              rooms: 1,
              operational_rooms: roomStatus === "operational" ? 1 : 0,
              open_maintenance_requests: 1,
            },
          ],
        }),
      });
    }
    if (url.includes("/facilities/campuses") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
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
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        }),
      });
    }
    if (url.includes("/facilities/buildings") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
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
        }),
      });
    }
    if (url.endsWith(`/facilities/buildings/${BLDG_ID}/floors`)) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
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
        }),
      });
    }
    if (url.includes("/facilities/rooms") && method === "GET" && !url.includes("maintenance-impact")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [makeRoom()], total: 1, limit: 100, offset: 0 }),
      });
    }
    if (url.endsWith(`/facilities/rooms/${ROOM_ID}/maintenance-impact`)) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          facility_room_id: ROOM_ID,
          linked_academic_room_id: "acad-1",
          room_code: "CS-101",
          operational_status: roomStatus,
          scheduling_available: roomStatus === "operational",
          unavailable_reason:
            roomStatus === "maintenance" ? "Room operational status is 'maintenance'." : null,
          impacted_timetable_sessions: [],
          impacted_examination_sessions: [],
          active_blocking_maintenance: [],
        }),
      });
    }
    if (url.endsWith(`/facilities/rooms/${ROOM_ID}/status`) && method === "POST") {
      roomStatus = "maintenance";
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(makeRoom()) });
    }
    if (url.endsWith("/facilities/academic-rooms/unlinked")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], total: 0 }) });
    }
    if (url.includes("/facilities/assets")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "asset-1",
              tenant_id: TENANT_ID,
              asset_code: "AST-2026-000001",
              campus_id: CAMPUS_ID,
              campus_code: "MAIN",
              campus_name: "Main Campus",
              building_id: BLDG_ID,
              building_code: "CSB",
              building_name: "CS Block",
              room_id: ROOM_ID,
              room_code: "CS-101",
              room_name: "Algorithms Lecture Hall",
              name: "4K Projector",
              category: "av_equipment",
              manufacturer: "Epson",
              model_number: null,
              serial_number: "EPS-100",
              installation_date: "2026-08-01",
              operational_status: "operational",
              notes: null,
              created_at: "2026-12-01T00:00:00Z",
              updated_at: "2026-12-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        }),
      });
    }
    if (url.endsWith("/facilities/maintenance/assignees")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              user_id: MAINT_UID,
              full_name: "Maintenance Staff Alpha",
              email: "maint@alpha.edu",
              role_keys: ["maintenance_staff"],
            },
          ],
        }),
      });
    }
    if (url.includes("/facilities/maintenance/requests") && method === "GET" && !url.includes(REQ_ID)) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [makeMaint()], total: 1, limit: 100, offset: 0 }),
      });
    }
    if (url.endsWith(`/facilities/maintenance/requests/${REQ_ID}`) && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...makeMaint(),
          history: [
            {
              id: "h-1",
              maintenance_request_id: REQ_ID,
              event_type: "created",
              from_status: null,
              to_status: "submitted",
              assigned_to_user_id: null,
              assigned_to_name: null,
              reason: "Submitted by student",
              actor_user_id: "stu-1",
              actor_name: "Student Alpha",
              created_at: "2026-12-27T00:00:00Z",
            },
          ],
          impacted_timetable_sessions: [],
          impacted_examination_sessions: [],
        }),
      });
    }
    if (url.endsWith(`/facilities/maintenance/requests/${REQ_ID}/transition`) && method === "POST") {
      maintStatus = "assigned";
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...makeMaint(),
          history: [],
          impacted_timetable_sessions: [],
          impacted_examination_sessions: [],
        }),
      });
    }
    if (url.includes("/departments")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [] }) });
    }
    if (url.includes("/facilities/audit-events")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 40, offset: 0 }),
      });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({}) });
  });
}

test("Campus Facilities mocked workspace workflow and WCAG 2.1 AA check", async ({ page }) => {
  await page.context().addCookies([
    { name: "campusos_csrf", value: "mock-csrf-token", url: "http://127.0.0.1:3000" },
  ]);
  await setupMockFacilitiesRoutes(page);
  await page.goto("/workspace/facilities");

  await expect(page.getByText(/Campus Infrastructure Breakdown/i)).toBeVisible();

  await page.getByRole("button", { name: /^Rooms & Scheduling$/i }).click();
  await expect(page.getByText(/CS-101 — Algorithms Lecture Hall/i)).toBeVisible();
  await page.getByRole("button", { name: /Inspect Impact/i }).click();
  await expect(page.getByText(/Scheduling Available/i)).toBeVisible();

  await page.getByRole("button", { name: /^Set Under Maintenance$/i }).click();
  await expect(page.getByRole("alertdialog")).toBeVisible();
  await page.getByRole("button", { name: /^Confirm Action$/i }).click();
  await expect(page.getByText(/Scheduling Blocked/i)).toBeVisible();

  await page.getByRole("button", { name: /^Maintenance$/i }).click();
  await page.getByText(/MNT-2026-000001 — Projector power supply failure/i).click();
  await page.getByRole("button", { name: /^Assign Technician$/i }).click();
  await expect(page.getByText(/Work order assigned\./i)).toBeVisible();

  const axeRes = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(axeRes.violations).toEqual([]);
});
