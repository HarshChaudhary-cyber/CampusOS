# CampusOS — Connected Institutional Workflows

CampusOS avoids "module island" silos by anchoring every cross-module handoff on **canonical entity ownership** and **state-driven events**. Data is entered once by its authoritative owner and referenced downstream without duplicate data entry.

---

## 1. Shared Data Ownership Matrix

| Core Domain Object | Authoritative Owner Module | Downstream Consumers (Read / Reference Only) |
| :--- | :--- | :--- |
| **Applicant & Intake Docs** | Module 1 (Admissions) | Module 2 (SIS copies verified snapshot at enrollment), Module 6 (application fee) |
| **Student Master & Status** | Module 2 (SIS) | Modules 3, 4, 5, 6, 8, 9, 10, 11, 12 |
| **Org Structure, Courses, Rooms, Timetable** | Module 3 (Academics) | Modules 4 (session rosters), 5 (exam rooms/courses), 7 (faculty workload), 8 (lab bookings) |
| **Attendance Percentages** | Module 4 (Attendance) | Module 5 (exam eligibility), Module 10 (at-risk advising alerts), Module 12 (guardian notices) |
| **Grades, CGPA & Results** | Module 5 (Exams) | Module 2 (academic progression/graduation), Module 9 (placement cutoffs), Module 11 (NIRF/NAAC) |
| **Student Fee Ledger & Clearance** | Module 6 (Finance) | Module 1 (admission confirmation), Module 5 (exam no-dues), Module 2 (graduation no-dues), Module 8 (fines/hostel fees) |
| **Faculty / Staff Directory** | Module 7 (HR — minimal directory in MVP) | Module 3 (teaching assignment), Module 5 (invigilation), Module 11 (AISHE/NIRF PTR) |

---

## 2. Workflow 1 — End-to-End Student Lifecycle

Connects **Modules 1 → 6 → 2 → 3 → 4 → 5 → 2 (Alumni)**.

```mermaid
flowchart LR
    A["1. Applicant Submits Form (M1)"] --> B["2. Doc Verification (M1)"]
    B -->|Verified| C["3. Admission Approval & Offer (M1)"]
    B -->|Incomplete| A
    C --> D["4. Admission Fee Payment (M6)"]
    D -->|Confirmed| E["5. Student ID & SIS Record Created (M2)"]
    E --> F["6. Program, Dept & Portal Activated (M2)"]
    F --> G["7. Course Registration & Sectioning (M3)"]
    G --> H["8. Published Timetable (M3)"]
    H --> I["9. Session Attendance (M4)"]
    I --> J{"10. Exam Eligibility: Attendance & Fees (M5)"}
    J -->|Eligible / Approved Override| K["11. Exam & Marks Entry (M5)"]
    J -->|Ineligible| L["Remedial / Debarred Handling (M2/M5)"]
    K --> M["12. Moderation & Result Publication (M5)"]
    M --> N["13. Term Progression / Credit Audit (M2)"]
    N -->|More Terms| G
    N -->|Final Credits + No Dues| O["14. Graduation & Alumni Transition (M2)"]
```

### Key Handoff Rules (No Duplicate Entry)
- **M1 → M2**: Promoting an accepted applicant generates one atomic `Student` record, copies verified intake documents by storage reference (no re-upload), and creates the initial `StudentAccount` in M6.
- **M2 → M3**: Active students in a term enroll into offered courses; section assignments immediately populate faculty attendance rosters in M4.
- **M4 + M6 → M5**: Exam eligibility pulls live attendance % from M4 and fee-dues status from M6 automatically—eliminating manual paper "no-dues" stamps in MVP.
- **M5 → M2**: Publishing approved results triggers term GPA/CGPA and progression rules (Promoted / Probation / Backlog) in M2.

---

## 3. Workflow 2 — Academic Timetable Lifecycle

Connects **Modules 3 → 7 (Faculty Workload) → 8 (Rooms/Labs) → 4 (Attendance) → 12 (Notifications)**.

