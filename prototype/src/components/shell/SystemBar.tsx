"use client";

import React from "react";
import {
  Bell,
  Search,
  SlidersHorizontal,
  UserCheck,
  Layers,
} from "lucide-react";
import {
  PersonaId,
  PersonaProfile,
  ThemeMode,
  WindowInstance,
  WorkspaceId,
} from "@/components/shell/types";
import { PERSONAS, WORKSPACES } from "@/data/sampleData";

interface SystemBarProps {
  persona: PersonaProfile;
  onSelectPersona: (id: PersonaId) => void;
  activeWorkspace: WorkspaceId;
  onSelectWorkspace: (ws: WorkspaceId) => void;
  windows: WindowInstance[];
  unreadCount: number;
  theme: ThemeMode;
  onOpenSearch: () => void;
  onToggleNotifications: () => void;
  onToggleControlCentre: () => void;
}

export function SystemBar({
  persona,
  onSelectPersona,
  activeWorkspace,
  onSelectWorkspace,
  windows,
  unreadCount,
  theme,
  onOpenSearch,
  onToggleNotifications,
  onToggleControlCentre,
}: SystemBarProps) {
  const isDark = theme === "dark";

  return (
    <header
      className={`h-11 px-3 flex items-center justify-between gap-2 border-b select-none z-40 shrink-0 ${
        isDark
          ? "bg-[#10182B]/95 border-white/10 text-white"
          : "bg-[#10182B] border-[#1E2A45] text-white"
      }`}
      aria-label="CampusOS System Bar"
    >
      {/* Left: Brand Identity + Workspace Switcher */}
      <div className="flex items-center gap-3 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <span
            className="w-6 h-6 rounded-md flex items-center justify-center font-bold text-xs text-white"
            style={{
              background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)",
            }}
            aria-hidden="true"
          >
            C
          </span>
          <div className="leading-tight hidden sm:block">
            <span className="font-semibold text-xs tracking-wide">CampusOS</span>
            <span className="ml-2 text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-slate-200">
              Prototype · Sample Data
            </span>
          </div>
        </div>

        <nav
          aria-label="Workspaces"
          className="hidden lg:flex items-center gap-1 bg-white/5 p-0.5 rounded-lg"
        >
          <Layers className="w-3.5 h-3.5 text-slate-300 ml-1.5 mr-0.5" aria-hidden="true" />
          {WORKSPACES.map((ws) => {
            const count = windows.filter((w) => w.workspace === ws.id).length;
            const active = activeWorkspace === ws.id;
            return (
              <button
                key={ws.id}
                type="button"
                onClick={() => onSelectWorkspace(ws.id)}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors flex items-center gap-1.5 cursor-pointer ${
                  active
                    ? "bg-[#2864E8] text-white shadow-sm"
                    : "text-slate-300 hover:text-white hover:bg-white/10"
                }`}
                aria-current={active ? "page" : undefined}
                title={ws.summary}
              >
                <span>{ws.id}</span>
                {count > 0 && (
                  <span
                    className={`text-[10px] px-1.5 rounded-full ${
                      active ? "bg-white/20 text-white" : "bg-white/10 text-slate-300"
                    }`}
                  >
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Compact Workspace dropdown for smaller laptops/tablets */}
        <div className="lg:hidden">
          <label htmlFor="ws-select" className="sr-only">
            Active Workspace
          </label>
          <select
            id="ws-select"
            value={activeWorkspace}
            onChange={(e) => onSelectWorkspace(e.target.value as WorkspaceId)}
            className="bg-white/10 text-white text-xs rounded-md px-2 py-1 border border-white/15"
          >
            {WORKSPACES.map((ws) => (
              <option key={ws.id} value={ws.id} className="bg-[#10182B] text-white">
                Workspace: {ws.id}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Center: Universal Search trigger */}
      <button
        type="button"
        onClick={onOpenSearch}
        className="flex items-center gap-2 px-3 py-1 rounded-lg bg-white/10 hover:bg-white/15 text-slate-200 text-xs transition-colors max-w-xs w-full sm:w-64 justify-between cursor-pointer"
        aria-label="Open Universal Search (Ctrl+K)"
      >
        <span className="flex items-center gap-2 truncate">
          <Search className="w-3.5 h-3.5 text-[#8264E8] shrink-0" aria-hidden="true" />
          <span className="truncate">Search apps, students, actions...</span>
        </span>
        <kbd className="hidden sm:inline-block text-[10px] px-1.5 py-0.5 rounded bg-black/30 text-slate-300 border border-white/10">
          Ctrl+K
        </kbd>
      </button>

      {/* Right: Persona Switcher + Notifications + Control Centre */}
      <div className="flex items-center gap-1.5 shrink-0">
        <div className="flex items-center gap-1 bg-white/10 rounded-lg px-1.5 py-0.5">
          <UserCheck className="w-3.5 h-3.5 text-emerald-400 hidden sm:block" aria-hidden="true" />
          <label htmlFor="persona-select" className="sr-only">
            Switch Sample Persona
          </label>
          <select
            id="persona-select"
            value={persona.id}
            onChange={(e) => onSelectPersona(e.target.value as PersonaId)}
            className="bg-transparent text-white text-xs font-medium py-0.5 pr-1 cursor-pointer focus:outline-none"
            aria-label="Switch Sample Persona"
          >
            {(Object.keys(PERSONAS) as PersonaId[]).map((pid) => (
              <option key={pid} value={pid} className="bg-[#10182B] text-white">
                {PERSONAS[pid].label}: {PERSONAS[pid].name}
              </option>
            ))}
          </select>
        </div>

        <button
          type="button"
          onClick={onToggleNotifications}
          className="relative p-1.5 rounded-lg hover:bg-white/10 text-slate-200 hover:text-white transition-colors cursor-pointer"
          aria-label={`Open Notification Centre (${unreadCount} unread)`}
        >
          <Bell className="w-4 h-4" aria-hidden="true" />
          {unreadCount > 0 && (
            <span className="absolute -top-0.5 -right-0.5 min-w-4 h-4 px-1 rounded-full bg-[#2864E8] text-[10px] font-bold flex items-center justify-center text-white">
              {unreadCount}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={onToggleControlCentre}
          className="p-1.5 rounded-lg hover:bg-white/10 text-slate-200 hover:text-white transition-colors cursor-pointer"
          aria-label="Open Control Centre"
        >
          <SlidersHorizontal className="w-4 h-4" aria-hidden="true" />
        </button>
      </div>
    </header>
  );
}
