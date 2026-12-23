# CampusOS — Product Requirements Specification

This document defines the functional requirements across all **12 product modules**, cross-cutting **non-functional requirements (NFRs)**, and explicit scope guardrails. For phasing (MVP vs. Phase 2/3/Future), see [MVP & Roadmap](MVP_AND_ROADMAP.md).

---

## 1. Functional Requirements by Module

### Module 1 — Admissions and Enrollment
**Goal**: Manage applicant intake, document verification, merit evaluation, admission offers, initial fee confirmation, and clean creation of authoritative Student records.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `ADM-01` | Configurable online application forms per admission cycle and program (custom fields, required documents, application fee rules). | MVP | Schema-driven form builder (JSON schema + validation). |
| `ADM-02` | Program selection and automated baseline eligibility checks (minimum percentage, prerequisite subjects, category/quota metadata). | MVP | Rules flag ineligible applications for reviewer override with reason. |
| `ADM-03` | Secure document upload (marksheets, ID proofs, transfer certificates) and staff verification checklist (Verify / Request Re-upload / Reject). | MVP | Files scanned and stored in tenant-isolated object storage. |
| `ADM-04` | Multi-stage application review and formal admission approval workflow with role-based sign-off. | MVP | Maker-checker support where configured. |
| `ADM-05` | Merit list generation, seat matrix/quota tracking, waitlist management, and formal admission offer issuance. | Phase 2 | MVP supports manual/filtered shortlisting and offer generation. |
| `ADM-06` | Admission confirmation linked to Finance (`FIN-03`) for seat-blocking / admission fee payment before enrollment activation. | MVP | Enrollment activates only upon payment confirmation or approved waiver. |
| `ADM-07` | Automated generation of institutional Student ID (configurable numbering format per campus/year/program) and handoff to SIS (`SIS-01`). | MVP | Prevents duplicate student creation via idempotent promotion workflow. |
| `ADM-08` | Admissions funnel analytics (inquiries, submitted, verified, offered, enrolled by program/source). | Phase 2 | Basic counts in MVP; conversion funnels in Phase 2. |

---

### Module 2 — Student Information System (SIS)
**Goal**: Serve as the canonical system of record for every student's identity, academic placement, progression, and official status.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `SIS-01` | Canonical Student Profile: institutional ID, legal name, demographics, photo, optional national identifiers (e.g., APAAR / ABC ID for India). | MVP | Sensitive PII fields protected by field-level access rules. |
| `SIS-02` | Contact details, permanent/current addresses, and verified emergency/guardian contacts. | MVP | Guardian portal linkage optional per tenant policy. |
| `SIS-03` | Academic history (prior qualifications transferred from Admissions) and verified institutional document vault. | MVP | Read-only immutable snapshot of verified intake records. |
| `SIS-04` | Structural assignment: Campus, Department, Program, Admission Batch, Current Academic Year/Semester, and Section. | MVP | Effective-dated history preserved when students change sections/branches. |
| `SIS-05` | Course registration history and semester-to-semester academic progression tracking (Promoted, Detained, On Probation, Lateral Entry). | MVP | Driven by Academic Management & Exam Results. |
| `SIS-06` | Controlled student lifecycle status transitions: Applicant → Enrolled → Active → Leave of Absence / Suspended → Transferred / Withdrawn → Graduated → Alumni. | MVP | Status transitions require authorized role + reason + audit log. |
| `SIS-07` | Graduation clearance checklist (academic credits, library/hostel/finance no-dues), provisional/degree certificates, and Alumni directory. | Phase 2 / 3 | Basic graduation status in MVP; full clearance & alumni portal in Phase 2/3. |

---