```mermaid
flowchart TD
    T1["1. Activate Academic Term & Calendar (M3)"] --> T2["2. Publish Term Course Offerings (M3)"]
    T2 --> T3["3. Allocate Faculty to Sections (M3/M7)"]
    T3 --> T4["4. Capture Faculty Availability & Room Inventory (M3/M8)"]
    T4 --> T5["5. Generate / Draft Timetable Version vN (M3)"]
    T5 --> T6{"6. Conflict Detection: Faculty, Room, Section Clashes"}
    T6 -->|Clash Detected| T5
    T6 -->|Zero Blocking Clashes| T7["7. Department Head Review (M3)"]
    T7 -->|Changes Needed| T5
    T7 -->|Approved| T8["8. Registrar / Admin Final Approval & Publish (M3)"]
    T8 --> T9["9. Notify Students & Faculty + Open Attendance Sessions (M12/M4)"]
```

### Integrity & Versioning Rules
- Editing a published timetable creates a **new draft version** (`v2`) rather than mutating live session history retroactively; past marked attendance stays bound to the historical session snapshot.
- Conflict detector blocks overlapping bookings for `(faculty_id, timeslot)`, `(room_id, timeslot)`, and `(section_id, timeslot)` within the same active date range.

---

## 4. Workflow 3 — Finance & Fee Collection Lifecycle

Connects **Modules 1/2 → 6 → 5/2 (Clearances) → External Accounting**.

```mermaid
flowchart LR
    F1["1. Enrollment / Term Promotion (M1/M2)"] --> F2["2. Auto-Assign Fee Structure Charges (M6)"]
    F2 --> F3["3. Student / Parent Initiates Payment (M6)"]
    F3 --> F4{"4. Gateway Webhook or Offline Bank Verification"}
    F4 -->|Failed / Pending| F3
    F4 -->|Verified Idempotently| F5["5. Post Credit to Append-Only Fee Ledger (M6)"]
    F5 --> F6["6. Generate Sequential Official Receipt PDF (M6)"]
    F6 --> F7["7. Update Real-Time Dues Status for Exams & Registration (M5/M2)"]
    F5 --> F8["8. Scheduled Reconciliation & Tally/Zoho Export (M6)"]
```

### Integrity Rules
- **Idempotency**: Payment gateway webhooks use provider transaction IDs + cryptographic signature validation so duplicate webhook deliveries never double-credit a student ledger.
- **No Silent Deletion**: Incorrect offline entries are corrected via a **Reversal / Debit Note** entry referencing the original receipt ID.

---

## 5. Workflow 4 — Examination & Result Publication Lifecycle

Connects **Modules 3 & 4 & 6 → 5 → 2 & 12**.

```mermaid
flowchart TD
    E1["1. Create Exam Cycle & Schedule (M5)"] --> E2["2. Student Exam Registration (M5)"]
    E2 --> E3["3. Automated Eligibility Check: M4 Attendance + M6 Fees"]
    E3 -->|Hold| E4["Controller / Registrar Auditable Override or Hold"]
    E3 -->|Pass| E5["4. Generate QR Hall Ticket & Room Seating Plan (M5)"]
    E4 -->|Override Approved| E5
    E5 --> E6["5. Assign Invigilators & Conduct Assessment (M5)"]
    E6 --> E7["6. Faculty / Evaluator Marks Entry (Draft)"]
    E7 --> E8["7. Second-Reviewer Verification"]
    E8 -->|Discrepancy| E7
    E8 -->|Verified| E9["8. Moderation & Grade Calculation"]
    E9 --> E10["9. Exam Controller & Registrar Formal Approval"]
    E10 --> E11["10. Atomic Result Publication + Immutable Audit Log"]
    E11 --> E12["11. Student Transcripts, M2 Progression & Notifications (M2/M12)"]
```

### Examination Governance Safeguards
- **Strict State Machine**: Marks cannot jump from `Draft` to `Published`; verification and formal approval gates are enforced server-side.
- **AI Isolation**: Any future AI assistant is read-only with respect to examinations and can never trigger `Verify`, `Moderate`, `Approve`, or `Publish`.
- **Revaluation Versioning (Phase 2)**: Post-publication adjustments append a new `ResultVersion` rather than overwriting the published record, preserving full legal traceability.
