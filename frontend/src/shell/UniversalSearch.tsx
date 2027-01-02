"use client";

import React, { useEffect, useState } from "react";
import { Search, X } from "lucide-react";
import { AuthUserResponse } from "@/types/api";
import { DemoPersonaConfig, ModuleKey } from "@/types/desktop";
import { getVisibleModules } from "@/apps/registry";
import { ModuleIcon } from "@/shell/Dock";

interface UniversalSearchProps {
  open: boolean;
  user?: AuthUserResponse | null;
  persona: DemoPersonaConfig;
  effectivePermissions?: string[];
  onClose: () => void;
  onOpenModule: (moduleId: ModuleKey) => void;
}

export function UniversalSearch({
  open,
  user = null,
  persona,
  effectivePermissions,
  onClose,
  onOpenModule,
}: UniversalSearchProps) {
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);

  useEffect(() => {
    setSelectedIndex(0);
  }, [query, open]);

  if (!open) return null;

  const effectiveUser =
    user ??
    (effectivePermissions !== undefined
      ? ({
          effective_permissions: effectivePermissions,
          platform_permissions: [],
        } as unknown as AuthUserResponse)
      : null);

  const matches = getVisibleModules({ user: effectiveUser, persona }).filter(
    (m) =>
      m.title.toLowerCase().includes(query.toLowerCase()) ||
      m.workspace.toLowerCase().includes(query.toLowerCase()) ||
      m.description.toLowerCase().includes(query.toLowerCase())
  );

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex((i) => (matches.length ? (i + 1) % matches.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex((i) => (matches.length ? (i - 1 + matches.length) % matches.length : 0));
    } else if (e.key === "Enter" && matches[selectedIndex]) {
      e.preventDefault();
      onOpenModule(matches[selectedIndex].id);
      onClose();
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/45 flex items-start justify-center pt-16 px-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Universal Search"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        onKeyDown={handleKeyDown}
        className="w-full max-w-xl rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[var(--campus-text)] shadow-2xl overflow-hidden"
      >
        <div className="flex items-center gap-2 px-4 py-3 border-b border-[var(--campus-border)]">
          <Search className="w-4 h-4 text-[#8264E8] shrink-0" aria-hidden="true" />
          <input
            type="search"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search CampusOS modules or workspaces..."
            aria-label="Universal search query"
            className="w-full bg-transparent text-sm focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Universal Search"
            className="p-1 rounded hover:bg-slate-500/15 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <ul className="max-h-72 overflow-auto p-2 space-y-1" role="listbox">
          {matches.length === 0 ? (
            <li className="px-3 py-6 text-center text-xs text-[var(--campus-muted)]">
              {user ? "No matching modules found." : "No matching demonstration modules found."}
            </li>
          ) : (
            matches.map((item, idx) => (
              <li key={item.id} role="option" aria-selected={idx === selectedIndex}>
                <button
                  type="button"
                  onClick={() => {
                    onOpenModule(item.id);
                    onClose();
                  }}
                  className={`w-full flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-left cursor-pointer ${
                    idx === selectedIndex
                      ? "bg-[#2864E8] text-white"
                      : "hover:bg-slate-500/10"
                  }`}
                >
                  <span className="flex items-center gap-2.5 min-w-0">
                    <ModuleIcon moduleId={item.id} className="w-4 h-4 shrink-0" />
                    <span className="min-w-0">
                      <span className="block text-xs font-semibold truncate">{item.title}</span>
                      <span
                        className={`block text-[11px] truncate ${
                          idx === selectedIndex ? "text-blue-100" : "text-[var(--campus-muted)]"
                        }`}
                      >
                        {item.workspace} Workspace
                      </span>
                    </span>
                  </span>
                </button>
              </li>
            ))
          )}
        </ul>
      </div>
    </div>
  );
}
