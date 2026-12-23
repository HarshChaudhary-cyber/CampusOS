"use client";

import React from "react";
import {
  LayoutGrid,
  Calendar,
  CheckSquare,
  Users,
  Megaphone,
  BookOpen,
  UserPlus,
  Award,
  Wallet,
  BarChart3,
  FolderTree,
} from "lucide-react";
import { AppId, PersonaProfile, ThemeMode, WindowInstance } from "@/components/shell/types";
import { APP_CATALOG } from "@/data/sampleData";

export function AppIcon({ appId, className = "w-4 h-4" }: { appId: AppId; className?: string }) {
  switch (appId) {
    case "timetable":
      return <Calendar className={className} aria-hidden="true" />;
    case "attendance":
      return <CheckSquare className={className} aria-hidden="true" />;
    case "roster":
      return <Users className={className} aria-hidden="true" />;
    case "notices":
      return <Megaphone className={className} aria-hidden="true" />;
    case "academics":
      return <BookOpen className={className} aria-hidden="true" />;
    case "admissions_sis":
      return <UserPlus className={className} aria-hidden="true" />;
    case "examinations":
      return <Award className={className} aria-hidden="true" />;
    case "finance":
      return <Wallet className={className} aria-hidden="true" />;
    case "reports":
      return <BarChart3 className={className} aria-hidden="true" />;
    case "explorer":
      return <FolderTree className={className} aria-hidden="true" />;
  }
}

interface DockProps {
  persona: PersonaProfile;
  windows: WindowInstance[];
  activeWindowId: string | null;
  theme: ThemeMode;
  onToggleLauncher: () => void;
  onOpenApp: (appId: AppId) => void;
  onFocusOrRestoreWindow: (windowId: string) => void;
}

export function Dock({
  persona,
  windows,
  activeWindowId,
  theme,
  onToggleLauncher,
  onOpenApp,
  onFocusOrRestoreWindow,
}: DockProps) {
  const isDark = theme === "dark";

  return (
    <div className="pointer-events-none fixed bottom-3 inset-x-0 z-30 flex justify-center px-3">
      <nav
        aria-label="Application Dock"
        className={`pointer-events-auto flex items-center gap-1.5 px-2.5 py-1.5 rounded-2xl border shadow-xl backdrop-blur-md max-w-full overflow-x-auto ${
          isDark
            ? "bg-[#10182B]/90 border-white/15 text-white"
            : "bg-white/90 border-slate-200 text-[#10182B]"
        }`}
      >
        {/* App Launcher Button */}
        <button
          type="button"
          onClick={onToggleLauncher}
          className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl text-xs font-semibold text-white shrink-0 cursor-pointer transition-transform active:scale-95"
          style={{
            background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)",
          }}
          aria-label="Open Application Launcher"
        >
          <LayoutGrid className="w-4 h-4" aria-hidden="true" />
          <span className="hidden sm:inline">Apps</span>
        </button>

        <span
          className={`w-px h-6 mx-0.5 shrink-0 ${isDark ? "bg-white/15" : "bg-slate-200"}`}
          aria-hidden="true"
        />

        {/* Pinned Role Apps */}
        {persona.pinnedDockApps.map((appId) => {
          const def = APP_CATALOG.find((a) => a.id === appId);
          if (!def) return null;
          const matchingWindows = windows.filter((w) => w.appId === appId);
          const isOpen = matchingWindows.length > 0;
          const isFocused = matchingWindows.some((w) => w.id === activeWindowId && !w.minimized);

          return (
            <button
              key={appId}
              type="button"
              onClick={() => onOpenApp(appId)}
              title={`${def.title} (${def.defaultWorkspace})`}
              aria-label={`Open ${def.title}`}
              className={`relative flex flex-col items-center justify-center px-2.5 py-1.5 rounded-xl text-xs font-medium transition-colors shrink-0 cursor-pointer ${
                isFocused
                  ? "bg-[#2864E8]/15 text-[#2864E8] dark:text-blue-300"
                  : isDark
                  ? "hover:bg-white/10 text-slate-200"
                  : "hover:bg-slate-100 text-[#10182B]"
              }`}
            >
              <AppIcon appId={appId} className="w-4 h-4" />
              <span className="text-[10px] mt-0.5 leading-none">{def.shortTitle}</span>
              {isOpen && (
                <span
                  className={`mt-0.5 w-1.5 h-1.5 rounded-full ${
                    isFocused ? "bg-[#2864E8]" : "bg-[#8264E8]"
                  }`}
                  aria-hidden="true"
                />
              )}
            </button>
          );
        })}

        {/* Open / Minimized Window Task Pills */}
        {windows.length > 0 && (
          <>
            <span
              className={`w-px h-6 mx-0.5 shrink-0 ${isDark ? "bg-white/15" : "bg-slate-200"}`}
              aria-hidden="true"
            />
            <div className="flex items-center gap-1" aria-label="Open Windows">
              {windows.map((win) => {
                const isActive = win.id === activeWindowId && !win.minimized;
                return (
                  <button
                    key={win.id}
                    type="button"
                    onClick={() => onFocusOrRestoreWindow(win.id)}
                    className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs border transition-colors shrink-0 max-w-36 cursor-pointer ${
                      isActive
                        ? "bg-[#2864E8] text-white border-[#2864E8]"
                        : win.minimized
                        ? isDark
                          ? "bg-white/5 text-slate-400 border-white/10"
                          : "bg-slate-100 text-slate-500 border-slate-200"
                        : isDark
                        ? "bg-white/10 text-slate-200 border-white/15"
                        : "bg-white text-[#10182B] border-slate-200"
                    }`}
                    title={`${win.title} (${win.workspace})${win.minimized ? " — Minimized" : ""}`}
                  >
                    <AppIcon appId={win.appId} className="w-3.5 h-3.5 shrink-0" />
                    <span className="truncate">{win.title}</span>
                  </button>
                );
              })}
            </div>
          </>
        )}
      </nav>
    </div>
  );
}
