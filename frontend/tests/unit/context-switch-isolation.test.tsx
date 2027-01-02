import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AcademicsApp } from "@/apps/AcademicsApp";
import { ExaminationsApp } from "@/apps/ExaminationsApp";
import { FinanceApp } from "@/apps/FinanceApp";
import { ResearchApp } from "@/apps/ResearchApp";
import { NotificationsTabView } from "@/apps/comms-workflows/AnnouncementsAndInboxViews";
import { AuthProvider, useAuth } from "@/components/auth/AuthProvider";
import { ThemeProvider } from "@/components/ui/ThemeProvider";
import { DesktopShell } from "@/shell/DesktopShell";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: vi.fn(),
    push: vi.fn(),
  }),
}));

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as Response;
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const USER_ID = "user-multi-001";
const TENANT_A = "tenant-alpha-001";
const TENANT_B = "tenant-beta-002";
const TENANT_C = "tenant-gamma-003";
const MEM_A = "mem-alpha-001";
const MEM_B = "mem-beta-002";
const MEM_C = "mem-gamma-003";

type TenantKey = "A" | "B" | "C";

interface TenantScenario {
  tenantId: string;
  tenantSlug: string;
  tenantName: string;
  membershipId: string;
  roleKey: string;
  permissions: string[];
}

const ALL_TENANT_PERMS = [
  "institution.view",
  "department.view",
  "academic.structure.view",
  "academic.program.view",
  "academic.course.view",
  "academic.curriculum.view",
  "admissions.cycle.view",
  "exams.cycle.view",
  "exams.examination.view",
  "finance.category.view",
  "finance.structure.view",
  "research.project.view",
];

const SCENARIOS: Record<TenantKey, TenantScenario> = {
  A: {
    tenantId: TENANT_A,
    tenantSlug: "alpha-u",
    tenantName: "Alpha University",
    membershipId: MEM_A,
    roleKey: "registrar",
    permissions: ALL_TENANT_PERMS,
  },
  B: {
    tenantId: TENANT_B,
    tenantSlug: "beta-u",
    tenantName: "Beta University",
    membershipId: MEM_B,
    roleKey: "maintenance_staff",
    permissions: [
      "institution.view",
      "department.view",
      "academic.structure.view",
      "academic.program.view",
      "exams.cycle.view",
      "exams.examination.view",
      "finance.category.view",
      "finance.structure.view",
      "research.project.view",
      "facilities.campus.view",
      "facilities.room.view",
    ],
  },
  C: {
    tenantId: TENANT_C,
    tenantSlug: "gamma-u",
    tenantName: "Gamma University",
    membershipId: MEM_C,
    roleKey: "finance_staff",
    permissions: ["institution.view", "finance.category.view", "finance.structure.view"],
  },
};