### Module 3 — Academic Management
**Goal**: Define the university's academic structure, curriculum, scheduling, resource allocation, and teaching assignments.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `ACA-01` | Academic calendars, academic years, and terms/semesters with key dates (registration, classes, add/drop, exams). | MVP | Term states: `Draft`, `Active`, `Closed`. |
| `ACA-02` | Organizational hierarchy: Campuses, Schools/Faculties, Departments, Programs, and Curricula/Regulations (supporting CBCS / NEP credit structures). | MVP | Supports credit limits and program duration rules. |
| `ACA-03` | Course catalog: course codes, credits (L-T-P structure), core vs. elective classification, prerequisites, and co-requisites. | MVP | Prerequisites validated during course registration. |
| `ACA-04` | Term course offerings, student course registration (add/drop windows), and section/batch assignment. | MVP | Respects seat capacity and prerequisite rules. |
| `ACA-05` | Faculty allocation to course sections and teaching workload tracking (assigned hours vs. institutional norms). | MVP | Integrates with HR profiles in Phase 2. |
| `ACA-06` | Classroom and laboratory inventory allocation with capacity and equipment constraints. | MVP | Prevents double-booking across sections. |
| `ACA-07` | Timetable creation, **conflict detection** (faculty, room, section/student-group clashes), **versioning**, and formal approval/publishing workflow. | MVP | Manual/assisted builder in MVP; automated constraint solver in Phase 2. |
| `ACA-08` | Academic progress tracking (credit completion vs. degree audit requirements). | Phase 2 | Basic credit summary in MVP; full degree-audit rules in Phase 2. |

---

### Module 4 — Attendance
**Goal**: Record accurate instructional attendance, govern corrections transparently, and surface shortage risks early.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `ATT-01` | Faculty session-wise attendance marking tied directly to published Timetable sessions (`ACA-07`) and enrolled section rosters. | MVP | Supports Present, Absent, Late, On-Duty/Excused statuses. |
| `ATT-02` | Student attendance ledger supporting both course-wise percentages and daily summaries. | MVP | Real-time calculation against configurable institutional rules. |
| `ATT-03` | Time-boxed attendance correction and approval workflow (Faculty submits edit request after lock window → Department Head approves with reason). | MVP | Original entry and correction preserved in audit log. |
| `ATT-04` | Automated attendance shortage threshold alerts (e.g., < 75% warning, < 65% critical) sent to students, advisors, and optionally guardians. | MVP | Thresholds configurable per program/regulation. |
| `ATT-05` | Attendance reports and analytics (by course, section, student, faculty marking compliance). | MVP | Exportable by authorized staff. |
| `ATT-06` | Configurable attendance capture methods and structured CSV/API imports (e.g., external RFID/swipe logs). | Phase 2 | **Explicit Guardrail**: Biometric or facial recognition is strictly excluded from MVP and Phase 2 pending a dedicated privacy, legal (DPDP), and security impact assessment. |

---

### Module 5 — Examination and Results
**Goal**: Guarantee integrity, confidentiality, and auditability across exam scheduling, assessment, moderation, and official result publication.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `EXM-01` | Examination cycle setup, exam calendar, and student exam registration (regular and backlog/arrear). | MVP | Tied to active term and course registrations. |
| `EXM-02` | Automated eligibility checks (minimum attendance threshold + finance no-dues / exam fee status) with auditable override capability by Registrar/Controller. | MVP | Override requires documented justification and dual-role or Controller approval. |
| `EXM-03` | Hall ticket (admit card) generation with photo, registered subjects, exam dates, and verification QR/code. | MVP | Blocked automatically if ineligible unless formally overridden. |
| `EXM-04` | Exam room allocation, seating plan generation (anti-cheating interleaving), and invigilator duty assignment. | MVP | Uses room capacities from `ACA-06`. |
| `EXM-05` | Configurable assessment schemas (internal continuous assessment, practicals, external theory exams, weightages, passing criteria). | MVP | Supports relative or absolute grading scales (GPA/CGPA). |
| `EXM-06` | Role-restricted marks entry, blind/coded evaluation support (optional), and second-reviewer verification. | MVP | Strict separation between data entry and final approval. |
| `EXM-07` | Moderation / grace-mark rules, grade computation, and formal multi-step **Result Approval & Publishing** workflow (`Draft → Verified → Moderated → Approved → Published`). | MVP | **Strict Rule**: AI must NEVER modify, moderate, approve, or publish official results. Every mutation is immutably audited. |
| `EXM-08` | Revaluation, retotaling, and supplementary examination workflows with versioned mark updates. | Phase 2 | Historical result versions retained alongside updated grade cards. |
| `EXM-09` | Official grade cards, consolidated transcripts, and digital credential export (NAD/DigiLocker/ABC schema readiness). | MVP (PDF) / Phase 2 (NAD) | Signed PDF transcripts in MVP; external repository integration in Phase 2. |

