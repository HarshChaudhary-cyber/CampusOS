"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowUpRight, Building2, ShieldCheck } from "lucide-react";
import { ApiProbeState } from "@/types/api";
import {
  DemoPersonaId,
  DesktopWindow,
  ModuleKey,
  WindowSnap,
  WorkspaceId,
} from "@/types/desktop";
import { DEMO_PERSONAS } from "@/lib/demo-workspaces";
import { probeBackendFoundation } from "@/lib/api-client";
import { getModuleByKey, isModuleVisibleForPermissions } from "@/apps/registry";
import { useAuth } from "@/components/auth/AuthProvider";
import { SystemBar } from "@/shell/SystemBar";
import { Dock, ModuleIcon } from "@/shell/Dock";
import { AppLauncher } from "@/shell/AppLauncher";
import { UniversalSearch } from "@/shell/UniversalSearch";
import { ControlCentre } from "@/shell/ControlCentre";
import { WindowHost } from "@/shell/WindowHost";
import { MobileShell } from "@/shell/MobileShell";
import { WorkspaceOverviewApp } from "@/apps/WorkspaceOverviewApp";
import { AccountSecurityApp } from "@/apps/AccountSecurityApp";
import { AccessControlApp } from "@/apps/AccessControlApp";
import { AcademicsApp } from "@/apps/AcademicsApp";
import { AdmissionsApp } from "@/apps/AdmissionsApp";
import { CommsWorkflowsApp } from "@/apps/CommsWorkflowsApp";
import { AttendanceApp } from "@/apps/AttendanceApp";
import { ExaminationsApp } from "@/apps/ExaminationsApp";
import { FinanceApp } from "@/apps/FinanceApp";
import { HRApp } from "@/apps/HRApp";
import { FacilitiesApp } from "@/apps/FacilitiesApp";
import { PlacementApp } from "@/apps/PlacementApp";
import { ResearchApp } from "@/apps/ResearchApp";
import { SisApp } from "@/apps/SisApp";
import { StudentServicesApp } from "@/apps/StudentServicesApp";
import { EmptyState } from "@/components/ui/StatusStates";