function buildUserFor(key: TenantKey) {
  const s = SCENARIOS[key];
  return {
    id: USER_ID,
    email: "multi@campusos.edu",
    full_name: "Dr. Multi Tenant",
    status: "active",
    email_verified: true,
    active_session_id: "sess-1",
    tenant_id: s.tenantId,
    tenant_slug: s.tenantSlug,
    tenant_name: s.tenantName,
    active_membership_id: s.membershipId,
    membership_status: "active",
    active_roles: [{ role_key: s.roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: s.permissions,
    platform_roles: [],
    platform_permissions: [],
  };
}

function buildMembershipsList() {
  return (["A", "B", "C"] as TenantKey[]).map((key) => {
    const s = SCENARIOS[key];
    return {
      membership_id: s.membershipId,
      tenant_id: s.tenantId,
      tenant_slug: s.tenantSlug,
      tenant_name: s.tenantName,
      status: "active",
      roles: [{ role_key: s.roleKey, scope_type: "INSTITUTION", scope_id: null }],
    };
  });
}

function renderShellWithAuth() {
  return render(
    <ThemeProvider>
      <AuthProvider>
        <DesktopShell />
      </AuthProvider>
    </ThemeProvider>
  );
}

function DirectSwitchHarness({ children }: { children: React.ReactNode }) {
  const { user, selectInstitution, isSwitchingInstitution } = useAuth();
  return (
    <div>
      <div data-testid="active-tenant">{user?.tenant_name ?? "none"}</div>
      <div data-testid="switching-flag">{String(isSwitchingInstitution)}</div>
      <button type="button" onClick={() => void selectInstitution(MEM_B)}>
        Switch To Beta
      </button>
      <button type="button" onClick={() => void selectInstitution(MEM_C)}>
        Switch To Gamma
      </button>
      {children}
    </div>
  );
}

describe("Institution-switch frontend state isolation (CAMPUSOS-023R2)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
    document.documentElement.classList.remove("dark", "reduce-motion");
  });

  it("clears previous institution data, resets module selections/filters, preserves user theme & persona, and updates permission navigation", async () => {
    let activeKey: TenantKey = "A";
    const selectContextDeferred = createDeferred<Response>();

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/ready")) {
        return jsonResponse({
          status: "ok",
          checks: { database: { status: "ok", detail: "PostgreSQL ready" } },
        });
      }
      if (url.endsWith("/health")) {
        return jsonResponse({ status: "ok", database: "postgresql" });
      }
      if (url.endsWith("/info")) {
        return jsonResponse({ service: "campusos-api", version: "0.1.0", environment: "test" });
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
        return jsonResponse(buildUserFor(activeKey));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: buildMembershipsList() });
      }
      if (url.endsWith("/memberships/select-context")) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        if (body.membership_id === MEM_B) {
          activeKey = "B";
          return selectContextDeferred.promise;
        }
        activeKey = "A";
        return jsonResponse({ active_membership_id: MEM_A, tenant_id: TENANT_A });
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({
          items: [
            activeKey === "A"
              ? {
                  id: "yr-a",
                  tenant_id: TENANT_A,
                  code: "AY-ALPHA",
                  name: "Alpha Academic Year 2026",
                  start_date: "2026-07-01",
                  end_date: "2027-06-30",
                  status: "active",
                }
              : {
                  id: "yr-b",
                  tenant_id: TENANT_B,
                  code: "AY-BETA",
                  name: "Beta Academic Year 2027",
                  start_date: "2027-07-01",
                  end_date: "2028-06-30",
                  status: "active",
                },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/finance/categories")) {
        return jsonResponse({
          items: [
            activeKey === "A"
              ? {
                  id: "cat-a",
                  code: "ALPHA-TUI",
                  name: "Alpha Tuition Fee",
                  description: "Alpha tuition",
                  is_mandatory_default: true,
                  status: "active",
                }
              : {
                  id: "cat-b",
                  code: "BETA-LIB",
                  name: "Beta Library Fee",
                  description: "Beta library",
                  is_mandatory_default: true,
                  status: "active",
                },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
    });

    renderShellWithAuth();

    // Open Academic Management (M3) from Dock & verify Institution A data + role navigation
    await waitFor(() => {
      expect(screen.getByLabelText("Select Active Institution")).toBeInTheDocument();
    });
    // Verify real authenticated user does NOT see demo layout switcher or "Demo Student Workspace"
    expect(screen.queryByLabelText("Select Demonstration Workspace Layout")).not.toBeInTheDocument();
    expect(screen.queryByText(/Demo Student Workspace/i)).not.toBeInTheDocument();

    // Open Admissions via Application Launcher -> verify role-based navigation in Alpha
    fireEvent.click(screen.getByRole("button", { name: "Open Application Launcher" }));
    const alphaLauncher = within(screen.getByRole("dialog", { name: "Application Launcher" }));
    expect(alphaLauncher.getByRole("button", { name: /Academic Management \(M3\)/i })).toBeInTheDocument();
    expect(alphaLauncher.getByRole("button", { name: /Admissions & Enrollment \(M1\)/i })).toBeInTheDocument();
    expect(alphaLauncher.queryByRole("button", { name: /Campus Facilities & Maintenance/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close Application Launcher" }));

    // Set user-level preferences (dark theme & reduced motion via Control Centre)
    fireEvent.click(screen.getByRole("button", { name: "Open Control Centre" }));
    fireEvent.click(screen.getByRole("button", { name: /Theme Appearance/i }));
    fireEvent.click(screen.getByRole("button", { name: /Reduced Motion/i }));
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(screen.getByRole("button", { name: /Reduced Motion/i })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Close Control Centre" }));

    // Open Academic Management & enter an Alpha search filter
    fireEvent.click(screen.getByRole("button", { name: "Open Academic Management (M3)" }));
    await waitFor(() => {
      expect(screen.getByText("Alpha Academic Year 2026")).toBeInTheDocument();
    });
    const searchInput = screen.getByLabelText("Search academic records");
    fireEvent.change(searchInput, { target: { value: "Alpha Filter Query" } });
    expect(searchInput).toHaveValue("Alpha Filter Query");

    // Start institution switch to Beta -> verify clean loading boundary hides Alpha data
    fireEvent.change(screen.getByLabelText("Select Active Institution"), {
      target: { value: MEM_B },
    });
    await waitFor(() => {
      expect(screen.getByText("Switching institutional workspace...")).toBeInTheDocument();
    });
    expect(screen.queryByText("Alpha Academic Year 2026")).not.toBeInTheDocument();

    // Complete context switch -> Beta data loads, search filter resets, role nav updates, preferences survive
    await act(async () => {
      selectContextDeferred.resolve(
        jsonResponse({ active_membership_id: MEM_B, tenant_id: TENANT_B })
      );
    });

    await waitFor(() => {
      expect(screen.getByText("Beta Academic Year 2027")).toBeInTheDocument();
    });
    expect(screen.queryByText("Alpha Academic Year 2026")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Search academic records")).toHaveValue("");

    // Role-dependent navigation updated dynamically from registrar (Alpha) -> maintenance_staff (Beta)
    fireEvent.click(screen.getByRole("button", { name: "Open Application Launcher" }));
    const betaLauncher = within(screen.getByRole("dialog", { name: "Application Launcher" }));
    expect(betaLauncher.queryByRole("button", { name: /Admissions & Enrollment \(M1\)/i })).not.toBeInTheDocument();
    expect(betaLauncher.getByRole("button", { name: /Academic Management \(M3\)/i })).toBeInTheDocument();
    expect(betaLauncher.getByRole("button", { name: /Campus Facilities & Maintenance/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close Application Launcher" }));

    // User-level preferences remained intact across institution switch
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Open Control Centre" }));
    expect(screen.getByRole("button", { name: /Reduced Motion/i })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Close Control Centre" }));
  });

  it("drops delayed responses from Institution A after switching directly in ExaminationsApp & ResearchApp", async () => {
    let activeKey: TenantKey = "A";
    const alphaCyclesDeferred = createDeferred<Response>();
    const alphaProjectsDeferred = createDeferred<Response>();
    let cyclesCalls = 0;
    let projectsCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/ready")) {
        return jsonResponse({
          status: "ok",
          checks: { database: { status: "ok", detail: "PostgreSQL ready" } },
        });
      }
      if (url.endsWith("/health")) {
        return jsonResponse({ status: "ok", database: "postgresql" });
      }
      if (url.endsWith("/info")) {
        return jsonResponse({ service: "campusos-api", version: "0.1.0", environment: "test" });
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
        return jsonResponse(buildUserFor(activeKey));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: buildMembershipsList() });
      }
      if (url.endsWith("/memberships/select-context")) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        activeKey = body.membership_id === MEM_B ? "B" : "A";
        return jsonResponse({
          active_membership_id: body.membership_id,
          tenant_id: SCENARIOS[activeKey].tenantId,
        });
      }
      if (url.includes("/examinations/cycles")) {
        cyclesCalls += 1;
        if (cyclesCalls === 1) {
          return alphaCyclesDeferred.promise;
        }
        return jsonResponse({
          items: [
            {
              id: "cyc-b",
              tenant_id: TENANT_B,
              academic_year_id: "yr-b",
              academic_term_id: "term-b",
              name: "Beta Winter Exams",
              code: "BETA-WIN-27",
              cycle_type: "end_term",
              start_date: "2027-11-01",
              end_date: "2027-11-20",
              status: "published",
              allow_self_approval: false,
              grading_scale_json: null,
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (/\/research\/projects\/[^/?]+/.test(url)) {
        return jsonResponse({
          project: {
            id: "proj-b",
            tenant_id: TENANT_B,
            project_code: "RES-BETA-01",
            title: "Beta Clean Energy Project",
            status: "active",
            department_id: null,
            department_name: "General",
            start_date: "2027-01-01",
            end_date: null,
            budget_amount: "500000.00",
          },
          team_members: [],
          status_history: [],
        });
      }
      if (url.includes("/research/projects")) {
        projectsCalls += 1;
        if (projectsCalls === 1) {
          return alphaProjectsDeferred.promise;
        }
        return jsonResponse({
          items: [
            {
              id: "proj-b",
              tenant_id: TENANT_B,
              project_code: "RES-BETA-01",
              title: "Beta Clean Energy Project",
              status: "active",
              department_id: null,
              department_name: "General",
              start_date: "2027-01-01",
              end_date: null,
              budget_amount: "500000.00",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/research/academic-options")) {
        return jsonResponse({ programs: [], terms: [] });
      }
      return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
    });

    render(
      <AuthProvider>
        <DirectSwitchHarness>
          <ExaminationsApp />
          <ResearchApp />
        </DirectSwitchHarness>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("active-tenant")).toHaveTextContent("Alpha University");
    });

    // Trigger switch to Beta while Alpha's /examinations/cycles and /research/projects are still in flight
    fireEvent.click(screen.getByRole("button", { name: "Switch To Beta" }));

    await waitFor(() => {
      expect(screen.getByTestId("active-tenant")).toHaveTextContent("Beta University");
    });

    // Navigate to Cycles (in Examinations) and Projects (in Research) to inspect Beta items
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Cycles$/i })).toBeInTheDocument();
      expect(screen.getByRole("tab", { name: /^Projects$/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Cycles$/i }));
    fireEvent.click(screen.getByRole("tab", { name: /^Projects$/i }));

    await waitFor(() => {
      expect(screen.getAllByText(/Beta Winter Exams/i).length).toBeGreaterThan(0);
      expect(screen.getAllByText(/Beta Clean Energy Project/i).length).toBeGreaterThan(0);
    });

    // Now resolve delayed Institution A responses late — must be discarded
    await act(async () => {
      alphaCyclesDeferred.resolve(
        jsonResponse({
          items: [
            {
              id: "cyc-a-stale",
              tenant_id: TENANT_A,
              academic_year_id: "yr-a",
              academic_term_id: "term-a",
              name: "Alpha Stale Exam Cycle",
              code: "ALPHA-STALE",
              cycle_type: "end_term",
              start_date: "2026-12-01",
              end_date: "2026-12-20",
              status: "published",
              allow_self_approval: false,
              grading_scale_json: null,
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        })
      );
      alphaProjectsDeferred.resolve(
        jsonResponse({
          items: [
            {
              id: "proj-a-stale",
              tenant_id: TENANT_A,
              project_code: "RES-ALPHA-STALE",
              title: "Alpha Stale Grant Project",
              status: "active",
              department_id: null,
              department_name: "CS",
              start_date: "2026-01-01",
              end_date: null,
              budget_amount: "100000.00",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        })
      );
    });

    expect(screen.getAllByText(/Beta Winter Exams/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Beta Clean Energy Project/i).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Alpha Stale Exam Cycle/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Alpha Stale Grant Project/i)).not.toBeInTheDocument();
  });

  it("handles rapid consecutive switches (A -> B -> C) cleanly without out-of-order overwrite", async () => {
    let activeKey: TenantKey = "A";
    const selectBDeferred = createDeferred<Response>();
    const selectCDeferred = createDeferred<Response>();

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/ready")) {
        return jsonResponse({
          status: "ok",
          checks: { database: { status: "ok", detail: "PostgreSQL ready" } },
        });
      }
      if (url.endsWith("/health")) {
        return jsonResponse({ status: "ok", database: "postgresql" });
      }
      if (url.endsWith("/info")) {
        return jsonResponse({ service: "campusos-api", version: "0.1.0", environment: "test" });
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
        return jsonResponse(buildUserFor(activeKey));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: buildMembershipsList() });
      }
      if (url.endsWith("/memberships/select-context")) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        if (body.membership_id === MEM_B) {
          return selectBDeferred.promise;
        }
        if (body.membership_id === MEM_C) {
          return selectCDeferred.promise;
        }
      }
      if (url.includes("/finance/categories")) {
        const label =
          activeKey === "A"
            ? "Alpha Tuition Fee"
            : activeKey === "B"
              ? "Beta Library Fee"
              : "Gamma Hostel Fee";
        return jsonResponse({
          items: [
            {
              id: `cat-${activeKey}`,
              code: `CAT-${activeKey}`,
              name: label,
              description: `${label} desc`,
              is_mandatory_default: true,
              status: "active",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
    });

    render(
      <AuthProvider>
        <DirectSwitchHarness>
          <FinanceApp />
        </DirectSwitchHarness>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("active-tenant")).toHaveTextContent("Alpha University");
    });

    // Trigger rapid B then C before B completes
    fireEvent.click(screen.getByRole("button", { name: "Switch To Beta" }));
    fireEvent.click(screen.getByRole("button", { name: "Switch To Gamma" }));

    expect(screen.getByTestId("switching-flag")).toHaveTextContent("true");

    // Resolve C first, or B then C: serialized queue executes B then C; final authoritative tenant is C
    await act(async () => {
      activeKey = "B";
      selectBDeferred.resolve(jsonResponse({ active_membership_id: MEM_B, tenant_id: TENANT_B }));
    });
    await act(async () => {
      activeKey = "C";
      selectCDeferred.resolve(jsonResponse({ active_membership_id: MEM_C, tenant_id: TENANT_C }));
    });

    await waitFor(() => {
      expect(screen.getByTestId("active-tenant")).toHaveTextContent("Gamma University");
      expect(screen.getByTestId("switching-flag")).toHaveTextContent("false");
    });

    fireEvent.click(screen.getByRole("button", { name: /^Categories$/i }));
    await waitFor(() => {
      expect(screen.getByText("Gamma Hostel Fee")).toBeInTheDocument();
    });
    expect(screen.queryByText("Alpha Tuition Fee")).not.toBeInTheDocument();
    expect(screen.queryByText("Beta Library Fee")).not.toBeInTheDocument();
  });

  it("preserves authoritative Institution A context and shows error alert when switch fails", async () => {
    const activeKey: TenantKey = "A";

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/ready")) {
        return jsonResponse({
          status: "ok",
          checks: { database: { status: "ok", detail: "PostgreSQL ready" } },
        });
      }
      if (url.endsWith("/health")) {
        return jsonResponse({ status: "ok", database: "postgresql" });
      }
      if (url.endsWith("/info")) {
        return jsonResponse({ service: "campusos-api", version: "0.1.0", environment: "test" });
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
        return jsonResponse(buildUserFor(activeKey));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: buildMembershipsList() });
      }
      if (url.endsWith("/memberships/select-context")) {
        return jsonResponse({ detail: "Membership suspended in Beta University." }, 403);
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({
          items: [
            {
              id: "yr-a",
              tenant_id: TENANT_A,
              code: "AY-ALPHA",
              name: "Alpha Authoritative Year",
              start_date: "2026-07-01",
              end_date: "2027-06-30",
              status: "active",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
    });

    renderShellWithAuth();

    await waitFor(() => {
      expect(screen.getByLabelText("Select Active Institution")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Open Academic Management (M3)" }));
    await waitFor(() => {
      expect(screen.getByText("Alpha Authoritative Year")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Select Active Institution"), {
      target: { value: MEM_B },
    });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Institution Switch Failed/i);
    });
    expect(screen.getByLabelText("Select Active Institution")).toHaveValue(MEM_A);
    expect(
      screen.getByRole("button", { name: /Current institutional context and role/i })
    ).toHaveTextContent(/Alpha University/i);
    await waitFor(() => {
      expect(screen.getByText("Alpha Authoritative Year")).toBeInTheDocument();
    });
  });

  it("remounts cleanly after switch with no stale Alpha state and syncs NotificationsTabView preferences", async () => {
    let activeKey: TenantKey = "B";

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/ready")) {
        return jsonResponse({
          status: "ok",
          checks: { database: { status: "ok", detail: "PostgreSQL ready" } },
        });
      }
      if (url.endsWith("/health")) {
        return jsonResponse({ status: "ok", database: "postgresql" });
      }
      if (url.endsWith("/info")) {
        return jsonResponse({ service: "campusos-api", version: "0.1.0", environment: "test" });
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
        return jsonResponse(buildUserFor(activeKey));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: buildMembershipsList() });
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({
          items: [
            {
              id: "yr-b",
              tenant_id: TENANT_B,
              code: "AY-BETA",
              name: "Beta Reloaded Year",
              start_date: "2027-07-01",
              end_date: "2028-06-30",
              status: "active",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
    });

    const firstMount = renderShellWithAuth();
    await waitFor(() => {
      expect(screen.getByLabelText("Select Active Institution")).toHaveValue(MEM_B);
    });
    firstMount.unmount();

    activeKey = "B";
    render(
      <ThemeProvider>
        <AuthProvider>
          <AcademicsApp />
        </AuthProvider>
      </ThemeProvider>
    );
    await waitFor(() => {
      expect(screen.getByText("Beta Reloaded Year")).toBeInTheDocument();
    });

    // Verify NotificationsTabView syncs when new institution preferences arrive
    const noop = async () => {};
    const { rerender } = render(
      <NotificationsTabView
        notifications={[]}
        unreadCount={0}
        preferences={{
          id: "pref-a",
          tenant_id: TENANT_A,
          user_id: USER_ID,
          announcements_enabled: true,
          workflow_tasks_enabled: true,
          academics_exams_enabled: true,
          finance_enabled: true,
          placement_services_enabled: true,
          digest_mode: "immediate",
          updated_at: "2026-09-01T00:00:00Z",
        }}
        busy={false}
        onMarkRead={noop}
        onMarkAllRead={noop}
        onUpdatePreferences={noop}
      />
    );
    const annCheckbox = screen.getByLabelText(/Announcements/i) as HTMLInputElement;
    expect(annCheckbox.checked).toBe(true);

    rerender(
      <NotificationsTabView
        notifications={[]}
        unreadCount={0}
        preferences={{
          id: "pref-b",
          tenant_id: TENANT_B,
          user_id: USER_ID,
          announcements_enabled: false,
          workflow_tasks_enabled: false,
          academics_exams_enabled: true,
          finance_enabled: false,
          placement_services_enabled: true,
          digest_mode: "daily_summary",
          updated_at: "2027-01-01T00:00:00Z",
        }}
        busy={false}
        onMarkRead={noop}
        onMarkAllRead={noop}
        onUpdatePreferences={noop}
      />
    );
    expect(annCheckbox.checked).toBe(false);
  });
});
