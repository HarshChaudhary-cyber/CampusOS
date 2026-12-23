"use client";

import React, { useState } from "react";
import {
  Home,
  LayoutGrid,
  Search,
  Bell,
  Sun,
  Moon,
  ArrowLeft,
} from "lucide-react";
import {
  AppId,
  NotificationItem,
  PersonaId,
  PersonaProfile,
  ThemeMode,
} from "@/components/shell/types";
import { APP_CATALOG, PERSONAS } from "@/data/sampleData";
import { AppIcon } from "@/components/shell/Dock";
import { PrototypeAppContent } from "@/components/apps/PrototypeApps";

interface MobileShellProps {
  persona: PersonaProfile;
  onSelectPersona: (id: PersonaId) => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  notifications: NotificationItem[];
  onMarkAllRead: () => void;
}

type MobileTab = "home" | "apps" | "search" | "alerts";

export function MobileShell({
  persona,
  onSelectPersona,
  theme,
  onToggleTheme,
  notifications,
  onMarkAllRead,
}: MobileShellProps) {
  const [tab, setTab] = useState<MobileTab>("home");
  const [activeApp, setActiveApp] = useState<AppId | null>(null);
  const [searchQuery, setSearchQuery] = useState("");

  const isDark = theme === "dark";
  const permittedApps = APP_CATALOG.filter((a) => a.roles.includes(persona.id));
  const unreadCount = notifications.filter((n) => n.unread).length;

  const openMobileApp = (appId: AppId) => {
    setActiveApp(appId);
  };

  return (
    <div
      className={`min-h-screen flex flex-col ${
        isDark ? "bg-[#10182B] text-white" : "bg-[#F3F5FA] text-[#10182B]"
      }`}
    >
      {/* Focused Mobile Top Bar */}
      <header className="h-12 px-3 bg-[#10182B] text-white flex items-center justify-between gap-2 shrink-0 border-b border-white/10">
        {activeApp ? (
          <button
            type="button"
            onClick={() => setActiveApp(null)}
            className="flex items-center gap-1.5 text-xs font-semibold text-blue-300 cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" /> Back
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <span
              className="w-6 h-6 rounded-md flex items-center justify-center font-bold text-xs text-white"
              style={{ background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)" }}
            >
              C
            </span>
            <span className="text-xs font-bold">CampusOS Mobile</span>
          </div>
        )}

        <div className="flex items-center gap-2">
          <label htmlFor="mobile-persona" className="sr-only">
            Switch Sample Persona
          </label>
          <select
            id="mobile-persona"
            value={persona.id}
            onChange={(e) => {
              setActiveApp(null);
              onSelectPersona(e.target.value as PersonaId);
            }}
            className="bg-white/10 text-white text-[11px] rounded-lg px-2 py-1 border border-white/15"
          >
            {(Object.keys(PERSONAS) as PersonaId[]).map((pid) => (
              <option key={pid} value={pid} className="bg-[#10182B]">
                {PERSONAS[pid].label}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={onToggleTheme}
            className="p-1.5 rounded-lg bg-white/10 cursor-pointer"
            aria-label="Toggle Light or Dark Theme"
          >
            {isDark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>
        </div>
      </header>

      {/* Single-Pane Mobile Main Content (No Floating Windows) */}
      <main className="flex-1 overflow-auto p-3 pb-20">
        {activeApp ? (
          <div
            className={`p-4 rounded-2xl border ${
              isDark ? "bg-[#162038] border-white/10" : "bg-white border-slate-200"
            }`}
          >
            <PrototypeAppContent
              appId={activeApp}
              personaId={persona.id}
              theme={theme}
              onOpenApp={openMobileApp}
            />
          </div>
        ) : tab === "home" ? (
          <div className="space-y-3">
            <div
              className="p-4 rounded-2xl text-white"
              style={{ background: "linear-gradient(135deg, #10182B 0%, #2864E8 100%)" }}
            >
              <div className="text-[11px] uppercase tracking-wider text-blue-200">
                Sample Prototype · {persona.label}
              </div>
              <div className="text-base font-bold mt-0.5">{persona.name}</div>
              <div className="text-xs text-slate-200">{persona.roleTitle}</div>
            </div>

            <div className="text-xs font-bold uppercase tracking-wider text-slate-400 pt-1">
              Quick Actions
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              {persona.shortcutApps.map((appId) => {
                const def = APP_CATALOG.find((a) => a.id === appId);
                if (!def) return null;
                return (
                  <button
                    key={appId}
                    type="button"
                    onClick={() => openMobileApp(appId)}
                    className={`p-3.5 rounded-2xl border text-left flex flex-col gap-2 cursor-pointer ${
                      isDark ? "bg-[#162038] border-white/10" : "bg-white border-slate-200"
                    }`}
                  >
                    <span className="w-8 h-8 rounded-xl bg-[#2864E8]/15 text-[#2864E8] flex items-center justify-center">
                      <AppIcon appId={appId} className="w-4 h-4" />
                    </span>
                    <span className="text-xs font-bold">{def.shortTitle}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : tab === "apps" ? (
          <div className="space-y-2.5">
            <h1 className="text-sm font-bold">Permitted Applications</h1>
            {permittedApps.map((app) => (
              <button
                key={app.id}
                type="button"
                onClick={() => openMobileApp(app.id)}
                className={`w-full p-3 rounded-xl border flex items-center gap-3 text-left cursor-pointer ${
                  isDark ? "bg-[#162038] border-white/10" : "bg-white border-slate-200"
                }`}
              >
                <span className="p-2 rounded-lg bg-[#2864E8]/15 text-[#2864E8]">
                  <AppIcon appId={app.id} className="w-4 h-4" />
                </span>
                <div>
                  <div className="text-xs font-bold">{app.title}</div>
                  <div className="text-[11px] text-slate-400">{app.category}</div>
                </div>
              </button>
            ))}
          </div>
        ) : tab === "search" ? (
          <div className="space-y-3">
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search permitted apps..."
              aria-label="Search permitted mobile apps"
              className={`w-full px-3 py-2.5 rounded-xl border text-sm ${
                isDark ? "bg-[#162038] border-white/15" : "bg-white border-slate-200"
              }`}
            />
            <div className="space-y-2">
              {permittedApps
                .filter((a) => a.title.toLowerCase().includes(searchQuery.toLowerCase()))
                .map((app) => (
                  <button
                    key={app.id}
                    type="button"
                    onClick={() => openMobileApp(app.id)}
                    className={`w-full p-3 rounded-xl border text-left text-xs font-semibold flex items-center gap-2 cursor-pointer ${
                      isDark ? "bg-[#162038] border-white/10" : "bg-white border-slate-200"
                    }`}
                  >
                    <AppIcon appId={app.id} className="w-4 h-4 text-[#2864E8]" />
                    {app.title}
                  </button>
                ))}
            </div>
          </div>
        ) : (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <h1 className="text-sm font-bold">Notifications</h1>
              <button
                type="button"
                onClick={onMarkAllRead}
                className="text-xs font-semibold text-[#2864E8]"
              >
                Mark all read
              </button>
            </div>
            {notifications.map((n) => (
              <button
                key={n.id}
                type="button"
                onClick={() => openMobileApp(n.targetApp)}
                className={`w-full p-3 rounded-xl border text-left cursor-pointer ${
                  isDark ? "bg-[#162038] border-white/10" : "bg-white border-slate-200"
                }`}
              >
                <div className="text-xs font-bold">{n.title}</div>
                <div className="text-[11px] text-slate-400 mt-1">{n.detail}</div>
              </button>
            ))}
          </div>
        )}
      </main>

      {/* Bottom Mobile Navigation */}
      <nav
        aria-label="Mobile Navigation"
        className={`fixed bottom-0 inset-x-0 h-14 border-t grid grid-cols-4 ${
          isDark
            ? "bg-[#10182B] border-white/15 text-slate-300"
            : "bg-white border-slate-200 text-slate-600"
        }`}
      >
        {[
          { id: "home" as MobileTab, label: "Home", icon: Home },
          { id: "apps" as MobileTab, label: "Apps", icon: LayoutGrid },
          { id: "search" as MobileTab, label: "Search", icon: Search },
          { id: "alerts" as MobileTab, label: `Alerts${unreadCount ? ` (${unreadCount})` : ""}`, icon: Bell },
        ].map((item) => {
          const Icon = item.icon;
          const active = tab === item.id && !activeApp;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setActiveApp(null);
                setTab(item.id);
              }}
              className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium cursor-pointer ${
                active ? "text-[#2864E8]" : ""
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
