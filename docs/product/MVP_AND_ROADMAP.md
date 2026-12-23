# CampusOS — MVP Prioritization & Product Roadmap

## 1. Prioritization Philosophy

A university ERP fails if it tries to launch all 12 modules at once as shallow CRUD forms. **CampusOS prioritizes one complete, production-credible institutional spine first**, proving:
1. Strict multi-tenant isolation & scope-based authorization.
2. Zero duplicate data entry across connected academic workflows.
3. The distinctive CampusOS Desktop Shell UX.

The long-term 12-module vision remains intact in architecture and data modeling, while delivery is staged across **four clear tiers**: **MVP**, **Phase 2**, **Phase 3**, and **Future**.

---

## 2. Coherent First Usable Institutional Workflow (MVP Goal)

Rather than isolated demo screens, **CampusOS MVP** enables a university department or pilot campus to run an entire academic semester end-to-end:

> **Admit Student → Assign Program & Fee Account → Collect Admission Payment → Activate Student Profile → Define Curriculum & Timetable → Register Courses → Mark Attendance → Check Exam Eligibility → Issue Hall Tickets → Enter/Moderate/Publish Results → Track Term Progression**

All executed inside the **CampusOS Desktop Shell** with full backend RBAC, audit trails, notifications, and core exports.

---

## 3. Feature Classification Across All 12 Modules

| Module | MVP (Phase 1 — Core Spine) | Phase 2 (Operational Expansion) | Phase 3 (Ecosystem & Research) | Future (Validated / High-Risk) |
| :--- | :--- | :--- | :--- | :--- |
| **1. Admissions** | Configurable forms, baseline eligibility check, doc upload & verification, review/approval, fee-linked confirmation, Student ID creation. | Merit list engine, seat matrix/quotas, waitlists, full admissions funnel analytics. | CRM inquiry nurturing, multi-round counseling automation. | AI document pre-screening (human-in-the-loop). |
| **2. SIS** | Master student profile (incl. optional APAAR/ABC fields), emergency contacts, verified doc vault, dept/program/batch/section, course reg, status transitions. | Automated graduation clearance (no-dues), degree certificates, alumni directory. | Alumni engagement portal, multi-program dual-degree tracking. | Cross-university ABC credit transfer automation. |
| **3. Academics** | Academic calendar/terms, org hierarchy, CBCS course catalog & prerequisites, course registration, faculty & room allocation, manual/assisted timetable + conflict detection + versioning + publish. | Automated constraint-based timetable solver, full degree-audit progress engine. | Elective bidding/preferences, cross-campus shared courses. | Predictive seat-demand forecasting. |
| **4. Attendance** | Faculty session attendance tied to timetable, student course/daily ledger, maker-checker correction workflow, shortage alerts, core reports, CSV import. | External swipe/RFID log import adapters, faculty marking compliance dashboards. | LMS engagement correlation. | **Biometric / Facial Recognition** *(strictly blocked until separate privacy, DPDP, legal & security assessment)*. |
| **5. Exams & Results** | Exam cycles & registration, M4+M6 eligibility checks (+ auditable override), QR hall tickets, room seating & invigilation, marks entry, verification, moderation, Controller approval, result publish, PDF transcripts. | Revaluation & supplementary exam cycles, versioned result updates, NAD/DigiLocker/ABC export packs. | Blind coded barcoding, digital on-screen answer script evaluation integration. | Proctored online assessment integrations. |
| **6. Finance & Fees** | Fee structure templates, append-only student fee ledger, Indian gateway webhook + manual payment entry, official receipt PDF, due reminders, Tally/Zoho structured CSV export. | Scholarships/financial aid workflows, refunds, automated bank reconciliation, live accounting API sync. | Multi-currency international student billing, hostel/transport unified billing rules. | Full double-entry institutional GL *(only if accounting integrations prove insufficient)*. |
| **7. Faculty & HR** | Minimal Faculty/Staff directory (sufficient for M3 teaching & M5 invigilation assignments). | Full employee profiles, leave & substitute routing, workload aggregation from M3/M5, payroll input exports. | Recruitment, digital onboarding, appraisals, FDP/training, HR document vault. | Native Indian statutory payroll engine (PF/ESI/TDS filing). |
| **8. Facilities** | Room/Lab inventory subset in M3 (`ACA-06`) for timetable & exam seating. | **Library** (catalog, circulation, fines) & **Hostel** (allotment, rooms, dues). | **Transport** (routes/passes), **Lab equipment** bookings, **Asset maintenance** tickets. | IoT smart-campus energy / access telemetry. |
| **9. Placement** | *Deferred* | *Deferred* | Student career profiles (verified CGPA), employer directory, eligibility-filtered drives, offers, NIRF placement analytics. | Employer self-service portal & alumni mentorship matching. |
| **10. Student Services** | *Deferred* (Core notices/support via M12). | Helpdesk ticketing, grievance redressal, official certificate requests (Bonafide/Migration). | Academic advising plans, **restricted-access Counseling**, clubs & events. | Peer-support community spaces. |
| **11. Research & Dev** | *Deferred* (Foundational schema readiness in M2/M3). | Statutory export packs (**AISHE, NIRF, NAAC** core student/faculty tables). | Research projects, grants, publications, patents/IP, PhD scholar milestones, full accreditation dossiers. | External ORCID/Scopus auto-harvesting. |
| **12. Comms & BI** | Scoped notices, In-app Notification Centre, Email delivery, fixed core approvals, operational reports & audited CSV/PDF exports. | Configurable multi-step approval workflow builder, document circulation, SMS/WhatsApp adapters, BI dashboards. | Meeting agendas/minutes, scheduled report subscriptions, custom report builder. | **CampusOS AI Assistant** *(permission-aware RAG & copilot, post-core stabilization)*. |
| **Desktop Shell** | Desktop wallpaper, System Bar, Dock, App Launcher, Window Manager (open/min/max/move/resize/snap), 3+ Workspaces, Campus Explorer, Universal Search, Notifications, Control Centre (Light/Dark), Responsive Mobile Shell. | Customizable user desktop widgets, saved window layouts, keyboard shortcut palette, 5 default Workspaces. | Role-customizable workspace templates per university, offline-resilient attendance view. | Plugin SDK for university-specific desktop micro-apps. |