---

### Module 6 — Finance and Fees
**Goal**: Manage student fee obligations, collections, receipts, scholarships, and reconciliation while integrating with dedicated accounting systems.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `FIN-01` | Configurable fee structures (tuition, hostel, exam, lab, transport) by program, batch, category, and installment schedule. | MVP | Supports effective dates and late-fee penalty rules. |
| `FIN-02` | Authoritative Student Fee Account (double-entry sub-ledger of charges, waivers, payments, refunds, and net balance). | MVP | Ledger entries are append-only; reversals use credit/debit notes, never silent deletion. |
| `FIN-03` | Payment collection via integrated Indian payment gateway adapters (UPI, cards, netbanking via webhooks) and verified offline modes (DD/cheque/bank transfer) with sequential official receipt generation. | MVP | Webhook signature verification and idempotency keys mandatory. |
| `FIN-04` | Automated outstanding fee tracking and scheduled payment reminders. | MVP | Configurable reminder cadence before due dates and exam blocks. |
| `FIN-05` | Scholarships, fee concessions, and financial aid workflows with approval hierarchy. | Phase 2 | Manual fee waiver adjustments with approval in MVP. |
| `FIN-06` | Refund requests, approval workflow, and gateway/bank reconciliation reports. | Phase 2 | Basic payment status reconciliation in MVP. |
| `FIN-07` | Financial MIS reports and **external accounting integration** (structured export / API sync to TallyPrime, Zoho Books, or ERP GL). | MVP (Export) / Phase 2 (API) | **Explicit Guardrail**: CampusOS will NOT rebuild a full general-ledger accounting suite initially; it acts as the student sub-ledger and exports summarized/voucher journals. |

---

### Module 7 — Faculty and HR
**Goal**: Manage institutional staff lifecycle, leave, workload alignment, and payroll inputs.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `HRM-01` | Faculty and staff master profiles, employee IDs, designations, qualifications, and department affiliations. | MVP (Minimal Directory) / Phase 2 (Full) | Basic faculty records needed in MVP for `ACA-05` and `EXM-04`. |
| `HRM-02` | Recruitment requisitions, applicant tracking, and digital onboarding checklists. | Phase 3 | Post-core expansion. |
| `HRM-03` | Faculty workload norms and actual teaching/exam duty aggregation from Modules 3 & 5. | Phase 2 | Eliminates duplicate workload spreadsheets. |
| `HRM-04` | Staff attendance and leave management (leave types, balances, substitute faculty routing, HOD/HR approvals). | Phase 2 | Substitute assignments link to Timetable (`ACA-07`). |
| `HRM-05` | Payroll data preparation (salary structures, attendance/LOP sync, statutory deductions like PF/TDS inputs, payslip hosting or export). | Phase 2 / 3 | Prefer integration/export to specialized Indian payroll engines initially. |
| `HRM-06` | Performance appraisals, FDP/training records, and confidential employee document vault. | Phase 3 | Strict HR-only access controls. |

---

