import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { ThemeProvider } from "@/components/ui/ThemeProvider";
import { DesktopShell } from "@/shell/DesktopShell";

describe("CampusOS DesktopShell Foundation", () => {
  beforeEach(() => {
    window.innerWidth = 1440;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new Error("Offline in unit test"))
    );
  });

  it("renders unauthenticated demo banner, system bar, and dock", async () => {
    render(
      <ThemeProvider>
        <DesktopShell />
      </ThemeProvider>
    );

    expect(screen.getByText(/Demo Preview · Unauthenticated/i)).toBeInTheDocument();
    expect(screen.getByRole("banner", { name: /CampusOS System Bar/i })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: /Application Dock/i })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByText(/Backend API Not Running or Unreachable/i)).toBeInTheDocument()
    );
  });

  it("opens Application Launcher and Universal Search via Ctrl+K", async () => {
    render(
      <ThemeProvider>
        <DesktopShell />
      </ThemeProvider>
    );

    await waitFor(() =>
      expect(screen.getByText(/Backend API Not Running or Unreachable/i)).toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole("button", { name: /Open Application Launcher/i }));
    expect(screen.getByRole("dialog", { name: /Application Launcher/i })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByRole("dialog", { name: /Universal Search/i })).toBeInTheDocument();
  });

  it("switches demonstration personas cleanly", async () => {
    render(
      <ThemeProvider>
        <DesktopShell />
      </ThemeProvider>
    );

    await waitFor(() =>
      expect(screen.getByText(/Backend API Not Running or Unreachable/i)).toBeInTheDocument()
    );

    const select = screen.getByLabelText(/Select Demonstration Workspace Layout/i);
    fireEvent.change(select, { target: { value: "faculty" } });
    expect(screen.getAllByText(/Demo Faculty Workspace/i).length).toBeGreaterThan(0);
  });
});
