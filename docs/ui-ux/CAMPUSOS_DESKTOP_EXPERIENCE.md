# CampusOS — Desktop Operating System Experience (UI/UX Blueprint)

## 1. Design Philosophy & Product Identity

CampusOS rejects the cluttered, single-page form fatigue of legacy university ERPs. While delivered as a standard web application (no OS installation required), CampusOS provides a **university-specific Desktop Operating Environment** tailored for institutional focus and multi-tasking.

### Inspiration Without Imitation
- **From macOS**: Refined frosted surfaces, fluid window transitions, a clean persistent Dock, and unobtrusive System Bar.
- **From Windows**: Predictable taskbar/window switching, structured App Launcher (Start-style categorized catalog), snap layouts, and hierarchical **Campus Explorer**.
- **From Linux**: Explicit multi-workspace separation (`General`, `Academics`, `Examinations`, `Finance`, `Reports`), fast keyboard-driven **Universal Search**, and modular system utilities.

> [!CAUTION]
> **Security Invariant**: Hiding an app icon, disabling a menu item, or restricting a workspace in the Desktop Shell is purely a UX affordance—**never a security boundary**. All authorization and tenant isolation are enforced strictly on the backend API.

---

## 2. Visual System & Proposed Palette

> **Status**: Initial design proposals (subject to UX validation and institutional white-labeling tests).

| Token | Proposed Hex | Role in CampusOS |
| :--- | :--- | :--- |
| **Primary Midnight Navy** | `#10182B` | System Bar, Dark-mode desktop base, primary dark surfaces, high-authority institutional tone. |
| **Electric Blue** | `#2864E8` | Primary interactive CTAs, active window focus ring, active workspace pill, primary links. |
| **Violet Accent** | `#8264E8` | Secondary highlights, AI-assistant accent (future), status badges, subtle gradient accents. |
| **Soft Surface** | `#F3F5FA` | Light-mode desktop canvas, secondary panel fills, subtle card backgrounds. |
| **Pure White** | `#FFFFFF` | Light-mode window surfaces, data tables, crisp form containers. |

### Theme Modes
- **Light Mode**: `#F3F5FA` canvas, `#FFFFFF` elevated windows, `#10182B` primary typography.
- **Dark Mode**: `#10182B` canvas, elevated slate surfaces (`#182238` / `#1E2B45` proposed), WCAG 2.1 AA contrast compliance.
- **Automatic**: Follows `prefers-color-scheme` OS setting with manual override in Control Centre.
- **University Branding Layer**: Tenant admins can set university crest/logo, institutional short name in System Bar, and approved login/desktop wallpaper without breaking contrast tokens.

---

## 3. Core Desktop Components (All 12 Capabilities)

```
+----------------------------------------------------------------------------------+
| [Crest] CampusOS | Academics v |  [Search Cmd+K]  |  Bell(3)  Control  [Profile] |  <-- 2. System Bar
+----------------------------------------------------------------------------------+
|                                                                                  |
|   [Shortcut: Mark Attendance]      +-----------------------------------------+   |
|                                    | [-][□][x]  Student Profile: CS26014     |   |
|   [Widget: Today's Schedule]       |-----------------------------------------|   |  <-- 5. Window Manager
|   - 10:00 CS301 (Room 204)         |  Academics | Attendance | Fee Ledger    |   |
|   - 14:00 Lab Batch B              |  ...                                    |   |
|                                    +-----------------------------------------+   |
|                                                                                  |
|        +----------------------------------+                                      |
|        | [-][□][x]  Fee Ledger #26014     |                                      |
|        |----------------------------------|                                      |
|        |  Balance: INR 0.00 (Paid)        |                                      |
|        +----------------------------------+                                      |
+----------------------------------------------------------------------------------+
|          [Launcher] [Explorer] | [SIS] [Academics] [Attendance] [Finance]        |  <-- 3. Application Dock
+----------------------------------------------------------------------------------+
```

### Detailed Component Specification