### Module 8 — Campus Facilities
**Goal**: Digitize physical campus services across library, hostels, transport, labs, and asset maintenance.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `FAC-01` | Library catalog (ISBN, copies, barcoding), issue/return, renewals, fines (posted to `FIN-02`), and reservations. | Phase 2 | Library no-dues hooks into graduation clearance. |
| `FAC-02` | Hostel blocks, room inventory, student hostel applications, allotment, attendance/curfew logs, and mess/hostel fee triggers. | Phase 2 | Warden scoped strictly to assigned hostel blocks. |
| `FAC-03` | Transport routes, stops, vehicle/driver compliance records, and student bus pass allocation. | Phase 3 | Fee triggers link to `FIN-02`. |
| `FAC-04` | Laboratory equipment inventory, calibration logs, and supervised booking slots. | Phase 3 | Lab Manager scoped to assigned labs. |
| `FAC-05` | Campus physical assets register and preventive/corrective maintenance ticketing assigned to Maintenance Staff. | Phase 3 | Integrates with Facility/Hostel issue reports. |

---

### Module 9 — Placement and Career
**Goal**: Connect student readiness with employer hiring drives and institutional placement reporting.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `PLC-01` | Student career profiles, verified academic CGPA/backlog sync (read-only from SIS/Exam), resumes, and skill tags. | Phase 3 | Prevents students from falsifying CGPA on placement resumes. |
| `PLC-02` | Employer/company directory, recruiter contacts, and job/internship postings. | Phase 3 | — |
| `PLC-03` | Automated eligibility filtering (branch, CGPA cutoff, active backlogs, batch) and drive registration. | Phase 3 | — |
| `PLC-04` | Placement drive scheduling, interview shortlists, offer tracking, and placement policy enforcement (e.g., dream-offer limits). | Phase 3 | — |
| `PLC-05` | Placement analytics (median CTC, placement %, sector breakdown for NIRF/NAAC) and alumni recruiter connections. | Phase 3 | Feeds Module 11 reporting. |

---

### Module 10 — Student Services and Support
**Goal**: Provide structured support channels, confidential welfare services, and co-curricular administration.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `SUP-01` | Student helpdesk and categorized support ticketing with SLA routing and status tracking. | Phase 2 | Unified portal inside CampusOS Desktop. |
| `SUP-02` | Formal complaints and grievance redressal workflows (including anonymous/confidential escalation options per UGC norms). | Phase 2 | Strict role-restricted visibility. |
| `SUP-03` | Academic advising assignments, advising notes, and at-risk student flags (triggered by attendance/marks). | Phase 3 | Advisor sees only assigned advisees. |
| `SUP-04` | **Counseling requests with strictly isolated access**: only assigned counselor/welfare authority can view session notes; hidden from Faculty, HODs, Admins, and Platform Support. | Phase 3 | Separate encryption/ACL boundary mandatory. |
| `SUP-05` | Scholarship/welfare notices and official certificate/document requests (Bonafide, Migration, Character Certificate). | Phase 2 | Links to Registrar approval & PDF issuance. |
| `SUP-06` | Student clubs, societies, event proposals, and room booking requests. | Phase 3 | Room requests check `ACA-06`. |

---

### Module 11 — Research and Institutional Development
**Goal**: Track institutional research output, doctoral progression, IP, and Indian regulatory/accreditation datasets.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `RES-01` | Research projects, sponsored grants, funding agency milestones, and utilization tracking. | Phase 3 | Grant financials reconcile with Finance codes. |
| `RES-02` | Faculty/student publications (DOI/ORCID metadata), conferences, and external collaborations. | Phase 3 | Avoids manual duplicate entry across annual reviews. |
| `RES-03` | Research proposals, internal ethics/review workflows, innovation disclosures, patents, and IP records. | Phase 3 | — |
| `RES-04` | PhD administration: scholar registration, supervisor assignment, coursework, RAC/DRC milestone reviews, and thesis submission tracking. | Phase 3 | Distinct from standard UG/PG semester progression. |
| `RES-05` | **Quality & Accreditation Reporting (India)**: Structured data aggregation and export packs aligned with **AISHE**, **NIRF**, **NAAC** (Binary & Maturity-Based metrics), and **UGC/AICTE** statutory returns. | Phase 2 (Exports) / Phase 3 (Full Dossier) | **Explicit Guardrail**: Exports assist institutional compliance teams; CampusOS must not claim automatic statutory certification or legal compliance without institutional verification. |

