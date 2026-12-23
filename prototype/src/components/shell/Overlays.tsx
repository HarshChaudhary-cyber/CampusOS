"use client";

import React, { useEffect, useState } from "react";
import {
  Search,
  X,
  Sun,
  Moon,
  Sparkles,
  RotateCcw,
  Columns2,
  Maximize2,
  CheckCheck,
} from "lucide-react";
import {
  AppId,
  NotificationItem,
  PersonaProfile,
  ThemeMode,
} from "@/components/shell/types";
import { APP_CATALOG, SAMPLE_SEARCH_ITEMS } from "@/data/sampleData";
import { AppIcon } from "@/components/shell/Dock";

interface AppLauncherProps {
  open: boolean;
  persona: PersonaProfile;
  recentApps: AppId[];
  theme: ThemeMode;
  onClose: () => void;
  onOpenApp: (appId: AppId) => void;
}

export function AppLauncher({
  open,
  persona,
  recentApps,
  theme,
  onClose,
  onOpenApp,
}: AppLauncherProps) {
  const [query, setQuery] = useState("");
  if (!open) return null;

  const isDark = theme === "dark";
  const permittedApps = APP_CATALOG.filter((app) => app.roles.includes(persona.id));
  const filtered = permittedApps.filter(
    (app) =>
      app.title.toLowerCase().includes(query.toLowerCase()) ||
      app.category.toLowerCase().includes(query.toLowerCase())
  );

  const categories = Array.from(new Set(filtered.map((a) => a.category)));

  return (
    <div
      className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-end sm:items-center justify-center p-3"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Application Launcher"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className={`w-full max-w-2xl rounded-2xl border shadow-2xl p-5 max-h-[85vh] overflow-auto ${
          isDark
            ? "bg-[#10182B] border-white/15 text-white"
            : "bg-white border-slate-200 text-[#10182B]"
        }`}
      >
        <div className="flex items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="text-base font-bold">Application Launcher</h2>
            <p className={`text-xs ${isDark ? "text-slate-400" : "text-slate-500"}`}>
              Permitted sample applications for {persona.label} ({persona.scopeBadge})
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg hover:bg-slate-500/20 cursor-pointer"
            aria-label="Close Application Launcher"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="relative mb-4">
          <Search
            className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"
            aria-hidden="true"
          />
          <input
            type="search"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter applications by name or category..."
            aria-label="Filter applications"
            className={`w-full pl-9 pr-3 py-2 rounded-xl border text-sm ${
              isDark
                ? "bg-[#18233C] border-white/15 text-white placeholder:text-slate-400"
                : "bg-[#F3F5FA] border-slate-200 text-[#10182B]"
            }`}
          />
        </div>

        {recentApps.length > 0 && !query && (
          <div className="mb-4">
            <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-2">
              Recently Used
            </h3>
            <div className="flex flex-wrap gap-2">
              {recentApps
                .filter((id) => permittedApps.some((p) => p.id === id))
                .slice(0, 4)
                .map((id) => {
                  const def = APP_CATALOG.find((a) => a.id === id)!;
                  return (
                    <button
                      key={id}
                      type="button"
                      onClick={() => {
                        onOpenApp(id);
                        onClose();
                      }}
                      className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer ${
                        isDark
                          ? "bg-white/5 border-white/10 hover:bg-[#2864E8]/20"
                          : "bg-[#F3F5FA] border-slate-200 hover:border-[#2864E8]"
                      }`}
                    >
                      <span className="text-[#2864E8]">
                        <AppIcon appId={id} className="w-3.5 h-3.5" />
                      </span>
                      {def.shortTitle}
                    </button>
                  );
                })}
            </div>
          </div>
        )}

        <div className="space-y-4">
          {categories.map((cat) => (
            <div key={cat}>
              <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-2">
                {cat}
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {filtered
                  .filter((a) => a.category === cat)
                  .map((app) => (
                    <button
                      key={app.id}
                      type="button"
                      onClick={() => {
                        onOpenApp(app.id);
                        onClose();
                      }}
                      className={`flex items-start gap-3 p-3 rounded-xl border text-left transition-colors cursor-pointer ${
                        isDark
                          ? "bg-[#162038] border-white/10 hover:border-[#2864E8]"
                          : "bg-[#F3F5FA]/70 border-slate-200 hover:border-[#2864E8] hover:bg-white"
                      }`}
                    >
                      <span className="p-2 rounded-lg bg-[#2864E8]/15 text-[#2864E8] shrink-0">
                        <AppIcon appId={app.id} className="w-4 h-4" />
                      </span>
                      <div className="min-w-0">
                        <div className="text-xs font-semibold">{app.title}</div>
                        <div
                          className={`text-[11px] line-clamp-2 mt-0.5 ${
                            isDark ? "text-slate-400" : "text-slate-600"
                          }`}
                        >
                          {app.description}
                        </div>
                      </div>
                    </button>
                  ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

interface UniversalSearchProps {
  open: boolean;
  persona: PersonaProfile;
  theme: ThemeMode;
  onClose: () => void;
  onOpenApp: (appId: AppId) => void;
}

export function UniversalSearch({
  open,
  persona,
  theme,
  onClose,
  onOpenApp,
}: UniversalSearchProps) {
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);

  useEffect(() => {
    setSelectedIndex(0);
  }, [query, open]);

  if (!open) return null;

  const isDark = theme === "dark";
  const permittedApps = APP_CATALOG.filter((app) => app.roles.includes(persona.id));

  const results = [
    ...permittedApps
      .filter(
        (a) =>
          a.title.toLowerCase().includes(query.toLowerCase()) ||
          a.description.toLowerCase().includes(query.toLowerCase())
      )
      .map((a) => ({
        id: `app-${a.id}`,
        label: `Open App: ${a.title}`,
        sub: `${a.category} · ${a.defaultWorkspace} Workspace`,
        targetApp: a.id,
      })),
    ...SAMPLE_SEARCH_ITEMS.filter(
      (s) =>
        permittedApps.some((a) => a.id === s.targetApp) &&
        (s.label.toLowerCase().includes(query.toLowerCase()) ||
          s.sub.toLowerCase().includes(query.toLowerCase()))
    ),
  ].slice(0, 8);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex((prev) => (results.length ? (prev + 1) % results.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex((prev) =>
        results.length ? (prev - 1 + results.length) % results.length : 0
      );
    } else if (e.key === "Enter" && results[selectedIndex]) {
      e.preventDefault();
      onOpenApp(results[selectedIndex].targetApp);
      onClose();
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-start justify-center pt-16 px-3"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Universal Search"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        onKeyDown={handleKeyDown}
        className={`w-full max-w-xl rounded-2xl border shadow-2xl overflow-hidden ${
          isDark
            ? "bg-[#10182B] border-white/15 text-white"
            : "bg-white border-slate-200 text-[#10182B]"
        }`}
      >
        <div
          className={`flex items-center gap-2 px-4 py-3 border-b ${
            isDark ? "border-white/10" : "border-slate-200"
          }`}
        >
          <Search className="w-4 h-4 text-[#8264E8] shrink-0" aria-hidden="true" />
          <input
            type="search"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search CampusOS apps, sample students, courses, or actions..."
            aria-label="Universal search query"
            className="w-full bg-transparent text-sm focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-500/20 cursor-pointer"
            aria-label="Close Universal Search"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <ul className="max-h-80 overflow-auto divide-y divide-slate-200/10 p-2" role="listbox">
          {results.length === 0 ? (
            <li className="px-3 py-6 text-center text-xs text-slate-400">
              No matching permitted sample items found.
            </li>
          ) : (
            results.map((item, idx) => (
              <li key={item.id} role="option" aria-selected={idx === selectedIndex}>
                <button
                  type="button"
                  onClick={() => {
                    onOpenApp(item.targetApp);
                    onClose();
                  }}
                  className={`w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded-xl text-left cursor-pointer ${
                    idx === selectedIndex
                      ? "bg-[#2864E8] text-white"
                      : isDark
                      ? "hover:bg-white/10 text-slate-200"
                      : "hover:bg-[#F3F5FA] text-[#10182B]"
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <AppIcon appId={item.targetApp} className="w-4 h-4 shrink-0" />
                    <div className="min-w-0">
                      <div className="text-xs font-semibold truncate">{item.label}</div>
                      <div
                        className={`text-[11px] truncate ${
                          idx === selectedIndex ? "text-blue-100" : "text-slate-400"
                        }`}
                      >
                        {item.sub}
                      </div>
                    </div>
                  </div>
                  <span className="text-[10px] opacity-80 shrink-0">Enter</span>
                </button>
              </li>
            ))
          )}
        </ul>
      </div>
    </div>
  );
}

interface NotificationCentreProps {
  open: boolean;
  notifications: NotificationItem[];
  theme: ThemeMode;
  onClose: () => void;
  onMarkAllRead: () => void;
  onOpenTargetApp: (appId: AppId, notificationId: string) => void;
}

export function NotificationCentre({
  open,
  notifications,
  theme,
  onClose,
  onMarkAllRead,
  onOpenTargetApp,
}: NotificationCentreProps) {
  if (!open) return null;
  const isDark = theme === "dark";

  return (
    <div
      className="fixed inset-0 z-50 bg-black/35 flex justify-end"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Notification Centre"
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className={`w-full max-w-sm h-full border-l shadow-2xl flex flex-col ${
          isDark
            ? "bg-[#10182B] border-white/15 text-white"
            : "bg-white border-slate-200 text-[#10182B]"
        }`}
      >
        <div
          className={`p-4 border-b flex items-center justify-between ${
            isDark ? "border-white/10" : "border-slate-200"
          }`}
        >
          <div>
            <h2 className="text-sm font-bold">Notification Centre</h2>
            <p className="text-[11px] text-slate-400">Scoped sample institutional alerts</p>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={onMarkAllRead}
              className="px-2 py-1 rounded-lg text-[11px] font-medium text-[#2864E8] hover:bg-[#2864E8]/10 flex items-center gap-1 cursor-pointer"
            >
              <CheckCheck className="w-3.5 h-3.5" aria-hidden="true" />
              Mark read
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg hover:bg-slate-500/20 cursor-pointer"
              aria-label="Close Notification Centre"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-auto p-3 space-y-2.5">
          {notifications.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onOpenTargetApp(item.targetApp, item.id);
                onClose();
              }}
              className={`w-full text-left p-3 rounded-xl border transition-colors cursor-pointer ${
                item.unread
                  ? isDark
                    ? "bg-[#182645] border-[#2864E8]/60"
                    : "bg-[#F3F5FA] border-[#2864E8]/40"
                  : isDark
                  ? "bg-white/5 border-white/10"
                  : "bg-white border-slate-200"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] font-semibold uppercase tracking-wide text-[#8264E8]">
                  {item.category}
                </span>
                <span className="text-[10px] text-slate-400">{item.time}</span>
              </div>
              <div className="text-xs font-semibold mt-1 flex items-center gap-1.5">
                {item.unread && (
                  <span className="w-2 h-2 rounded-full bg-[#2864E8] shrink-0" aria-hidden="true" />
                )}
                <span>{item.title}</span>
              </div>
              <p className={`text-[11px] mt-1 ${isDark ? "text-slate-300" : "text-slate-600"}`}>
                {item.detail}
              </p>
            </button>
          ))}
        </div>
      </aside>
    </div>
  );
}

interface ControlCentreProps {
  open: boolean;
  theme: ThemeMode;
  reducedMotion: boolean;
  autoMaximize: boolean;
  onClose: () => void;
  onToggleTheme: () => void;
  onToggleReducedMotion: () => void;
  onToggleAutoMaximize: () => void;
  onTriggerSplitDemo: () => void;
  onResetLayout: () => void;
}

export function ControlCentre({
  open,
  theme,
  reducedMotion,
  autoMaximize,
  onClose,
  onToggleTheme,
  onToggleReducedMotion,
  onToggleAutoMaximize,
  onTriggerSplitDemo,
  onResetLayout,
}: ControlCentreProps) {
  if (!open) return null;
  const isDark = theme === "dark";

  return (
    <div
      className="fixed inset-0 z-50 bg-black/20 flex justify-end items-start pt-12 pr-3"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Control Centre"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className={`w-80 rounded-2xl border shadow-2xl p-4 space-y-3 ${
          isDark
            ? "bg-[#10182B] border-white/15 text-white"
            : "bg-white border-slate-200 text-[#10182B]"
        }`}
      >
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold">Control Centre</h2>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-500/20 cursor-pointer"
            aria-label="Close Control Centre"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <button
          type="button"
          onClick={onToggleTheme}
          className={`w-full flex items-center justify-between p-3 rounded-xl border cursor-pointer ${
            isDark ? "bg-white/5 border-white/10" : "bg-[#F3F5FA] border-slate-200"
          }`}
        >
          <span className="flex items-center gap-2 text-xs font-medium">
            {isDark ? <Moon className="w-4 h-4 text-[#8264E8]" /> : <Sun className="w-4 h-4 text-[#2864E8]" />}
            Appearance
          </span>
          <span className="text-xs font-semibold text-[#2864E8]">
            {isDark ? "Dark (Midnight Navy)" : "Light (Soft Surface)"}
          </span>
        </button>

        <button
          type="button"
          onClick={onToggleReducedMotion}
          aria-pressed={reducedMotion}
          className={`w-full flex items-center justify-between p-3 rounded-xl border cursor-pointer ${
            isDark ? "bg-white/5 border-white/10" : "bg-[#F3F5FA] border-slate-200"
          }`}
        >
          <span className="flex items-center gap-2 text-xs font-medium">
            <Sparkles className="w-4 h-4 text-[#8264E8]" />
            Reduced Motion
          </span>
          <span className="text-xs font-semibold">
            {reducedMotion ? "On" : "Off"}
          </span>
        </button>

        <button
          type="button"
          onClick={onToggleAutoMaximize}
          aria-pressed={autoMaximize}
          className={`w-full flex items-center justify-between p-3 rounded-xl border cursor-pointer ${
            isDark ? "bg-white/5 border-white/10" : "bg-[#F3F5FA] border-slate-200"
          }`}
        >
          <span className="flex items-center gap-2 text-xs font-medium">
            <Maximize2 className="w-4 h-4 text-[#2864E8]" />
            Auto-Maximize New Apps
          </span>
          <span className="text-xs font-semibold">
            {autoMaximize ? "On" : "Off"}
          </span>
        </button>

        <div className="pt-1 flex gap-2">
          <button
            type="button"
            onClick={() => {
              onTriggerSplitDemo();
              onClose();
            }}
            className="flex-1 flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold text-white bg-[#2864E8] hover:bg-[#1f53c7] cursor-pointer"
          >
            <Columns2 className="w-3.5 h-3.5" aria-hidden="true" />
            Two-Pane Split
          </button>
          <button
            type="button"
            onClick={() => {
              onResetLayout();
              onClose();
            }}
            className={`flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border cursor-pointer ${
              isDark ? "border-white/15 hover:bg-white/10" : "border-slate-200 hover:bg-slate-100"
            }`}
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset
          </button>
        </div>
      </div>
    </div>
  );
}