export function DesktopShell() {
  const router = useRouter();
  const { user, memberships, selectInstitution, logout } = useAuth();
  const [personaId, setPersonaId] = useState<DemoPersonaId>("student");
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceId>("General");
  const [isMobile, setIsMobile] = useState(false);

  const [windows, setWindows] = useState<DesktopWindow[]>([
    {
      id: "win-initial-overview",
      moduleId: "overview",
      title: "CampusOS Workspace Overview",
      workspace: "General",
      minimized: false,
      snap: "none",
      zIndex: 10,
    },
  ]);
  const [activeWindowId, setActiveWindowId] = useState<string | null>("win-initial-overview");
  const [topZ, setTopZ] = useState(11);

  const [launcherOpen, setLauncherOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [controlOpen, setControlOpen] = useState(false);

  const [apiProbe, setApiProbe] = useState<ApiProbeState>({
    state: "loading",
    health: null,
    readiness: null,
    errorMessage: null,
  });

  const refreshBackendProbe = useCallback(async (signal?: AbortSignal) => {
    setApiProbe((prev) => ({ ...prev, state: "loading", errorMessage: null }));
    const next = await probeBackendFoundation(signal);
    setApiProbe(next);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    refreshBackendProbe(controller.signal).catch(() => {});
    return () => controller.abort();
  }, [refreshBackendProbe]);

  useEffect(() => {
    const onResize = () => setIsMobile(window.innerWidth < 768);
    onResize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setLauncherOpen(false);
        setControlOpen(false);
        setSearchOpen((v) => !v);
      } else if (e.key === "Escape") {
        setLauncherOpen(false);
        setSearchOpen(false);
        setControlOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const persona = DEMO_PERSONAS[personaId];

  const openModule = useCallback(
    (moduleId: ModuleKey) => {
      const def = getModuleByKey(moduleId);
      if (!def) return;
      setActiveWorkspace(def.workspace);

      setWindows((prev) => {
        const existing = prev.find((w) => w.moduleId === moduleId);
        const nextZ = topZ + 1;
        setTopZ(nextZ);
        if (existing) {
          setActiveWindowId(existing.id);
          return prev.map((w) =>
            w.id === existing.id ? { ...w, minimized: false, zIndex: nextZ } : w
          );
        }
        const created: DesktopWindow = {
          id: `win-${moduleId}-${Date.now()}`,
          moduleId,
          title: def.title,
          workspace: def.workspace,
          minimized: false,
          snap: "none",
          zIndex: nextZ,
        };
        setActiveWindowId(created.id);
        return [...prev, created];
      });
    },
    [topZ]
  );

  const handleSelectPersona = (nextId: DemoPersonaId) => {
    setPersonaId(nextId);
    const nextPersona = DEMO_PERSONAS[nextId];
    setActiveWorkspace("General");
    setWindows([
      {
        id: `win-overview-${nextId}`,
        moduleId: "overview",
        title: nextPersona.displayName,
        workspace: "General",
        minimized: false,
        snap: "none",
        zIndex: 10,
      },
    ]);
    setActiveWindowId(`win-overview-${nextId}`);
  };

  const handleFocus = (id: string) => {
    const target = windows.find((w) => w.id === id);
    if (target) setActiveWorkspace(target.workspace);
    setTopZ((z) => {
      const next = z + 1;
      setWindows((prev) =>
        prev.map((w) => (w.id === id ? { ...w, minimized: false, zIndex: next } : w))
      );
      return next;
    });
    setActiveWindowId(id);
  };

  const handleMinimize = (id: string) => {
    setWindows((prev) => prev.map((w) => (w.id === id ? { ...w, minimized: true } : w)));
    if (activeWindowId === id) setActiveWindowId(null);
  };

  const handleToggleMaximize = (id: string) => {
    setWindows((prev) =>
      prev.map((w) =>
        w.id === id ? { ...w, snap: w.snap === "maximized" ? "none" : "maximized" } : w
      )
    );
    handleFocus(id);
  };

  const handleSnap = (id: string, snap: WindowSnap) => {
    setWindows((prev) => prev.map((w) => (w.id === id ? { ...w, snap } : w)));
    handleFocus(id);
  };

  const handleClose = (id: string) => {
    setWindows((prev) => prev.filter((w) => w.id !== id));
    if (activeWindowId === id) setActiveWindowId(null);
  };

  const handleLogout = async () => {
    await logout();
    router.replace("/login");
  };

  if (isMobile) {
    return (
      <MobileShell
        user={user}
        memberships={memberships}
        onSelectInstitution={(id) => void selectInstitution(id)}
        persona={persona}
        onSelectPersona={handleSelectPersona}
        apiProbe={apiProbe}
        onRefreshApi={() => refreshBackendProbe().catch(() => {})}
        onLogout={handleLogout}
      />
    );
  }

  const workspaceWindows = windows.filter((w) => w.workspace === activeWorkspace);
  const effectivePermissions = user?.effective_permissions ?? [];

  return (
    <div className="h-screen w-screen flex flex-col overflow-hidden bg-[var(--campus-canvas)] text-[var(--campus-text)]">
      <SystemBar
        user={user}
        memberships={memberships}
        onSelectInstitution={(id) => void selectInstitution(id)}
        persona={persona}
        onSelectPersona={handleSelectPersona}
        activeWorkspace={activeWorkspace}
        onSelectWorkspace={setActiveWorkspace}
        windows={windows}
        onOpenSearch={() => setSearchOpen(true)}
        onOpenModule={openModule}
        onToggleControlCentre={() => setControlOpen((v) => !v)}
        onLogout={handleLogout}
      />

      <main
        className="relative flex-1 overflow-hidden p-5 pb-20"
        style={{
          background:
            "radial-gradient(circle at 12% 18%, rgba(40,100,232,0.14), transparent 45%), radial-gradient(circle at 86% 82%, rgba(130,100,232,0.12), transparent 45%)",
        }}
        aria-label={`${activeWorkspace} Workspace Desktop`}
      >
        <div className="max-w-4xl space-y-4">
          <div className="p-5 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)]/90 backdrop-blur-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h1 className="text-base font-bold">{persona.displayName}</h1>
                <p className="text-xs text-[var(--campus-muted)] mt-0.5">
                  {user
                    ? `Signed in as ${user.full_name} (${user.email}) · ${
                        user.tenant_name
                          ? `${user.tenant_name} (${user.active_roles.map((r) => r.role_key).join(", ") || "member"})`
                          : user.membership_status === "none_selected"
                            ? "Multiple/active memberships available — select institution"
                            : "No institutional membership assigned"
                      }`
                    : persona.subtitle}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => openModule("access")}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                >
                  <Building2 className="w-3.5 h-3.5 text-[#8264E8]" aria-hidden="true" />
                  <span>Institutions &amp; Access</span>
                </button>
                <button
                  type="button"
                  onClick={() => openModule("account")}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                >
                  <ShieldCheck className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                  <span>Account &amp; Security</span>
                </button>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              {persona.pinnedModules.map((modId) => {
                const mod = getModuleByKey(modId);
                if (!mod || !isModuleVisibleForPermissions(mod, effectivePermissions)) return null;
                return (
                  <button
                    key={modId}
                    type="button"
                    onClick={() => openModule(modId)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                  >
                    <ModuleIcon moduleId={modId} className="w-3.5 h-3.5 text-[#2864E8]" />
                    <span>{mod.shortTitle}</span>
                    <ArrowUpRight className="w-3 h-3 text-[var(--campus-muted)]" aria-hidden="true" />
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {workspaceWindows.map((win, idx) => {
          const modDef = getModuleByKey(win.moduleId);
          return (
            <WindowHost
              key={win.id}
              win={win}
              isActive={win.id === activeWindowId}
              indexOffset={idx}
              onFocus={handleFocus}
              onMinimize={handleMinimize}
              onToggleMaximize={handleToggleMaximize}
              onSnap={handleSnap}
              onClose={handleClose}
            >
              {win.moduleId === "overview" ? (
                <WorkspaceOverviewApp
                  user={user}
                  persona={persona}
                  apiProbe={apiProbe}
                  onRefreshApi={() => refreshBackendProbe().catch(() => {})}
                  onOpenModule={openModule}
                />
              ) : win.moduleId === "access" ? (
                <AccessControlApp />
              ) : win.moduleId === "account" ? (
                <AccountSecurityApp />
              ) : win.moduleId === "academics" ? (
                <AcademicsApp />
              ) : win.moduleId === "admissions" ? (
                <AdmissionsApp />
              ) : win.moduleId === "sis" ? (
                <SisApp />
              ) : win.moduleId === "attendance" ? (
                <AttendanceApp />
              ) : win.moduleId === "examinations" ? (
                <ExaminationsApp />
              ) : win.moduleId === "finance" ? (
                <FinanceApp />
              ) : win.moduleId === "hr" ? (
                <HRApp />
              ) : win.moduleId === "facilities" ? (
                <FacilitiesApp />
              ) : win.moduleId === "placement" ? (
                <PlacementApp />
              ) : win.moduleId === "student_services" ? (
                <StudentServicesApp />
              ) : win.moduleId === "research" ? (
                <ResearchApp />
              ) : win.moduleId === "communications" ? (
                <CommsWorkflowsApp />
              ) : (
                <EmptyState
                  title={modDef?.title ?? win.title}
                  description={`${modDef?.description ?? ""} Full module functionality will be implemented in subsequent CampusOS releases.`}
                />
              )}
            </WindowHost>
          );
        })}
      </main>

      <Dock
        persona={persona}
        effectivePermissions={effectivePermissions}
        windows={windows}
        activeWindowId={activeWindowId}
        onToggleLauncher={() => setLauncherOpen((v) => !v)}
        onOpenModule={openModule}
        onFocusWindow={handleFocus}
      />

      <AppLauncher
        open={launcherOpen}
        persona={persona}
        effectivePermissions={effectivePermissions}
        onClose={() => setLauncherOpen(false)}
        onOpenModule={openModule}
      />

      <UniversalSearch
        open={searchOpen}
        persona={persona}
        effectivePermissions={effectivePermissions}
        onClose={() => setSearchOpen(false)}
        onOpenModule={openModule}
      />

      <ControlCentre
        open={controlOpen}
        onClose={() => setControlOpen(false)}
        onResetWorkspace={() => {
          setActiveWorkspace("General");
          setWindows([
            {
              id: `win-reset-${Date.now()}`,
              moduleId: "overview",
              title: persona.displayName,
              workspace: "General",
              minimized: false,
              snap: "none",
              zIndex: topZ + 1,
            },
          ]);
        }}
      />
    </div>
  );
}
