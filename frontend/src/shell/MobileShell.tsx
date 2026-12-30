"use client";

import React, { useState } from "react";
import { Home, LayoutGrid, Search, Sun, Moon, ArrowLeft, LogOut } from "lucide-react";
import { ApiProbeState, AuthUserResponse, UserMembershipSummary } from "@/types/api";
import { DemoPersonaConfig, DemoPersonaId, ModuleKey } from "@/types/desktop";
import { DEMO_PERSONAS } from "@/lib/demo-workspaces";
import {
  MODULE_REGISTRY,
  getModuleByKey,
  isModuleVisibleForPermissions,
} from "@/apps/registry";
import { useCampusTheme } from "@/components/ui/ThemeProvider";
import { ModuleIcon } from "@/shell/Dock";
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

interface MobileShellProps {
  user: AuthUserResponse | null;
  memberships: UserMembershipSummary[];
  onSelectInstitution: (membershipId: string) => void;
  persona: DemoPersonaConfig;
  onSelectPersona: (id: DemoPersonaId) => void;
  apiProbe: ApiProbeState;
  onRefreshApi: () => void;
  onLogout: () => void;
}

type MobileTab = "home" | "modules" | "search";

export function MobileShell({
  user,
  memberships,
  onSelectInstitution,
  persona,
  onSelectPersona,
  apiProbe,
  onRefreshApi,
  onLogout,
}: MobileShellProps) {
  const { resolvedTheme, toggleLightDark } = useCampusTheme();
  const [tab, setTab] = useState<MobileTab>("home");
  const [activeModule, setActiveModule] = useState<ModuleKey | null>(null);
  const [query, setQuery] = useState("");

  const effectivePerms = user?.effective_permissions ?? [];
  const visibleModules = MODULE_REGISTRY.filter(
    (m) =>
      m.demoVisibleTo.includes(persona.id) &&
      isModuleVisibleForPermissions(m, effectivePerms)
  );

  const selectedModDef = activeModule ? getModuleByKey(activeModule) : undefined;

  return (
    <div className="min-h-screen flex flex-col bg-[var(--campus-canvas)] text-[var(--campus-text)]">
      <header className="h-12 px-3 bg-[#10182B] text-white flex items-center justify-between gap-2 shrink-0 border-b border-white/10">
        {activeModule ? (
          <button
            type="button"
            onClick={() => setActiveModule(null)}
            className="flex items-center gap-1.5 text-xs font-semibold text-blue-300 cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
            Back
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <span
              className="w-6 h-6 rounded-md flex items-center justify-center font-bold text-xs text-white"
              style={{ background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)" }}
              aria-hidden="true"
            >
              C
            </span>
            <span className="text-xs font-bold">CampusOS Mobile</span>
          </div>
        )}

        <div className="flex items-center gap-2">
          <label htmlFor="mobile-demo-persona" className="sr-only">
            Select Demonstration Workspace
          </label>
          <select
            id="mobile-demo-persona"
            value={persona.id}
            onChange={(e) => {
              setActiveModule(null);
              onSelectPersona(e.target.value as DemoPersonaId);
            }}
            className="bg-white/10 text-white text-[11px] rounded-lg px-2 py-1 border border-white/15"
          >
            {(Object.keys(DEMO_PERSONAS) as DemoPersonaId[]).map((pid) => (
              <option key={pid} value={pid} className="bg-[#10182B]">
                {DEMO_PERSONAS[pid].label}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={toggleLightDark}
            aria-label="Toggle Light or Dark Theme"
            className="p-1.5 rounded-lg bg-white/10 cursor-pointer"
          >
            {resolvedTheme === "dark" ? (
              <Sun className="w-4 h-4" aria-hidden="true" />
            ) : (
              <Moon className="w-4 h-4" aria-hidden="true" />
            )}
          </button>
          <button
            type="button"
            onClick={onLogout}
            aria-label="Sign Out"
            className="p-1.5 rounded-lg bg-white/10 cursor-pointer"
          >
            <LogOut className="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
      </header>

      <main className="flex-1 overflow-auto p-3 pb-20">
        {activeModule === "overview" || (!activeModule && tab === "home") ? (
          <div className="space-y-3">
            <div className="p-4 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
              <h1 className="text-sm font-bold">{persona.displayName}</h1>
              <p className="text-xs text-[var(--campus-muted)] mt-0.5">
                {user
                  ? `Signed in as ${user.full_name} (${user.email}) · ${
                      user.tenant_name
                        ? `${user.tenant_name} (${user.active_roles[0]?.role_key ?? "member"})`
                        : "No active institution selected"
                    }`
                  : persona.subtitle}
              </p>
              {memberships.length > 0 && (
                <div className="pt-1">
                  <label htmlFor="mobile-institution-select" className="sr-only">
                    Select Active Institution
                  </label>
                  <select
                    id="mobile-institution-select"
                    value={user?.active_membership_id ?? ""}
                    onChange={(e) => {
                      if (e.target.value) onSelectInstitution(e.target.value);
                    }}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">Select active institution...</option>
                    {memberships
                      .filter((m) => m.status === "active")
                      .map((m) => (
                        <option key={m.membership_id} value={m.membership_id}>
                          {m.tenant_name}
                        </option>
                      ))}
                  </select>
                </div>
              )}
            </div>
            <div className="p-4 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <WorkspaceOverviewApp
                user={user}
                persona={persona}
                apiProbe={apiProbe}
                onRefreshApi={onRefreshApi}
                onOpenModule={(m) => setActiveModule(m)}
              />
            </div>
          </div>
        ) : activeModule === "access" ? (
          <AccessControlApp />
        ) : activeModule === "account" ? (
          <AccountSecurityApp />
        ) : activeModule === "academics" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Academic Management (M3)"}
            </h1>
            <AcademicsApp />
          </div>
        ) : activeModule === "admissions" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Admissions & Enrollment (M1)"}
            </h1>
            <AdmissionsApp />
          </div>
        ) : activeModule === "sis" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Student Information System (M2)"}
            </h1>
            <SisApp />
          </div>
        ) : activeModule === "attendance" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Attendance Management"}
            </h1>
            <AttendanceApp />
          </div>
        ) : activeModule === "examinations" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Examinations & Results"}
            </h1>
            <ExaminationsApp />
          </div>
        ) : activeModule === "finance" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Finance & Fees Management"}
            </h1>
            <FinanceApp />
          </div>
        ) : activeModule === "hr" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Faculty & HR Management"}
            </h1>
            <HRApp />
          </div>
        ) : activeModule === "facilities" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Campus Facilities & Maintenance"}
            </h1>
            <FacilitiesApp />
          </div>
        ) : activeModule === "placement" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Placement & Career Management"}
            </h1>
            <PlacementApp />
          </div>
        ) : activeModule === "student_services" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Student Services & Support"}
            </h1>
            <StudentServicesApp />
          </div>
        ) : activeModule === "research" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Research & Institutional Development"}
            </h1>
            <ResearchApp />
          </div>
        ) : activeModule === "communications" ? (
          <div className="space-y-3">
            <h1 className="text-sm font-bold">
              {selectedModDef?.title ?? "Communication, Workflows & Analytics"}
            </h1>
            <CommsWorkflowsApp />
          </div>
        ) : activeModule && selectedModDef ? (
          <EmptyState
            title={selectedModDef.title}
            description={`${selectedModDef.description} This module route is scaffolded for upcoming CampusOS implementation milestones.`}
          />
        ) : tab === "modules" ? (
          <div className="space-y-2">
            <h1 className="text-sm font-bold">Module Foundation Catalog</h1>
            {visibleModules.map((mod) => (
              <button
                key={mod.id}
                type="button"
                onClick={() => setActiveModule(mod.id)}
                className="w-full p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex items-center gap-3 text-left cursor-pointer"
              >
                <span className="p-2 rounded-lg bg-[#2864E8]/15 text-[#2864E8]">
                  <ModuleIcon moduleId={mod.id} className="w-4 h-4" />
                </span>
                <div>
                  <div className="text-xs font-bold">{mod.title}</div>
                  <div className="text-[11px] text-[var(--campus-muted)]">{mod.workspace}</div>
                </div>
              </button>
            ))}
          </div>
        ) : (
          <div className="space-y-3">
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search modules..."
              aria-label="Search modules on mobile"
              className="w-full px-3 py-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-sm"
            />
            <div className="space-y-2">
              {visibleModules
                .filter((m) => m.title.toLowerCase().includes(query.toLowerCase()))
                .map((mod) => (
                  <button
                    key={mod.id}
                    type="button"
                    onClick={() => setActiveModule(mod.id)}
                    className="w-full p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-left text-xs font-semibold flex items-center gap-2 cursor-pointer"
                  >
                    <ModuleIcon moduleId={mod.id} className="w-4 h-4 text-[#2864E8]" />
                    {mod.title}
                  </button>
                ))}
            </div>
          </div>
        )}
      </main>

      <nav
        aria-label="Mobile Navigation"
        className="fixed bottom-0 inset-x-0 h-14 border-t border-[var(--campus-border)] bg-[var(--campus-surface)] grid grid-cols-3"
      >
        {[
          { id: "home" as MobileTab, label: "Home", icon: Home },
          { id: "modules" as MobileTab, label: "Modules", icon: LayoutGrid },
          { id: "search" as MobileTab, label: "Search", icon: Search },
        ].map((item) => {
          const Icon = item.icon;
          const active = tab === item.id && !activeModule;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setActiveModule(null);
                setTab(item.id);
              }}
              className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium cursor-pointer ${
                active ? "text-[#2864E8]" : "text-[var(--campus-muted)]"
              }`}
            >
              <Icon className="w-4 h-4" aria-hidden="true" />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