---

### Module 12 — Communication, Workflows and Analytics
**Goal**: Power cross-module notifications, institutional governance, approvals, and authorized reporting.

| ID | Requirement | Priority | Notes / Guardrails |
| :--- | :--- | :--- | :--- |
| `COM-01` | Targeted institutional notices and announcements (scoped by Campus, Department, Program, Batch, or Role). | MVP | Read receipts / acknowledgement support for critical notices. |
| `COM-02` | Multi-channel notification engine: In-app Notification Centre (MVP), Email (MVP), SMS/WhatsApp (Phase 2 via tenant-configured providers). | MVP / Phase 2 | Template management and delivery status logs. |
| `COM-03` | Configurable multi-step approval workflows (sequential, parallel, escalation SLA) reusable across modules. | MVP (Core fixed flows) / Phase 2 (Configurable engine) | Every approval captures actor, timestamp, decision, and comment. |
| `COM-04` | Document circulation, official circulars, and meeting agenda/minutes tracking. | Phase 2 | — |
| `COM-05` | Operational task lists, deadline reminders, and SLA breach escalations. | Phase 2 | Surfaceable in Desktop Notification/Task widgets. |
| `COM-06` | Role-scoped institutional analytics dashboards and authorized data exports (CSV, XLSX, PDF). | MVP (Core reports) / Phase 2 (BI) | All exports respect row/column permissions and are audit-logged. |

---

## 2. Non-Functional Requirements (NFRs)

| Category | Target Requirement | Architectural Implication |
| :--- | :--- | :--- |
| **Multi-Tenancy & Isolation** | Zero cross-tenant data leakage across all APIs, DB queries, caches, search indices, and object storage. | Mandatory `tenant_id` on tenant tables + PostgreSQL Row-Level Security (RLS) + tenant-prefixed storage keys. |
| **Security & Authorization** | Default-deny backend enforcement on every endpoint; immutable audit log for sensitive mutations (marks, fees, roles, exports). | Centralized RBAC/ABAC policy dependency in backend; append-only `audit_logs` table. |
| **Performance (Interactive)** | P95 API response < 300ms for standard CRUD/lookup; desktop shell initial interactive load < 2.5s on broadband. | Indexed queries, pagination, code-split Desktop apps, cautious caching. |
| **Peak Concurrency Resilience** | Graceful handling of burst windows: admission deadlines, course registration opening, fee due dates, and result publication day. | Read-heavy caching for published timetables/results, async job queue for PDF/email bursts, rate limiting. |
| **Availability & Reliability** | Target 99.9% uptime during academic hours; automated daily encrypted DB backups with tested point-in-time recovery (RPO <= 15m, RTO <= 2h target for production). | Stateless app containers, managed Postgres backups, health checks. |
| **Auditability & Data Integrity** | Financial ledgers and official examination marks must be tamper-evident and append-only/versioned; no hard deletes of official academic/financial records. | Soft deletes / archival states + cryptographic or append-only audit trail. |
| **Usability & Accessibility** | Keyboard navigation for Desktop shell (Universal Search, window switching), WCAG 2.1 AA contrast targets across Light/Dark themes, responsive mobile fallback. | Semantic HTML/ARIA in desktop window controls; dedicated mobile shell layout. |
| **Privacy & Data Governance** | Alignment with India's DPDP Act, 2023 & DPDP Rules, 2025 principles (purpose limitation, minimization, retention schedules, breach logging, educational exemptions boundaries). | Consent tracking where applicable, data retention policies, PII encryption/masking. |
| **Maintainability & Operability** | Clear module boundaries, OpenAPI typed contracts, structured JSON logs with correlation IDs, automated CI tests. | Modular monolith with enforced package boundaries and migration discipline. |
