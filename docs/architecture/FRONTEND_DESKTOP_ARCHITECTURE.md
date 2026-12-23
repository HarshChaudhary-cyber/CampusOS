# CampusOS — Frontend & Desktop Environment Architecture

> **Status**: Architecture Validation (`CAMPUSOS-002`) — Specification only; prototype validation required before committing full windowing complexity.

---

## 1. Core Architectural Separation: Desktop Shell vs. Business Apps

CampusOS strictly decouples the **Desktop Operating Shell** (`src/shell/`) from **Business Domain Micro-Apps** (`src/apps/`):

```
frontend/src/
├── shell/                          # Pure OS-style presentation & window orchestration
│   ├── DesktopEnvironment.tsx      # Wallpaper, shortcut grid, desktop widgets
│   ├── SystemBar.tsx               # Crest, Workspace switcher, Search trigger, Bell, Control, Profile
│   ├── Dock.tsx                    # Pinned favorites + open/minimized window taskbar
│   ├── AppLauncher.tsx             # Categorized app catalog + recent apps
│   ├── WindowManager.tsx           # Z-index stack, drag, resize, minimize, maximize, snap
│   ├── WorkspaceRouter.tsx         # General / Academics / Examinations / Finance / Reports
│   ├── CampusExplorer.tsx          # Hierarchical authorized record & document browser
│   ├── UniversalSearch.tsx         # Cmd/Ctrl+K command palette -> /api/v1/search
│   ├── NotificationCentre.tsx      # Slide-over alert drawer + deep-link launcher
│   ├── ControlCentre.tsx           # Light/Dark/Auto theme, a11y toggles, layout reset
│   ├── MobileShell.tsx             # Focused single-pane mobile UI (< 768px)
│   └── store/desktopStore.ts       # Zustand client state (windows, workspaces, prefs)
├── apps/                           # Dynamically imported (next/dynamic) business modules
│   ├── registry.ts                 # AppManifest catalog (id, icon, defaultWorkspace, requiredCapabilityHint)
│   ├── admissions/
│   ├── sis/
│   ├── academics/
│   ├── attendance/
│   ├── examinations/
│   ├── finance/
│   └── communications/
└── lib/
    ├── api/                        # OpenAPI-generated TypeScript client + TanStack Query hooks
    └── auth/                       # Session hydration (/api/v1/auth/me)
```

---

## 2. How Business Apps Open & Interact Inside the Desktop Shell

1. **Manifest Registration (`AppManifest`)**: Each business app declares `appId`, `title`, `category`, `defaultWorkspace`, `minSize`, `defaultSize`, `supportsMultiInstance` (e.g., comparing two `StudentProfile` windows side-by-side), and a `lazyComponent`.
2. **Typed Desktop Intents (`openApp(appId, params?)`)**:
   - Clicking a Notification (*"Attendance correction pending for CS301"*), selecting a Universal Search result (*"Student CS26014"*), or clicking *"Open Fee Ledger"* inside SIS invokes `desktopStore.openWindow({ appId: 'finance.ledger', params: { studentId }, workspace: 'Finance' })`.
   - Business apps **never** manipulate DOM overlays or global window coordinates directly—they receive `windowId` and `initialParams` props and call `useWindowActions()` (`setTitle`, `markDirty`, `closeSelf`, `openIntent`).
3. **Code-Splitting & Memory Guardrails**:
   - Apps load lazily via `next/dynamic` only when launched.
   - To prevent browser memory bloat, the Window Manager enforces a soft cap (e.g., max 8 open windows; opening a 9th prompts or auto-suspends the oldest background window while preserving form state in memory/query cache).
   - Dirty-form protection warns before closing a window with unsaved marks or edits.

---

## 3. Security Invariant: Shell Is Never an Authorization Boundary

- On login, `/api/v1/auth/me` returns the user's `permitted_apps` hints so the App Launcher, Dock, and Universal Search display only relevant apps.
- **Zero Trust in Frontend Hints**:
  - Even if a user manually invokes `openWindow('exams.publisher')` via browser DevTools, the app receives `403 Forbidden` from `/api/v1/examinations/...` on every query and mutation.
  - Window management (`desktopStore`) holds zero authorization decisions; all record visibility, department scoping, and state transitions are enforced exclusively by the backend API.

---

## 4. Avoiding Unnecessary Complexity & Supporting Mobile Users

A desktop-window UI can hinder quick daily tasks if implemented dogmatically. CampusOS prevents friction through three explicit rules:

1. **One-Click Desktop Widgets & Quick Actions**:
   - Faculty see a *"Next Class: CS301 — Mark Attendance"* widget directly on the Desktop and Mobile Home, opening immediately into an actionable roster without manually hunting through menus or positioning windows.
   - Users can toggle **"Auto-Maximize Apps"** in Control Centre so CampusOS behaves like a sleek tabbed/workspace web app on smaller 13-inch laptops.
2. **Focus-First Mobile Shell (`< 768px`)**:
   - Floating/draggable/resizable windows are **completely disabled** on mobile viewports.
   - `MobileShell.tsx` renders a bottom navigation bar (`Home`, `Apps`, `Search`, `Alerts`) and full-screen, swipe-friendly views optimized for students checking timetables/fees/results and faculty marking attendance in classrooms.
3. **Accessibility & Keyboard Navigation**:
   - Window title bars, close/min/max controls, Dock icons, and Launcher items are semantic `<button>` elements with `aria-label` and visible focus rings (`#2864E8`).
   - Safe keyboard shortcuts (`Ctrl/Cmd+K` for Universal Search, `Esc` to close top modal/palette, `F6` / `Alt+Tab` alternative in-shell switcher button) without hijacking browser native `Ctrl+W` or `Ctrl+T`.
   - Control Centre supports **Reduced Motion** (`prefers-reduced-motion`) and WCAG 2.1 AA contrast across `#10182B` dark and `#F3F5FA`/`#FFFFFF` light surfaces.

---

## 5. Practical Prototype-Validation Plan (Before Full Windowing Build)

Before writing complex drag/resize/snap code in `M1`:

| Step | Activity | Participants | Success / Pivot Criterion |
| :--- | :--- | :--- | :--- |
| **1. Low-Fi Interactive Prototype** | Build clickable Figma / static Next.js shell mock covering: (a) Registrar comparing Student Profile + Fee Ledger side-by-side, (b) Faculty marking attendance in < 30s, (c) Student checking timetable/results on mobile. | 2 Registrars, 3 Faculty, 2 Finance Officers, 3 Students (from discovery cohort) | >= 80% complete core tasks without assistance; Faculty mark attendance in <= 3 clicks. |
| **2. Windowing Friction Audit** | Measure whether participants actually use drag/snap or prefer **maximized workspace tabs**. | Same cohort | If > 70% prefer maximized workspaces over free-floating windows, ship **Auto-Maximized + 2-Pane Split Snap** in MVP and defer freeform resize/overlap to Phase 2. |
| **3. Accessibility Pre-Check** | Keyboard-only navigation & screen-reader dry run on shell prototype. | Frontend Lead | Zero keyboard traps in Launcher, Search, or Window switcher. |
