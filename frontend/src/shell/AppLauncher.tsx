"use client";

import React, { useState } from "react";
import { Search, X } from "lucide-react";
import { AuthUserResponse } from "@/types/api";
import { DemoPersonaConfig, ModuleKey } from "@/types/desktop";
import { getVisibleModules } from "@/apps/registry";
import { ModuleIcon } from "@/shell/Dock";

interface AppLauncherProps {
  open: boolean;
  user?: AuthUserResponse | null;
  persona: DemoPersonaConfig;
  effectivePermissions?: string[];
  onClose: () => void;
  onOpenModule: (moduleId: ModuleKey) => void;
}

export function AppLauncher({
  open,
  user = null,
  persona,
  effectivePermissions,
  onClose,
  onOpenModule,
}: AppLauncherProps) {
  const [query, setQuery] = useState("");
  if (!open) return null;

  const effectiveUser =
    user ??
    (effectivePermissions !== undefined
      ? ({
          effective_permissions: effectivePermissions,
          platform_permissions: [],
        } as unknown as AuthUserResponse)
      : null);

  const visibleModules = getVisibleModules({ user: effectiveUser, persona }).filter(
    (m) =>
      m.title.toLowerCase().includes(query.toLowerCase()) ||
      m.category.toLowerCase().includes(query.toLowerCase())
  );

  return (
    <div
      className="fixed inset-0 z-50 bg-black/45 flex items-center justify-center p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Application Launcher"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[var(--campus-text)] shadow-2xl p-5 max-h-[85vh] overflow-auto"
      >
        <div className="flex items-center justify-between gap-2 mb-4">
          <div>
            <h2 className="text-sm font-bold">CampusOS Application Launcher</h2>
            <p className="text-xs text-[var(--campus-muted)]">
              {user
                ? `Authorized modules for ${user.tenant_name ?? "your CampusOS account"}`
                : `Demonstration module catalog for ${persona.label}`}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Application Launcher"
            className="p-1.5 rounded-lg hover:bg-slate-500/15 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="relative mb-4">
          <Search
            className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[var(--campus-muted)]"
            aria-hidden="true"
          />
          <input
            type="search"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter modules..."
            aria-label="Filter modules"
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-sm"
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {visibleModules.map((mod) => (
            <button
              key={mod.id}
              type="button"
              onClick={() => {
                onOpenModule(mod.id);
                onClose();
              }}
              className="flex items-start gap-3 p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8] text-left cursor-pointer"
            >
              <span className="p-2 rounded-lg bg-[#2864E8]/15 text-[#2864E8] shrink-0">
                <ModuleIcon moduleId={mod.id} className="w-4 h-4" />
              </span>
              <div className="min-w-0">
                <div className="text-xs font-bold flex items-center gap-1.5">
                  <span className="truncate">{mod.title}</span>
                </div>
                <div className="text-[11px] text-[var(--campus-muted)] mt-0.5 line-clamp-2">
                  {mod.description}
                </div>
              </div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
