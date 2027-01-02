"use client";

import React from "react";
import {
  LayoutGrid,
  Compass,
  Building2,
  ShieldCheck,
  UserPlus,
  Users,
  BookOpen,
  CheckSquare,
  Award,
  Wallet,
  Briefcase,
  Building,
  GraduationCap,
  LifeBuoy,
  FlaskConical,
  Megaphone,
} from "lucide-react";
import { AuthUserResponse } from "@/types/api";
import { DemoPersonaConfig, DesktopWindow, ModuleKey } from "@/types/desktop";
import { getModuleByKey, getVisibleModules } from "@/apps/registry";

export function ModuleIcon({
  moduleId,
  className = "w-4 h-4",
}: {
  moduleId: ModuleKey;
  className?: string;
}) {
  switch (moduleId) {
    case "overview":
      return <Compass className={className} aria-hidden="true" />;
    case "access":
      return <Building2 className={className} aria-hidden="true" />;
    case "account":
      return <ShieldCheck className={className} aria-hidden="true" />;
    case "admissions":
      return <UserPlus className={className} aria-hidden="true" />;
    case "sis":
      return <Users className={className} aria-hidden="true" />;
    case "academics":
      return <BookOpen className={className} aria-hidden="true" />;
    case "attendance":
      return <CheckSquare className={className} aria-hidden="true" />;
    case "examinations":
      return <Award className={className} aria-hidden="true" />;
    case "finance":
      return <Wallet className={className} aria-hidden="true" />;
    case "hr":
      return <Briefcase className={className} aria-hidden="true" />;
    case "facilities":
      return <Building className={className} aria-hidden="true" />;
    case "placement":
      return <GraduationCap className={className} aria-hidden="true" />;
    case "student_services":
      return <LifeBuoy className={className} aria-hidden="true" />;
    case "research":
      return <FlaskConical className={className} aria-hidden="true" />;
    case "communications":
      return <Megaphone className={className} aria-hidden="true" />;
  }
}

interface DockProps {
  user?: AuthUserResponse | null;
  persona: DemoPersonaConfig;
  effectivePermissions?: string[];
  windows: DesktopWindow[];
  activeWindowId: string | null;
  onToggleLauncher: () => void;
  onOpenModule: (moduleId: ModuleKey) => void;
  onFocusWindow: (windowId: string) => void;
}

export function Dock({
  user = null,
  persona,
  effectivePermissions,
  windows,
  activeWindowId,
  onToggleLauncher,
  onOpenModule,
  onFocusWindow,
}: DockProps) {
  const effectiveUser =
    user ??
    (effectivePermissions !== undefined
      ? ({
          effective_permissions: effectivePermissions,
          platform_permissions: [],
        } as unknown as AuthUserResponse)
      : null);

  const dockModules = effectiveUser
    ? getVisibleModules({ user: effectiveUser, persona })
    : persona.pinnedModules
        .map((id) => getModuleByKey(id))
        .filter((def): def is NonNullable<typeof def> => Boolean(def));

  return (
    <div className="pointer-events-none fixed bottom-3 inset-x-0 z-30 flex justify-center px-3">
      <nav
        aria-label="Application Dock"
        className="pointer-events-auto flex items-center gap-1.5 px-2.5 py-1.5 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)]/95 shadow-xl backdrop-blur-md max-w-full overflow-x-auto"
      >
        <button
          type="button"
          onClick={onToggleLauncher}
          aria-label="Open Application Launcher"
          className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold text-white shrink-0 cursor-pointer"
          style={{ background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)" }}
        >
          <LayoutGrid className="w-4 h-4" aria-hidden="true" />
          <span className="hidden sm:inline">Launcher</span>
        </button>

        <span className="w-px h-6 bg-[var(--campus-border)] mx-0.5 shrink-0" aria-hidden="true" />

        {dockModules.map((def) => {
          const modId = def.id;
          const matching = windows.filter((w) => w.moduleId === modId);
          const isOpen = matching.length > 0;
          const isFocused = matching.some((w) => w.id === activeWindowId && !w.minimized);

          return (
            <button
              key={modId}
              type="button"
              onClick={() => onOpenModule(modId)}
              aria-label={`Open ${def.title}`}
              className={`flex flex-col items-center justify-center px-2.5 py-1.5 rounded-xl text-xs font-medium shrink-0 cursor-pointer transition-colors ${
                isFocused
                  ? "bg-[#2864E8]/15 text-[#2864E8]"
                  : "hover:bg-slate-500/10 text-[var(--campus-text)]"
              }`}
            >
              <ModuleIcon moduleId={modId} className="w-4 h-4" />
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

        {windows.length > 0 && (
          <>
            <span className="w-px h-6 bg-[var(--campus-border)] mx-0.5 shrink-0" aria-hidden="true" />
            <div className="flex items-center gap-1" aria-label="Open Windows">
              {windows.map((win) => {
                const isActive = win.id === activeWindowId && !win.minimized;
                return (
                  <button
                    key={win.id}
                    type="button"
                    onClick={() => onFocusWindow(win.id)}
                    className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs border shrink-0 max-w-36 cursor-pointer ${
                      isActive
                        ? "bg-[#2864E8] text-white border-[#2864E8]"
                        : "bg-[var(--campus-canvas)] text-[var(--campus-text)] border-[var(--campus-border)]"
                    }`}
                  >
                    <ModuleIcon moduleId={win.moduleId} className="w-3.5 h-3.5 shrink-0" />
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
