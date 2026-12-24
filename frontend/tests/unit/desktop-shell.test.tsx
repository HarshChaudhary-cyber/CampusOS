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

describe("CampusOS Auth & DesktopShell Integration", () => {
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

  it("renders authenticated desktop shell, shortcuts, persona preview, and executes CSRF logout", async () => {
    document.cookie = "campusos_csrf=unit-test-csrf-token; path=/";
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
          tenant_id: null,
          membership_status: "none_assigned",
        });
      }
      if (url.endsWith("/auth/logout")) {
        const headers = (init?.headers ?? {}) as Record<string, string>;
        expect(headers["X-CSRF-Token"]).toBe("unit-test-csrf-token");
        return jsonResponse({ message: "Signed out cleanly." });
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
    expect(screen.getByRole("navigation", { name: /Application Dock/i })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByText(/Backend API Not Running or Unreachable/i)).toBeInTheDocument()
    );

    // Launcher + Ctrl+K search
    fireEvent.click(screen.getByRole("button", { name: /Open Application Launcher/i }));
    expect(screen.getByRole("dialog", { name: /Application Launcher/i })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByRole("dialog", { name: /Universal Search/i })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });

    // Switch preview layout
    const select = screen.getByLabelText(/Select Demonstration Workspace Layout/i);
    fireEvent.change(select, { target: { value: "faculty" } });
    expect(screen.getAllByText(/Demo Faculty Workspace/i).length).toBeGreaterThan(0);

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