1. **Desktop Environment**:
   - University-branded wallpaper, clean icon grid for pinned shortcuts, and optional lightweight **Dashboard Widgets** (e.g., *Today's Classes*, *Pending Approvals*, *Attendance Alerts*, *Fee Due Summary*).
2. **System Bar (Top Persistent Bar)**:
   - Left: University crest + CampusOS identity + active **Workspace switcher**.
   - Center: **Universal Search** trigger (`Ctrl+K` / `Cmd+K`).
   - Right: **Notification Centre** badge, **Control Centre** toggle, connectivity/sync indicator, and **User Profile / Role & Scope indicator** + Sign Out.
3. **Application Dock (Bottom Persistent Bar)**:
   - Left segment: **Application Launcher** button + pinned user/role favorite apps.
   - Divider + Right segment: Currently open/minimized application windows with active dot indicators and click-to-focus/minimize behavior.
4. **Application Launcher**:
   - Full categorized app grid (e.g., *Academic Core*, *Assessments*, *Finance & Admin*, *Campus Services*, *System Utilities*), live filter search, and *Recently Used* strip. Displays only apps permitted to the actor's active roles.
5. **Window Management**:
   - Full multi-window desktop interactions: **Open**, **Minimize** (to Dock), **Maximize**, **Restore**, **Close**, **Drag-to-Move**, **Edge/Corner Resize**, and **Split-Screen Snap** (left/right 50% snap or drag-to-edge snap).
   - Preserves independent scroll/form state inside each window—enabling staff to view a *Student Profile* beside a *Fee Ledger* or *Attendance Log* simultaneously without browser-tab juggling.
   - Guardrail: Cap simultaneous active windows gracefully (e.g., soft warning/tabbing beyond 8–10 windows) to protect browser memory.
6. **Multiple Workspaces**:
   - Five pre-defined institutional workspaces:
     - `General` (notices, profile, calendar, tasks, support)
     - `Academics` (courses, timetables, attendance, SIS)
     - `Examinations` (exam cycles, hall tickets, marks, moderation)
     - `Finance` (fee structures, receipts, dues, exports)
     - `Reports` (MIS dashboards, statutory AISHE/NAAC/NIRF packs, audit viewer)
   - Users switch workspaces via System Bar or keyboard shortcuts (`Alt+1..5` configurable), keeping related windows grouped cleanly.
7. **Campus Explorer**:
   - Hierarchical file-manager-style app for navigating authorized institutional records and documents (e.g., `University → Campus → Department → Program → Batch → Student Vault / Official Circulars / Exam Packs`).
   - Supports previewing PDFs (receipts, transcripts, verified admission docs) inside a lightweight viewer window.
8. **Universal Search (`Cmd/Ctrl + K`)**:
   - Single command palette searching across: **Applications** (open app), **Authorized Records** (jump directly to Student ID, Course Code, Receipt #), **Pages/Views**, and **Permitted Actions** (e.g., *"Mark Attendance"*, *"Create Notice"*).
   - Search queries are strictly permission-filtered on the backend.
9. **Notification Centre**:
   - Slide-over drawer grouping alerts by priority/category (*Approvals Required*, *Academic/Exam Alerts*, *Finance*, *System*), with mark-read, deep-link into the relevant CampusOS window, and notification preferences.
10. **Control Centre**:
    - Quick-settings popover for Theme (`Light` / `Dark` / `Auto`), Accessibility (font scaling, reduced motion, high-contrast focus outlines), Notification DND toggle, and Workspace layout reset.
11. **Role-Specific Desktop Configurations**:
    - First-time login provisions sensible defaults by role (see Section 4). Users can customize pinned Dock apps and shortcuts within their permitted set.
12. **Responsive Mobile Experience**:
    - Below tablet breakpoints (`< 768px`), multi-window floating frames are **replaced automatically** by a focused **Mobile Shell**: bottom navigation bar (Home/Widgets, Apps, Search, Notifications), single-pane full-screen app views, and thumb-friendly quick actions (Faculty attendance marking, Student timetable/fees/hall ticket).

---

## 4. Role-Specific Default Desktop Configurations

| Role | Default Workspace | Default Pinned Dock Apps | Default Desktop Widgets |
| :--- | :--- | :--- | :--- |
| **Student** | `General` | Timetable, Attendance, Fee Account, Exams & Results, Support | *Today's Classes*, *Attendance % Summary*, *Upcoming Deadlines* |
| **Faculty Member** | `Academics` | Attendance Marker, My Courses & Timetable, Marks Entry, Campus Explorer | *Next Class (1-click Mark Attendance)*, *Pending Marks Deadlines* |
| **Department Head** | `Academics` | Timetable Builder, Attendance Approvals, Course Allocation, Department Analytics | *Pending Corrections/Approvals*, *Section Attendance Alerts* |
| **Registrar** | `Academics` | Admissions Queue, SIS Master, Academic Setup, Reports & Exports | *Enrollment Funnel*, *Pending Approvals*, *Term Milestones* |
| **Exam Controller** | `Examinations` | Exam Scheduler, Eligibility & Hall Tickets, Marks Moderation, Result Publisher | *Exam Readiness Checklist*, *Marks Verification Progress* |
| **Finance Staff** | `Finance` | Fee Structures, Payment & Receipts, Dues & Reminders, Accounting Exports | *Today's Collections*, *Pending Verifications/Refunds* |
| **University Admin** | `General` | User & Role Manager, Institutional Settings, Audit Log Viewer, Reports | *System Health & Activity*, *Pending Admin Approvals* |

---

## 5. UX Risks & Validation Plan

Because a web-based Desktop OS is a **differentiation hypothesis** (not an automatically superior UX for all personas):
- **Risk 1 — Occasional User Friction**: Students or busy faculty marking attendance in 30 seconds may find floating windows unnecessary overhead.
  - *Mitigation*: One-click *Today's Class* desktop widget + auto-maximized single-task mode option + mobile-first simplified shell.
- **Risk 2 — Accessibility & Browser Shortcuts Collision**: Overriding native `Ctrl+W` or `Ctrl+Tab` causes user frustration.
  - *Mitigation*: Use safe web shortcuts (`Ctrl/Cmd+K` for search, in-app window switcher button) and never hijack critical browser tab shortcuts.
- **Validation**: Test clickable Desktop Shell prototypes with Registrars, Faculty, Finance officers, and Students during Customer Discovery ([Market Discovery](../product/MARKET_DISCOVERY.md)).
