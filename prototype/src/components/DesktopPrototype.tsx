"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Columns2, Clock, Sparkles, ArrowUpRight } from "lucide-react";
import {
  AppId,
  NotificationItem,
  PersonaId,
  SnapMode,
  ThemeMode,
  WindowInstance,
  WorkspaceId,
} from "@/components/shell/types";
import {
  APP_CATALOG,
  PERSONAS,
  SAMPLE_NOTIFICATIONS,
  WORKSPACES,
} from "@/data/sampleData";
import { SystemBar } from "@/components/shell/SystemBar";
import { AppIcon, Dock } from "@/components/shell/Dock";
import { WindowFrame } from "@/components/shell/WindowFrame";
import {
  AppLauncher,
  ControlCentre,
  NotificationCentre,
  UniversalSearch,
} from "@/components/shell/Overlays";
import { PrototypeAppContent } from "@/components/apps/PrototypeApps";
import { MobileShell } from "@/components/shell/MobileShell";

function createInitialWindow(
  appId: AppId,
  zIndex: number,
  offsetIndex: number,
  autoMaximize: boolean
): WindowInstance {
  const def = APP_CATALOG.find((a) => a.id === appId)!;
  return {
    id: `${appId}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    appId,
    title: def.title,
    workspace: def.defaultWorkspace,
    minimized: false,
    snap: autoMaximize ? "maximized" : "none",
    zIndex,
    position: {
      x: 48 + (offsetIndex % 4) * 34,
      y: 28 + (offsetIndex % 4) * 28,
    },
    size: def.defaultSize,
  };
}

export function DesktopPrototype() {
  const [personaId, setPersonaId] = useState<PersonaId>("student");
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceId>("General");
  const [theme, setTheme] = useState<ThemeMode>("light");
  const [reducedMotion, setReducedMotion] = useState(false);
  const [autoMaximize, setAutoMaximize] = useState(false);
  const [isMobile, setIsMobile] = useState(false);

  const [windows, setWindows] = useState<WindowInstance[]>([]);
  const [activeWindowId, setActiveWindowId] = useState<string | null>(null);
  const [topZ, setTopZ] = useState(10);
  const [recentApps, setRecentApps] = useState<AppId[]>(["timetable", "attendance"]);

  const [launcherOpen, setLauncherOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [controlOpen, setControlOpen] = useState(false);

  const [notifications, setNotifications] = useState<NotificationItem[]>(
    SAMPLE_NOTIFICATIONS
  );

  const persona = PERSONAS[personaId];
  const visibleNotifications = notifications.filter((n) => n.roles.includes(personaId));
  const unreadCount = visibleNotifications.filter((n) => n.unread).length;

  useEffect(() => {
    const checkViewport = () => setIsMobile(window.innerWidth < 768);
    checkViewport();
    window.addEventListener("resize", checkViewport);
    return () => window.removeEventListener("resize", checkViewport);
  }, []);

  // Safe web keyboard shortcuts: Ctrl/Cmd+K for Universal Search, Escape to close overlays
  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setLauncherOpen(false);
        setNotificationsOpen(false);
        setControlOpen(false);
        setSearchOpen((prev) => !prev);
      } else if (e.key === "Escape") {
        setSearchOpen(false);
        setLauncherOpen(false);
        setNotificationsOpen(false);
        setControlOpen(false);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, []);

  const openApp = useCallback(
    (appId: AppId) => {
      const def = APP_CATALOG.find((a) => a.id === appId);
      if (!def || !def.roles.includes(personaId)) return;

      setActiveWorkspace(def.defaultWorkspace);
      setRecentApps((prev) => [appId, ...prev.filter((id) => id !== appId)].slice(0, 5));

      setWindows((prev) => {
        const existing = prev.find((w) => w.appId === appId);
        const nextZ = topZ + 1;
        setTopZ(nextZ);

        if (existing) {
          setActiveWindowId(existing.id);
          return prev.map((w) =>
            w.id === existing.id ? { ...w, minimized: false, zIndex: nextZ } : w
          );
        }

        const win = createInitialWindow(appId, nextZ, prev.length, autoMaximize);
        setActiveWindowId(win.id);
        return [...prev, win];
      });
    },
    [personaId, topZ, autoMaximize]
  );

  const triggerSplitPair = useCallback(
    (leftAppId: AppId, rightAppId: AppId) => {
      const leftDef = APP_CATALOG.find((a) => a.id === leftAppId);
      const rightDef = APP_CATALOG.find((a) => a.id === rightAppId);
      if (!leftDef || !rightDef) return;
      const ws = leftDef.defaultWorkspace;
      setActiveWorkspace(ws);

      const leftWin: WindowInstance = {
        ...createInitialWindow(leftAppId, topZ + 1, 0, false),
        workspace: ws,
        snap: "left",
      };
      const rightWin: WindowInstance = {
        ...createInitialWindow(rightAppId, topZ + 2, 1, false),
        workspace: ws,
        snap: "right",
      };

      setTopZ((z) => z + 2);
      setWindows((prev) => [
        ...prev.filter((w) => w.appId !== leftAppId && w.appId !== rightAppId),
        leftWin,
        rightWin,
      ]);
      setActiveWindowId(rightWin.id);
    },
    [topZ]
  );

  const handleSelectPersona = (nextPersona: PersonaId) => {
    setPersonaId(nextPersona);
    setActiveWorkspace(PERSONAS[nextPersona].defaultWorkspace);
    setWindows([]);
    setActiveWindowId(null);
    setLauncherOpen(false);
    setSearchOpen(false);
  };

  const handleFocus = (id: string) => {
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
        w.id === id
          ? { ...w, snap: w.snap === "maximized" ? "none" : "maximized" }
          : w
      )
    );
    handleFocus(id);
  };

  const handleSnap = (id: string, snap: SnapMode) => {
    setWindows((prev) => prev.map((w) => (w.id === id ? { ...w, snap } : w)));
    handleFocus(id);
  };

  const handleClose = (id: string) => {
    setWindows((prev) => prev.filter((w) => w.id !== id));
    if (activeWindowId === id) setActiveWindowId(null);
  };

  const handleMove = (id: string, x: number, y: number) => {
    setWindows((prev) =>
      prev.map((w) => (w.id === id ? { ...w, position: { x, y } } : w))
    );
  };

  const handleMarkAllRead = () => {
    setNotifications((prev) => prev.map((n) => ({ ...n, unread: false })));
  };

  const defaultSplitPair: [AppId, AppId] =
    personaId === "student"
      ? ["timetable", "attendance"]
      : personaId === "faculty"
      ? ["roster", "attendance"]
      : ["academics", "admissions_sis"];

  if (isMobile) {
    return (
      <div className={reducedMotion ? "reduce-motion" : ""}>
        <MobileShell
          persona={persona}
          onSelectPersona={handleSelectPersona}
          theme={theme}
          onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
          notifications={visibleNotifications}
          onMarkAllRead={handleMarkAllRead}
        />
      </div>
    );
  }

  const isDark = theme === "dark";
  const workspaceWindows = windows.filter((w) => w.workspace === activeWorkspace);

  return (
    <div
      className={`h-screen w-screen flex flex-col overflow-hidden ${
        reducedMotion ? "reduce-motion" : ""
      } ${isDark ? "dark bg-[#10182B] text-white" : "bg-[#F3F5FA] text-[#10182B]"}`}
    >
      <SystemBar
        persona={persona}
        onSelectPersona={handleSelectPersona}
        activeWorkspace={activeWorkspace}
        onSelectWorkspace={setActiveWorkspace}
        windows={windows}
        unreadCount={unreadCount}
        theme={theme}
        onOpenSearch={() => setSearchOpen(true)}
        onToggleNotifications={() => {
          setControlOpen(false);
          setNotificationsOpen((v) => !v);
        }}
        onToggleControlCentre={() => {
          setNotificationsOpen(false);
          setControlOpen((v) => !v);
        }}
      />

      {/* Desktop Canvas with distinct CampusOS radial background */}
      <main
        className="relative flex-1 overflow-hidden p-5 pb-20"
        style={{
          background: isDark
            ? "radial-gradient(circle at 15% 20%, rgba(40,100,232,0.22), transparent 45%), radial-gradient(circle at 85% 80%, rgba(130,100,232,0.18), transparent 45%), #10182B"
            : "radial-gradient(circle at 15% 20%, rgba(40,100,232,0.12), transparent 45%), radial-gradient(circle at 85% 80%, rgba(130,100,232,0.10), transparent 45%), #F3F5FA",
        }}
        aria-label={`${activeWorkspace} Workspace Desktop`}
      >
        {/* Top-Left Desktop Shortcuts & Quick-Action Widgets */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 max-w-6xl">
          {/* Desktop Shortcuts Column */}
          <section
            aria-label="Desktop Shortcuts"
            className="lg:col-span-4 grid grid-cols-2 gap-3 content-start"
          >
            {persona.shortcutApps.map((appId) => {
              const def = APP_CATALOG.find((a) => a.id === appId);
              if (!def) return null;
              return (
                <button
                  key={appId}
                  type="button"
                  onClick={() => openApp(appId)}
                  className={`p-3.5 rounded-2xl border text-left transition-colors cursor-pointer group ${
                    isDark
                      ? "bg-[#162038]/85 border-white/10 hover:border-[#2864E8]"
                      : "bg-white/90 border-slate-200 hover:border-[#2864E8] shadow-xs"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="p-2 rounded-xl bg-[#2864E8]/15 text-[#2864E8]">
                      <AppIcon appId={appId} className="w-4 h-4" />
                    </span>
                    <ArrowUpRight className="w-3.5 h-3.5 text-slate-400 group-hover:text-[#2864E8]" />
                  </div>
                  <div className="text-xs font-bold mt-2.5">{def.shortTitle}</div>
                  <div
                    className={`text-[11px] truncate ${
                      isDark ? "text-slate-400" : "text-slate-500"
                    }`}
                  >
                    {def.defaultWorkspace}
                  </div>
                </button>
              );
            })}
          </section>

          {/* Persona Quick-Action Summary Widget */}
          <section
            aria-label="Persona Quick Overview Widget"
            className={`lg:col-span-8 p-5 rounded-2xl border backdrop-blur-sm ${
              isDark
                ? "bg-[#162038]/85 border-white/10"
                : "bg-white/90 border-slate-200 shadow-xs"
            }`}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-[#8264E8]/15 text-[#8264E8]">
                    {persona.label} Desktop · {activeWorkspace} Workspace
                  </span>
                  <span
                    className={`text-[11px] ${isDark ? "text-slate-400" : "text-slate-500"}`}
                  >
                    {persona.scopeBadge}
                  </span>
                </div>
                <h1 className="text-lg font-bold mt-1.5">
                  Welcome, {persona.name}
                </h1>
                <p className={`text-xs ${isDark ? "text-slate-300" : "text-slate-600"}`}>
                  {persona.roleTitle} · Sample University Environment (UI/UX Prototype)
                </p>
              </div>

              <button
                type="button"
                onClick={() => triggerSplitPair(defaultSplitPair[0], defaultSplitPair[1])}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#2864E8] hover:bg-[#1f53c7] text-white text-xs font-semibold cursor-pointer"
              >
                <Columns2 className="w-3.5 h-3.5" aria-hidden="true" />
                Open Two-Pane Split
              </button>
            </div>

            {/* Role-Specific Fast Actions (Zero Window Friction) */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mt-4">
              {personaId === "student" && (
                <>
                  <button
                    type="button"
                    onClick={() => openApp("timetable")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400 flex items-center gap-1">
                      <Clock className="w-3 h-3" /> Next Class
                    </div>
                    <div className="text-xs font-bold mt-1">CS303 · 10:15 AM</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">View Timetable →</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => openApp("attendance")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Attendance Status</div>
                    <div className="text-xs font-bold mt-1 text-emerald-500">83.3% Overall</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">View Courses →</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => openApp("notices")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Latest Circular</div>
                    <div className="text-xs font-bold mt-1 truncate">ABC / APAAR Check</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Read Notices →</div>
                  </button>
                </>
              )}

              {personaId === "faculty" && (
                <>
                  <button
                    type="button"
                    onClick={() => openApp("timetable")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Today&apos;s Classes</div>
                    <div className="text-xs font-bold mt-1">CS301 & CS305L</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Open Schedule →</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => openApp("roster")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Class Roster</div>
                    <div className="text-xs font-bold mt-1">CS301 Section A</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Inspect Roster →</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => openApp("attendance")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Quick Action</div>
                    <div className="text-xs font-bold mt-1">Mark Attendance</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Open Marker →</div>
                  </button>
                </>
              )}

              {personaId === "admin" && (
                <>
                  <button
                    type="button"
                    onClick={() => openApp("academics")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Academic Core</div>
                    <div className="text-xs font-bold mt-1">18 Programs · 0 Clashes</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Manage Academics →</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => openApp("admissions_sis")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Admissions & SIS</div>
                    <div className="text-xs font-bold mt-1">Intake Promotion Queue</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Open Queue →</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => openApp("reports")}
                    className={`p-3 rounded-xl border text-left cursor-pointer hover:border-[#2864E8] ${
                      isDark ? "bg-[#10182B]/70 border-white/10" : "bg-[#F3F5FA] border-slate-200"
                    }`}
                  >
                    <div className="text-[11px] text-slate-400">Governance & BI</div>
                    <div className="text-xs font-bold mt-1">Statutory & Audit Logs</div>
                    <div className="text-[11px] text-[#2864E8] mt-0.5">Open Reports →</div>
                  </button>
                </>
              )}
            </div>

            {/* Workspace Preview Strip */}
            <div className="mt-4 pt-3 border-t border-slate-500/15 flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span className="flex items-center gap-1.5 text-slate-400">
                <Sparkles className="w-3.5 h-3.5 text-[#8264E8]" />
                Workspaces:{" "}
                {WORKSPACES.map((ws) => (
                  <button
                    key={ws.id}
                    type="button"
                    onClick={() => setActiveWorkspace(ws.id)}
                    className={`px-2 py-0.5 rounded cursor-pointer ${
                      activeWorkspace === ws.id
                        ? "bg-[#2864E8]/15 text-[#2864E8] font-semibold"
                        : "hover:underline"
                    }`}
                  >
                    {ws.id}
                  </button>
                ))}
              </span>
              <span className="text-slate-400">
                {workspaceWindows.length} open window(s) in {activeWorkspace}
              </span>
            </div>
          </section>
        </div>

        {/* Active Workspace Windows */}
        {workspaceWindows.map((win) => (
          <WindowFrame
            key={win.id}
            win={win}
            isActive={win.id === activeWindowId}
            theme={theme}
            onFocus={handleFocus}
            onMinimize={handleMinimize}
            onToggleMaximize={handleToggleMaximize}
            onSnap={handleSnap}
            onClose={handleClose}
            onMove={handleMove}
          >
            <PrototypeAppContent
              appId={win.appId}
              personaId={personaId}
              theme={theme}
              onOpenApp={openApp}
              onTriggerSplit={triggerSplitPair}
            />
          </WindowFrame>
        ))}
      </main>

      <Dock
        persona={persona}
        windows={windows}
        activeWindowId={activeWindowId}
        theme={theme}
        onToggleLauncher={() => setLauncherOpen((v) => !v)}
        onOpenApp={openApp}
        onFocusOrRestoreWindow={(winId) => {
          const target = windows.find((w) => w.id === winId);
          if (target) setActiveWorkspace(target.workspace);
          handleFocus(winId);
        }}
      />

      <AppLauncher
        open={launcherOpen}
        persona={persona}
        recentApps={recentApps}
        theme={theme}
        onClose={() => setLauncherOpen(false)}
        onOpenApp={openApp}
      />

      <UniversalSearch
        open={searchOpen}
        persona={persona}
        theme={theme}
        onClose={() => setSearchOpen(false)}
        onOpenApp={openApp}
      />

      <NotificationCentre
        open={notificationsOpen}
        notifications={visibleNotifications}
        theme={theme}
        onClose={() => setNotificationsOpen(false)}
        onMarkAllRead={handleMarkAllRead}
        onOpenTargetApp={(appId, nid) => {
          setNotifications((prev) =>
            prev.map((n) => (n.id === nid ? { ...n, unread: false } : n))
          );
          openApp(appId);
        }}
      />

      <ControlCentre
        open={controlOpen}
        theme={theme}
        reducedMotion={reducedMotion}
        autoMaximize={autoMaximize}
        onClose={() => setControlOpen(false)}
        onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
        onToggleReducedMotion={() => setReducedMotion((r) => !r)}
        onToggleAutoMaximize={() => setAutoMaximize((m) => !m)}
        onTriggerSplitDemo={() => triggerSplitPair(defaultSplitPair[0], defaultSplitPair[1])}
        onResetLayout={() => {
          setWindows([]);
          setActiveWindowId(null);
          setActiveWorkspace(persona.defaultWorkspace);
        }}
      />
    </div>
  );
}