---

## 4. Dependency Graph Between Phases

```mermaid
flowchart LR
    P0["Foundation: Auth, Tenant Isolation, RBAC, Desktop Shell, Audit Log"] --> M12["M1 Admissions + M2 SIS + M3 Academics"]
    M12 --> M6["M6 Finance Sub-Ledger"]
    M12 --> M4["M4 Attendance"]
    M4 --> M5["M5 Exams & Results"]
    M6 --> M5
    M5 --> P2A["Phase 2: Revaluation, NAD/ABC, AISHE/NIRF Exports"]
    M12 --> P2B["Phase 2: M7 HR/Leave + M8 Library/Hostel + M10 Helpdesk"]
    P2B --> P3["Phase 3: M9 Placement + M11 Research + Counseling + Transport/Assets"]
    P2A --> AI["Future: Permission-Aware CampusOS AI Assistant"]
    P3 --> AI
```

---

## 5. MVP Acceptance Goals (Definition of Credible First Release)

CampusOS MVP is considered complete and pilot-ready only when ALL of the following hold:
1. **Multi-Tenant Isolation Verified**: Automated integration tests prove Tenant A cannot read, mutate, export, or search Tenant B data—even with forged IDs or direct SQL checks (RLS active).
2. **End-to-End Lifecycle Passing**: A synthetic university cohort can execute Applicant → Student → Course Registration → Timetable → Attendance → Fee Payment → Eligibility → Hall Ticket → Marks Entry → Moderation → Result Publication → Term Promotion without manual database edits.
3. **Desktop + Mobile Usability**: Desktop windowing, Universal Search, Notifications, and Light/Dark themes work cleanly on desktop browsers, while Students and Faculty can complete core daily actions (view timetable, mark attendance, pay fees, view results) on mobile screens.
4. **Audit & Integrity**: 100% of marks changes, result approvals, fee adjustments, role edits, and data exports write immutable audit records.
5. **Zero Placeholder Security**: Pre-pilot security checklist ([Security & Threat Model](../architecture/SECURITY_AND_THREAT_MODEL.md)) passes with no critical/high unresolved vulnerabilities.
