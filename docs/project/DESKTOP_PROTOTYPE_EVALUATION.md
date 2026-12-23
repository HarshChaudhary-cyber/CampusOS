# CampusOS — Desktop Shell Prototype Evaluation

> **Epistemic Boundary**: This is an **internal engineering & UX heuristic evaluation** of the isolated clickable prototype (`prototype/`). **No external university user interviews or usability tests have been conducted yet.** Real human validation remains required per [University Discovery Interview Guide](../product/UNIVERSITY_DISCOVERY_INTERVIEW_GUIDE.md).

---

## 1. Prototype Scope Evaluated

- **Location**: `prototype/` (isolated Next.js + React + TypeScript + Tailwind CSS app using sample data only).
- **Personas Tested**: Student (`Aarav Sharma`), Faculty (`Dr. Priya Nair`), University Administrator (`Dr. R. K. Verma`).
- **Viewports Tested**: Desktop (`1440×900`), Laptop (`1280×800`), Tablet (`820×1024`), Mobile (`390×844`).

---

## 2. Task-by-Task Internal Evaluation

| # | Task | Interaction Count | Clarity | Navigation Complexity | Accessibility | Mobile Usability | Potential Confusion |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **Student opens today's timetable** | **1 click** from Quick Overview widget or Desktop Shortcut / Dock (2 taps on Mobile Home). | High: class times, rooms, faculty, and "Next Up" badge are immediately readable. | Very Low: avoids digging through nested ERP menus. | Keyboard-focusable buttons with `aria-label` and visible `#2864E8` focus ring. | Clean single-pane card stack with Back navigation; zero horizontal overflow. | Clicking Dock vs Shortcut both work—good redundancy, though multiple windows could stack if user opens many apps. |
| **2** | **Student checks attendance** | **1 click** from Quick Overview widget ("83.3% Overall") or Dock. | High: progress bars + color/text status ("Safe" vs "Watch" below 78%). | Very Low. | Status conveyed via text (`83.3%`, `Watch`) in addition to color bars. | Readable vertical cards on `390px` width; progress bars scale cleanly. | Students might expect clicking a course row to show date-by-date absent logs (add drill-down in `R1`). |
| **3** | **Faculty opens a class roster** | **1 click** from Faculty Quick Overview widget or Dock (`Roster`). | High: clean tabular roster with IDs, names, attendance %, and Shortage Alert badges. | Low. | Semantic `<table>` with `<th>` headers; high contrast in Light & Dark modes. | Table scrolls horizontally cleanly on narrow screens; card layout could be even better on `< 480px`. | Faculty teaching multiple sections will need a Section selector dropdown in `R1`. |
| **4** | **Faculty accesses attendance** | **1 click** from Quick Overview widget ("Mark Attendance") or from Timetable/Roster CTA; 1 click per toggle + Save. | High: explicit `Present`/`Absent` toggle buttons + live present counter + confirmation banner. | Low: "Split w/ Roster" button allows side-by-side verification in 1 click. | Buttons use `aria-pressed` state and distinct labels (`Present` / `Absent`). | Fast thumb-friendly toggle rows on Mobile without window chrome. | Prototype saves locally in state only; production `R1` must clearly show post-lock cutoff timer (`48h`). |
| **5** | **Administrator opens academic management** | **1 click** from Admin Desktop Shortcut, Quick Widget, or Dock (`Academics`). | High: shows active programs, clash status (`0 Blocking`), pending approvals, and "Split w/ SIS" action. | Low. | Keyboard accessible; clear heading hierarchy inside window. | Accessible via Mobile Apps tab, though dense admin tables are naturally desktop-primary. | Admins may expect direct inline approval actions inside the summary cards (planned for `R1`). |
| **6** | **User searches for an application** | **1 shortcut (`Ctrl+K`) or 1 click** on System Bar search → type → `Enter`. | High: searches permitted apps, sample students, courses, receipts, and quick actions. | Very Low: keyboard `ArrowUp`/`ArrowDown` + `Enter` works smoothly. | `role="dialog"`, `aria-modal`, `role="listbox"`, `aria-selected` supported. | Mobile uses dedicated bottom-nav `Search` tab cleanly. | Users unfamiliar with `Ctrl+K` rely on the visible System Bar search pill (kept prominent). |
| **7** | **User switches workspace** | **1 click** in System Bar workspace pill (or `Workspace` dropdown on `<1024px`). | Medium-High: shows open window count badges per workspace (`General`, `Academics`, etc.). | Low. | `aria-current="page"` marks active workspace; clean focus outline. | Mobile intentionally omits multi-workspace switching to reduce clutter. | **Key Watchpoint**: Switching to an empty workspace hides windows open in another workspace—first-time users might think their window closed unless Dock pills remain visible (Dock keeps all open window pills visible and switches workspace back on click!). |
| **8** | **User uses the mobile interface** | **Auto-activates** `< 768px`; 1–2 taps via bottom nav (`Home`, `Apps`, `Search`, `Alerts`). | High: zero floating window chaos; crisp full-width cards and Back button. | Very Low. | Large tap targets in bottom bar; theme toggle accessible in top bar. | Strong mobile ergonomics for Students and Faculty; Admin workflows remain desktop-optimized. | Need real mobile-device touch testing with university students and faculty during `R0`. |

---

## 3. Pre-Production Improvements Identified

1. **Responsive Card View for Roster/Tables on Small Mobiles (`< 480px`)**: Replace horizontal-scroll tables with stacked mobile cards for `Roster` and `Admissions Queue` on mobile viewports.
2. **Keyboard Window Management Shortcuts**: Add an explicit keyboard "Window Switcher" popover button or `Alt+W` helper for users who cannot drag windows with a mouse (drag-to-move currently uses pointer events, while Minimize/Maximize/Snap Left/Snap Right/Close are 100% keyboard-operable buttons).
3. **Edge-Resize Handles**: The prototype supports Minimize, Maximize/Restore, Drag-to-Move, and Two-Pane Left/Right Split Snap; if university discovery confirms users want arbitrary freeform resizing beyond 50/50 split and Maximize, add corner resize handles in `R1`.
4. **Course-Level Attendance Drill-Down**: Allow students to click a course card in `Attendance` to inspect session dates (Present/Absent/Excused).
5. **Empty-Workspace Indicator**: Add a subtle hint banner when switching to a workspace with 0 open windows (*"2 windows open in Academics — click Dock pill to jump back"*).
