"use client";

import React from "react";
import {
  Search,
  SlidersHorizontal,
  Layers,
  ShieldCheck,
  Building2,
  LogOut,
} from "lucide-react";
import { AuthUserResponse, UserMembershipSummary } from "@/types/api";
import {
  DemoPersonaConfig,
  DemoPersonaId,
  DesktopWindow,
  ModuleKey,
  WorkspaceId,
} from "@/types/desktop";
import { DEMO_PERSONAS, WORKSPACES } from "@/lib/demo-workspaces";

interface SystemBarProps {
  user: AuthUserResponse | null;
  memberships: UserMembershipSummary[];
  onSelectInstitution: (membershipId: string) => void;
  persona: DemoPersonaConfig;
  onSelectPersona: (id: DemoPersonaId) => void;
  activeWorkspace: WorkspaceId;
  onSelectWorkspace: (ws: WorkspaceId) => void;
  windows: DesktopWindow[];
  onOpenSearch: () => void;
  onOpenModule: (moduleId: ModuleKey) => void;
  onToggleControlCentre: () => void;
  onLogout: () => void;
}

export function SystemBar({
  user,
  memberships,
  onSelectInstitution,
  persona,
  onSelectPersona,
  activeWorkspace,
  onSelectWorkspace,
  windows,
  onOpenSearch,
  onOpenModule,
  onToggleControlCentre,
  onLogout,
}: SystemBarProps) {
  return (
    <header
      className="h-11 px-3 bg-[#10182B] text-white border-b border-white/10 flex items-center justify-between gap-2 select-none shrink-0 z-40"
      aria-label="CampusOS System Bar"
    >
      <div className="flex items-center gap-3 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <span
            className="w-6 h-6 rounded-md flex items-center justify-center font-bold text-xs text-white"
            style={{ background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)" }}
            aria-hidden="true"
          >
            C
          </span>
          <span className="font-semibold text-xs tracking-wide">CampusOS</span>
          {user && (
            <button
              type="button"
              onClick={() => onOpenModule("account")}
              title={`${user.email} · Institutional membership: ${user.membership_status}`}
              aria-label={`Current signed-in user ${user.full_name}`}
              className="hidden sm:inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-200 border border-emerald-400/30 hover:bg-emerald-500/30 cursor-pointer max-w-36 truncate"
            >
              <ShieldCheck className="w-3 h-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{user.full_name}</span>
            </button>
          )}
          {user && (
            <button
              type="button"
              onClick={() => onOpenModule("access")}
              aria-label="Current institutional context and role"
              className="hidden md:inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded bg-[#2864E8]/25 text-blue-100 border border-blue-400/30 hover:bg-[#2864E8]/40 cursor-pointer max-w-52 truncate"
            >
              <Building2 className="w-3 h-3 shrink-0" aria-hidden="true" />
              <span className="truncate">
                {user.tenant_name
                  ? `${user.tenant_name} · ${user.active_roles[0]?.role_key ?? "member"}`
                  : user.membership_status === "none_selected"
                    ? "Select Institution"
                    : "No Institution"}
              </span>
            </button>
          )}
        </div>

        <nav
          aria-label="Workspaces"
          className="hidden lg:flex items-center gap-1 bg-white/5 p-0.5 rounded-lg"
        >
          <Layers className="w-3.5 h-3.5 text-slate-300 ml-1.5 mr-0.5" aria-hidden="true" />
          {WORKSPACES.map((ws) => {
            const count = windows.filter((w) => w.workspace === ws.id).length;
            const isActive = activeWorkspace === ws.id;
            return (
              <button
                key={ws.id}
                type="button"
                onClick={() => onSelectWorkspace(ws.id)}
                aria-current={isActive ? "page" : undefined}
                title={ws.description}
                className={`px-2.5 py-1 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer transition-colors ${
                  isActive
                    ? "bg-[#2864E8] text-white"
                    : "text-slate-300 hover:text-white hover:bg-white/10"
                }`}
              >
                <span>{ws.id}</span>
                {count > 0 && (
                  <span className="text-[10px] px-1.5 rounded-full bg-white/20 text-white">
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="lg:hidden">
          <label htmlFor="prod-workspace-select" className="sr-only">
            Active Workspace
          </label>
          <select
            id="prod-workspace-select"
            value={activeWorkspace}
            onChange={(e) => onSelectWorkspace(e.target.value as WorkspaceId)}
            className="bg-white/10 text-white text-xs rounded-md px-2 py-1 border border-white/15"
          >
            {WORKSPACES.map((ws) => (
              <option key={ws.id} value={ws.id} className="bg-[#10182B]">
                {ws.id}
              </option>
            ))}
          </select>
        </div>
      </div>

      <button
        type="button"
        onClick={onOpenSearch}
        aria-label="Open Universal Search (Ctrl+K)"
        className="flex items-center justify-between gap-2 px-3 py-1 rounded-lg bg-white/10 hover:bg-white/15 text-slate-200 text-xs w-48 sm:w-64 cursor-pointer"
      >
        <span className="flex items-center gap-2 truncate">
          <Search className="w-3.5 h-3.5 text-[#8264E8] shrink-0" aria-hidden="true" />
          <span className="truncate">Search modules & routes...</span>
        </span>
        <kbd className="hidden sm:inline text-[10px] px-1.5 py-0.5 rounded bg-black/30 text-slate-300 border border-white/10">
          Ctrl+K
        </kbd>
      </button>

      <div className="flex items-center gap-2 shrink-0">
        {memberships.length > 0 && (
          <>
            <label htmlFor="prod-institution-select" className="sr-only">
              Select Active Institution
            </label>
            <select
              id="prod-institution-select"
              value={user?.active_membership_id ?? ""}
              onChange={(e) => {
                if (e.target.value) onSelectInstitution(e.target.value);
              }}
              aria-label="Select Active Institution"
              className="hidden xl:block bg-white/10 text-white text-xs rounded-lg px-2 py-1 border border-white/15 cursor-pointer max-w-40"
            >
              <option value="" className="bg-[#10182B]">
                Select institution...
              </option>
              {memberships
                .filter((m) => m.status === "active")
                .map((m) => (
                  <option key={m.membership_id} value={m.membership_id} className="bg-[#10182B]">
                    {m.tenant_name}
                  </option>
                ))}
            </select>
          </>
        )}

        {!user && (
          <>
            <label htmlFor="prod-persona-select" className="sr-only">
              Select Demonstration Workspace Layout
            </label>
            <select
              id="prod-persona-select"
              value={persona.id}
              onChange={(e) => onSelectPersona(e.target.value as DemoPersonaId)}
              aria-label="Select Demonstration Workspace Layout"
              className="bg-white/10 text-white text-xs rounded-lg px-2 py-1 border border-white/15 cursor-pointer"
            >
              {(Object.keys(DEMO_PERSONAS) as DemoPersonaId[]).map((pid) => (
                <option key={pid} value={pid} className="bg-[#10182B]">
                  {DEMO_PERSONAS[pid].label}
                </option>
              ))}
            </select>
          </>
        )}

        <button
          type="button"
          onClick={onToggleControlCentre}
          aria-label="Open Control Centre"
          className="p-1.5 rounded-lg hover:bg-white/10 text-slate-200 hover:text-white cursor-pointer"
        >
          <SlidersHorizontal className="w-4 h-4" aria-hidden="true" />
        </button>

        <button
          type="button"
          onClick={onLogout}
          aria-label="Sign Out"
          title="Sign out of current CampusOS session"
          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white/10 hover:bg-rose-500/25 text-slate-100 text-xs font-medium cursor-pointer"
        >
          <LogOut className="w-3.5 h-3.5" aria-hidden="true" />
          <span className="hidden md:inline">Sign Out</span>
        </button>
      </div>
    </header>
  );
}
