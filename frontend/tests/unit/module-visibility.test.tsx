import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import {
  getModuleByKey,
  getUserEffectivePermissions,
  getVisibleModules,
  isModuleVisibleForPermissions,
} from "@/apps/registry";
import { WorkspaceOverviewApp } from "@/apps/WorkspaceOverviewApp";
import { AppLauncher } from "@/shell/AppLauncher";
import { UniversalSearch } from "@/shell/UniversalSearch";
import { Dock } from "@/shell/Dock";
import { MobileShell } from "@/shell/MobileShell";
import { DesktopShell } from "@/shell/DesktopShell";
import { InstitutionScopedModuleHost } from "@/components/auth/InstitutionScopedModuleHost";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ThemeProvider } from "@/components/ui/ThemeProvider";
import { DEMO_PERSONAS } from "@/lib/demo-workspaces";
import { AuthUserResponse } from "@/types/api";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: vi.fn(),
    push: vi.fn(),
  }),
}));

function makeUser(overrides: Partial<AuthUserResponse> = {}): AuthUserResponse {
  return {
    id: "user-1",
    email: "user@alpha.edu",
    full_name: "Campus Member",
    status: "active",
    email_verified: true,
    active_session_id: "sess-1",
    tenant_id: "tenant-alpha",
    tenant_slug: "alpha",
    tenant_name: "Alpha University",
    active_membership_id: "mem-alpha",
    membership_status: "active",
    active_roles: [{ role_key: "student", scope_type: "SELF", scope_id: "user-1" }],
    effective_permissions: [],
    platform_roles: [],
    platform_permissions: [],
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as Response;
}

describe("P0-4 Frontend Module Permission Visibility & Live Workspace Integrity", () => {
  beforeEach(() => {
    window.innerWidth = 1440;
  });

  it("enforces requiredPermissions on Academics and aligns authorized vs unauthorized visibility", () => {
    const academics = getModuleByKey("academics");
    expect(academics?.requiredPermissions?.length).toBeGreaterThan(0);

    // Authorized when any academic view permission is granted
    expect(isModuleVisibleForPermissions(academics!, ["academic.structure.view"])).toBe(true);
    expect(isModuleVisibleForPermissions(academics!, ["academic.timetable.view"])).toBe(true);
    expect(isModuleVisibleForPermissions(academics!, ["academic.registration.view"])).toBe(true);

    // Hidden when user only holds non-academic permissions (e.g., student or HR)
    expect(
      isModuleVisibleForPermissions(academics!, ["institution.view", "student.self.view"])
    ).toBe(false);
    expect(isModuleVisibleForPermissions(academics!, ["hr.employee.view"])).toBe(false);

    // Core identity/access modules remain visible even before domain permissions are granted
    const minimalUser = makeUser({ effective_permissions: ["institution.view"] });
    const ids = getVisibleModules({ user: minimalUser, persona: DEMO_PERSONAS.student }).map(
      (m) => m.id
    );
    expect(ids).toEqual(["overview", "access", "account"]);
  });

  it("uses actual user permissions rather than demoVisibleTo or pinnedModules when authenticated", () => {
    // Finance has demoVisibleTo: ["student", "admin"] (omits "faculty"),
    // SIS & Examinations are omitted from some pinnedModules.
    // Real permissions MUST override demo persona restrictions.
    const facultyFinanceUser = makeUser({
      active_roles: [{ role_key: "faculty", scope_type: "DEPARTMENT", scope_id: "dept-cs" }],
      effective_permissions: [
        "institution.view",
        "finance.invoice.view",
        "sis.student.view",
        "exams.exam.view",
      ],
    });
    const visibleForFacultyPersona = getVisibleModules({
      user: facultyFinanceUser,
      persona: DEMO_PERSONAS.faculty,
    }).map((m) => m.id);

    expect(visibleForFacultyPersona).toContain("finance");
    expect(visibleForFacultyPersona).toContain("sis");
    expect(visibleForFacultyPersona).toContain("examinations");
    // Academics is pinned in DEMO_PERSONAS.faculty, but user lacks academic.* -> hidden!
    expect(visibleForFacultyPersona).not.toContain("academics");

    // Platform permissions are also honored alongside institutional permissions
    const combinedPerms = getUserEffectivePermissions(
      makeUser({
        effective_permissions: ["institution.view"],
        platform_permissions: ["platform.tenant.view"],
      })
    );
    expect(combinedPerms).toEqual(["institution.view", "platform.tenant.view"]);
  });

  it("renders Dock, AppLauncher, UniversalSearch, and MobileShell with identical permission visibility", () => {
    const registrar = makeUser({
      active_roles: [{ role_key: "registrar", scope_type: "INSTITUTION", scope_id: null }],
      effective_permissions: [
        "institution.view",
        "academic.structure.view",
        "sis.student.view",
        "finance.invoice.view",
      ],
    });
    const student = makeUser({
      effective_permissions: ["institution.view", "student.self.view", "attendance.self.view"],
    });

    // 1. Desktop Launcher & Search for Registrar: SIS + Finance + Academics visible, HR hidden
    const { rerender, unmount: unmountLauncher } = render(
      <ThemeProvider>
        <AppLauncher
          open
          user={registrar}
          persona={DEMO_PERSONAS.faculty}
          onClose={vi.fn()}
          onOpenModule={vi.fn()}
        />
      </ThemeProvider>
    );
    const regLauncher = within(screen.getByRole("dialog", { name: "Application Launcher" }));
    expect(regLauncher.getByRole("button", { name: /Academic Management \(M3\)/i })).toBeInTheDocument();
    expect(regLauncher.getByRole("button", { name: /Student Information System \(M2\)/i })).toBeInTheDocument();
    expect(regLauncher.getByRole("button", { name: /Finance & Fees Management/i })).toBeInTheDocument();
    expect(regLauncher.queryByRole("button", { name: /Faculty & HR Management/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Demonstration module catalog/i)).not.toBeInTheDocument();

    // 2. Desktop Launcher for Student: pinned Academics/Admissions/Finance must NOT appear
    rerender(
      <ThemeProvider>
        <AppLauncher
          open
          user={student}
          persona={DEMO_PERSONAS.student}
          onClose={vi.fn()}
          onOpenModule={vi.fn()}
        />
      </ThemeProvider>
    );
    const stuLauncher = within(screen.getByRole("dialog", { name: "Application Launcher" }));
    expect(stuLauncher.queryByRole("button", { name: /Academic Management \(M3\)/i })).not.toBeInTheDocument();
    expect(stuLauncher.queryByRole("button", { name: /Admissions & Enrollment \(M1\)/i })).not.toBeInTheDocument();
    expect(stuLauncher.queryByRole("button", { name: /Finance & Fees Management/i })).not.toBeInTheDocument();
    expect(stuLauncher.getByRole("button", { name: /Attendance Management/i })).toBeInTheDocument();
    expect(stuLauncher.getByRole("button", { name: /Institutions & Access Control/i })).toBeInTheDocument();
    unmountLauncher();

    // 3. Dock omits pinned restricted modules and includes authorized unpinned ones (SIS)
    const { unmount: unmountDock } = render(
      <Dock
        user={registrar}
        persona={DEMO_PERSONAS.student}
        windows={[]}
        activeWindowId={null}
        onToggleLauncher={vi.fn()}
        onOpenModule={vi.fn()}
        onFocusWindow={vi.fn()}
      />
    );
    expect(
      screen.getByRole("button", { name: /Open Student Information System \(M2\)/i })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Open Campus Facilities & Maintenance/i })
    ).not.toBeInTheDocument();
    unmountDock();

    // 4. UniversalSearch follows the exact same permission rules
    const { unmount: unmountSearch } = render(
      <UniversalSearch
        open
        user={student}
        persona={DEMO_PERSONAS.admin}
        onClose={vi.fn()}
        onOpenModule={vi.fn()}
      />
    );
    expect(
      within(screen.getByRole("dialog", { name: "Universal Search" })).queryByText(
        /Academic Management \(M3\)/i
      )
    ).not.toBeInTheDocument();
    unmountSearch();

    // 5. MobileShell hides demo persona selector, removes "Demo Student Workspace", and matches visibility
    render(
      <ThemeProvider>
        <MobileShell
          user={student}
          memberships={[]}
          onSelectInstitution={vi.fn()}
          persona={DEMO_PERSONAS.student}
          onSelectPersona={vi.fn()}
          apiProbe={{
            state: "connected",
            health: { status: "ok", service: "api", version: "0.1.0", environment: "test" },
            readiness: null,
            errorMessage: null,
          }}
          onRefreshApi={vi.fn()}
          onLogout={vi.fn()}
        />
      </ThemeProvider>
    );
    expect(screen.queryByLabelText(/Select Demonstration Workspace/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Demo Student Workspace/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Alpha University Workspace/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Modules$/i }));
    expect(screen.queryByRole("button", { name: /Academic Management \(M3\)/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Attendance Management/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Institutions & Access Control/i })).toBeInTheDocument();
  });

  it("removes misleading demo banners for authenticated WorkspaceOverviewApp while keeping explicit demo preview for unauthenticated mode", () => {
    const authedUser = makeUser({
      effective_permissions: ["institution.view", "attendance.self.view"],
    });

    const { rerender } = render(
      <WorkspaceOverviewApp
        user={authedUser}
        persona={DEMO_PERSONAS.student}
        apiProbe={{
          state: "connected",
          health: { status: "ok", service: "campusos-api", version: "0.1.0", environment: "test" },
          readiness: { status: "ready", checks: { database: { status: "ok", detail: "ready" } } },
          errorMessage: null,
        }}
        onRefreshApi={vi.fn()}
        onOpenModule={vi.fn()}
      />
    );
    expect(screen.queryByText(/Module Preview Data/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Sample Schedule/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Open Sample Academic Workspace/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Authorized Workspace Modules/i)).toBeInTheDocument();
    expect(screen.getByText(/Attendance Management/i)).toBeInTheDocument();
    expect(screen.queryByText(/Academic Management \(M3\)/i)).not.toBeInTheDocument();

    // Unauthenticated / explicit demo preview mode keeps DemoBoundaryBanner and demo cards
    rerender(
      <WorkspaceOverviewApp
        user={null}
        persona={DEMO_PERSONAS.student}
        apiProbe={{ state: "loading", health: null, readiness: null, errorMessage: null }}
        onRefreshApi={vi.fn()}
        onOpenModule={vi.fn()}
      />
    );
    expect(screen.getByRole("note")).toHaveTextContent(/Module Preview Data/i);
    expect(screen.getByText(/Sample Schedule/i)).toBeInTheDocument();
  });

  it("fails closed when navigating directly to restricted modules without demo messaging, and updates visibility on permission refresh", async () => {
    let phase: "student" | "registrar" = "student";
    document.cookie = "campusos_csrf=test-csrf; path=/";

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
          return jsonResponse(
            phase === "student"
              ? makeUser({
                  active_roles: [{ role_key: "student", scope_type: "SELF", scope_id: "user-1" }],
                  effective_permissions: ["institution.view", "student.self.view"],
                })
              : makeUser({
                  tenant_id: "tenant-beta",
                  tenant_slug: "beta",
                  tenant_name: "Beta University",
                  active_membership_id: "mem-beta",
                  active_roles: [
                    { role_key: "registrar", scope_type: "INSTITUTION", scope_id: null },
                  ],
                  effective_permissions: [
                    "institution.view",
                    "academic.structure.view",
                    "sis.student.view",
                  ],
                })
          );
        }
        if (url.endsWith("/memberships")) {
          return jsonResponse({
            items: [
              {
                membership_id: "mem-alpha",
                tenant_id: "tenant-alpha",
                tenant_slug: "alpha",
                tenant_name: "Alpha University",
                status: "active",
                starts_at: null,
                ends_at: null,
              },
              {
                membership_id: "mem-beta",
                tenant_id: "tenant-beta",
                tenant_slug: "beta",
                tenant_name: "Beta University",
                status: "active",
                starts_at: null,
                ends_at: null,
              },
            ],
          });
        }
        if (url.endsWith("/memberships/select-context")) {
          phase = "registrar";
          return jsonResponse({ status: "ok" });
        }
        if (url.endsWith("/health")) {
          return jsonResponse({ status: "ok", service: "campusos-api" });
        }
        if (url.endsWith("/ready")) {
          return jsonResponse({ status: "ready", checks: {} });
        }
        return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
      })
    );

    // Direct host render for restricted /workspace/academics fails closed
    const { unmount } = render(
      <ThemeProvider>
        <AuthProvider>
          <InstitutionScopedModuleHost
            moduleId="academics"
            fallbackTitle="Academic Management (M3)"
            fallbackDescription=""
          />
        </AuthProvider>
      </ThemeProvider>
    );
    expect(await screen.findByText(/Academic Catalog Access Denied/i)).toBeInTheDocument();
    expect(screen.queryByText(/Module Preview Data/i)).not.toBeInTheDocument();
    unmount();

    // DesktopShell dynamically unlocks Academics & SIS after switching to Beta registrar
    render(
      <ThemeProvider>
        <AuthProvider>
          <DesktopShell />
        </AuthProvider>
      </ThemeProvider>
    );
    await waitFor(() =>
      expect(screen.getByText(/Alpha University Workspace/i)).toBeInTheDocument()
    );
    expect(screen.queryByText(/Demo Student Workspace/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Open Academic Management \(M3\)/i })
    ).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Select Active Institution"), {
      target: { value: "mem-beta" },
    });
    await waitFor(() =>
      expect(screen.getByText(/Beta University Workspace/i)).toBeInTheDocument()
    );
    expect(
      screen.getByRole("button", { name: /Open Academic Management \(M3\)/i })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Open Student Information System \(M2\)/i })
    ).toBeInTheDocument();
  });
});
