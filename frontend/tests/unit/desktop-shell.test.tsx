import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { ThemeProvider } from "@/components/ui/ThemeProvider";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { AuthScreen } from "@/components/auth/AuthScreen";
import { DesktopShell } from "@/shell/DesktopShell";

const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: mockReplace,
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

describe("CampusOS Auth, Memberships & DesktopShell Integration", () => {
  beforeEach(() => {
    window.innerWidth = 1440;
    mockReplace.mockReset();
    document.cookie = "campusos_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  });

  it("redirects unauthenticated users away from protected routes to /login", async () => {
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
          return jsonResponse({ detail: "Not authenticated" }, 401);
        }
        throw new Error(`Unexpected fetch: ${url}`);
      })
    );

    render(
      <ThemeProvider>
        <AuthProvider>
          <ProtectedRoute>
            <DesktopShell />
          </ProtectedRoute>
        </AuthProvider>
      </ThemeProvider>
    );

    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login"));
    expect(screen.queryByRole("banner", { name: /CampusOS System Bar/i })).not.toBeInTheDocument();
  });

  it("renders login validation and backend authentication errors cleanly", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/auth/policy")) {
          return jsonResponse({
            allow_self_registration: true,
            require_email_verification: false,
            oidc_configured: false,
            oidc_providers: [
              { id: "google", name: "Google Workspace SSO", status: "not_configured" },
            ],
          });
        }
        if (url.endsWith("/auth/me")) {
          return jsonResponse({ detail: "Not authenticated" }, 401);
        }
        if (url.endsWith("/auth/login")) {
          return jsonResponse({ detail: "Invalid email or password." }, 401);
        }
        throw new Error(`Unexpected fetch: ${url}`);
      })
    );

    render(
      <ThemeProvider>
        <AuthProvider>
          <AuthScreen mode="login" />
        </AuthProvider>
      </ThemeProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: /^Sign In$/i }));
    expect(await screen.findByText(/Please enter a valid email address/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Institutional or Personal Email/i), {
      target: { value: "alice@campus.edu" },
    });
    fireEvent.change(screen.getByLabelText(/^Password$/i), {
      target: { value: "WrongPassword123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Sign In$/i }));

    expect(await screen.findByText(/Invalid email or password\./i)).toBeInTheDocument();
  });

  it("shows no-institution state, institutional access denied on admin tabs, and supports switching context", async () => {
    document.cookie = "campusos_csrf=unit-test-csrf-token; path=/";
    let selectedTenant = false;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
        return jsonResponse({
          id: "11111111-1111-1111-1111-111111111111",
          email: "alice@campus.edu",
          full_name: "Alice User",
          status: "active",
          email_verified: false,
          active_session_id: "22222222-2222-2222-2222-222222222222",
          tenant_id: selectedTenant ? "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa" : null,
          tenant_slug: selectedTenant ? "alpha-u" : null,
          tenant_name: selectedTenant ? "Alpha University" : null,
          active_membership_id: selectedTenant ? "mmmmmmmm-mmmm-mmmm-mmmm-mmmmmmmmmmmm" : null,
          membership_status: selectedTenant ? "active" : "none_selected",
          active_roles: selectedTenant
            ? [{ role_key: "student", scope_type: "SELF", scope_id: "11111111-1111-1111-1111-111111111111" }]
            : [],
          effective_permissions: selectedTenant ? ["institution.view", "student.self.view"] : [],
          platform_roles: [],
          platform_permissions: [],
        });
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({
          items: [
            {
              membership_id: "mmmmmmmm-mmmm-mmmm-mmmm-mmmmmmmmmmmm",
              tenant_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
              tenant_slug: "alpha-u",
              tenant_name: "Alpha University",
              status: "active",
              starts_at: null,
              ends_at: null,
              is_active_context: selectedTenant,
            },
          ],
        });
      }
      if (url.endsWith("/memberships/select-context")) {
        const headers = (init?.headers ?? {}) as Record<string, string>;
        expect(headers["X-CSRF-Token"]).toBe("unit-test-csrf-token");
        selectedTenant = true;
        return jsonResponse({
          tenant_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
          tenant_slug: "alpha-u",
          tenant_name: "Alpha University",
          membership_id: "mmmmmmmm-mmmm-mmmm-mmmm-mmmmmmmmmmmm",
          membership_status: "active",
          roles: [],
          effective_permissions: ["institution.view", "student.self.view"],
          platform_roles: [],
          platform_permissions: [],
        });
      }
      if (url.endsWith("/auth/logout")) {
        const headers = (init?.headers ?? {}) as Record<string, string>;
        expect(headers["X-CSRF-Token"]).toBe("unit-test-csrf-token");
        return jsonResponse({ status: "logged_out", detail: "Current session revoked." });
      }
      throw new Error("Offline in unit test");
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ThemeProvider>
        <AuthProvider>
          <ProtectedRoute>
            <DesktopShell />
          </ProtectedRoute>
        </AuthProvider>
      </ThemeProvider>
    );

    expect(await screen.findByRole("banner", { name: /CampusOS System Bar/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Current signed-in user Alice User/i })).toBeInTheDocument();

    // Open Institutions & Access window and select Alpha University context
    fireEvent.click(screen.getByRole("button", { name: /^Institutions & Access$/i }));
    const selectBtn = await screen.findByRole("button", { name: /Select Active Institution/i });
    fireEvent.click(selectBtn);

    await waitFor(() =>
      expect(screen.getAllByText(/Alpha University/i).length).toBeGreaterThan(0)
    );

    // Student role cannot view Members & Roles tab -> explicit AccessDeniedState
    fireEvent.click(screen.getByRole("tab", { name: /Members & Roles/i }));
    expect(await screen.findByText(/Institutional Access Denied/i)).toBeInTheDocument();

    // Ctrl+K search
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByRole("dialog", { name: /Universal Search/i })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });

    // Sign out
    fireEvent.click(screen.getByRole("button", { name: /Sign Out/i }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/auth/logout"),
        expect.objectContaining({ method: "POST" })
      )
    );
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login"));
  });
});
