# CampusOS

> **"One university. One connected platform. Complete institutional management."**

**CampusOS** is a greenfield, commercial-grade **University Management and Operations Platform** designed to unify academic, administrative, and campus operations inside a distinctive, browser-based **desktop operating environment**.

---

## Project Status

| Attribute | Current State |
| :--- | :--- |
| **Phase** | Phase 0 — Pre-Implementation Gate & Desktop Prototype (`CAMPUSOS-003` complete) |
| **Code Status** | Isolated clickable Desktop Experience Prototype in `prototype/` (sample data only; production ERP implementation not started) |
| **Target Market (Initial Hypothesis)** | Higher Educational Institutions (HEIs) in India, with multi-country localization readiness |
| **Architecture Style** | Modular Monolith (Proposed) with multi-tenant isolation |
| **Repository** | `https://github.com/HarshChaudhary-cyber/CampusOS.git` (`main`) |

---

## Product Vision Summary

Universities typically operate across disconnected "module islands"—one tool for admissions, spreadsheets for timetables, legacy forms for examinations, separate portals for fees, and manual registers for facilities. **CampusOS** replaces fragmented tools with:

1. **Connected Student & Academic Lifecycle**: Single source of truth from applicant intake to alumni records without duplicate data entry.
2. **CampusOS Desktop Experience**: A responsive, web-based desktop shell (System Bar, Dock, App Launcher, Multi-Window Manager, Workspaces, Campus Explorer, Universal Search) tailored for institutional productivity.
3. **Strict Backend Authorization**: Multi-tenant isolation, scope-aware RBAC, immutable audit trails for high-stakes actions (exams, finance), and DPDP-aware privacy controls.
4. **Future-Ready Intelligence**: Architecture prepared for a permission-aware AI assistant that respects institutional boundaries and never acts autonomously on official decisions.

---

## Documentation Index

### Product & Discovery
- [Product Vision](docs/product/PRODUCT_VISION.md) — Purpose, target personas, problem statements, value proposition, and differentiation hypotheses.
- [Product Requirements](docs/product/PRODUCT_REQUIREMENTS.md) — Functional requirements across all 12 modules and cross-cutting non-functional requirements.
- [User Roles & Permissions](docs/product/USER_ROLES_AND_PERMISSIONS.md) — 18 institutional roles, 7 permission scopes, RBAC matrix, and sensitive operation controls.
- [Core Workflows](docs/product/CORE_WORKFLOWS.md) — End-to-end connected workflows, state transitions, and shared data ownership.
- [MVP & Roadmap](docs/product/MVP_AND_ROADMAP.md) — MVP boundary, Phase 2/3/Future classification, dependencies, and acceptance goals.
- [Market Discovery](docs/product/MARKET_DISCOVERY.md) — Competitor analysis, Indian regulatory landscape, verified findings vs. hypotheses, and customer discovery plan.

### Architecture, Data & Security
- [System Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) — High-level system architecture, boundaries, and component overview.
- [Implementation Architecture](docs/architecture/IMPLEMENTATION_ARCHITECTURE.md) — Stack validation, 12-module Modular Monolith design, dependency rules, file/notification pipelines, and Final Decision Register.
- [Multi-Tenancy & Data Isolation](docs/architecture/MULTI_TENANCY_AND_DATA_ISOLATION.md) — Tenant context lifecycle, PostgreSQL RLS, PgBouncer pooling safety, DB roles, and negative isolation test suite.
- [API Design](docs/architecture/API_DESIGN.md) — REST `/api/v1` conventions, RFC 9457 errors, auth vs. authz flow, idempotency, and initial endpoint inventory.
- [Architecture Decisions (ADRs)](docs/architecture/ARCHITECTURE_DECISIONS.md) — Detailed architecture decision records and evaluated alternatives.
- [Conceptual Data Model](docs/architecture/CONCEPTUAL_DATA_MODEL.md) — Core domain entities, composite tenant keys, status machines, and immutability/soft-delete rules.
- [Security & Threat Model](docs/architecture/SECURITY_AND_THREAT_MODEL.md) — Threat analysis, pre-pilot security controls, Indian DPDP Act alignment, and open risks.
- [Testing & Quality Strategy](docs/architecture/TESTING_AND_QUALITY_STRATEGY.md) — 11-layer test matrix, merge-blocking CI gates, and technical security vs. legal boundaries.

### UI / UX
- [CampusOS Desktop Experience](docs/ui-ux/CAMPUSOS_DESKTOP_EXPERIENCE.md) — Desktop OS shell concept, components, role defaults, theming, and mobile behavior.
- [Frontend Desktop Architecture](docs/architecture/FRONTEND_DESKTOP_ARCHITECTURE.md) — Separation of Desktop Shell from business micro-apps, intents, accessibility, and prototype-validation plan.

### Project Governance & Discovery
- [Development Roadmap](docs/project/DEVELOPMENT_ROADMAP.md) — Engineering milestones, dependency sequence, and verification gates.
- [Implementation Readiness](docs/project/IMPLEMENTATION_READINESS.md) — First end-to-end vertical slice, testable release sequence, consistency audit, and pre-coding approvals.
- [Gate 0 Approval](docs/project/GATE_0_APPROVAL.md) — Architecture decision review, Final Decision Register, and Gate 0 blockers.
- [Desktop Prototype Evaluation](docs/project/DESKTOP_PROTOTYPE_EVALUATION.md) — Internal UX/task evaluation of the isolated Desktop Shell prototype.
- [University Discovery Interview Guide](docs/product/UNIVERSITY_DISCOVERY_INTERVIEW_GUIDE.md) — Stakeholder interview questions and recording template.
- [Open Questions & Assumptions](docs/project/OPEN_QUESTIONS_AND_ASSUMPTIONS.md) — Unresolved product/technical decisions and commercial assumptions awaiting validation.

---

## Desktop Experience Prototype (`prototype/`)

An **isolated, clickable UX prototype** lives in `prototype/` to validate the CampusOS desktop interface (Student, Faculty, and University Admin personas, workspaces, windowing, two-pane split snap, Universal Search, Notification/Control Centres, Light/Dark modes, and Mobile Shell) using sample data only.

### Run Locally
```bash
cd prototype
npm install
npm run dev
```
Open `http://localhost:3000` in a browser. Run quality checks with:
```bash
cd prototype
npm run lint
npm run typecheck
npm run build
```

---

## Non-Goals for `CAMPUSOS-001` – `CAMPUSOS-003`

- No production ERP backend, database migrations, authentication servers, or deployment infrastructure are included yet.
- The `prototype/` app uses local sample data only and is strictly isolated from future production business modules.
- No prior codebase or assumptions from SyncShift are reused.
- No claims of legal compliance, university approval, or market validation are made without authoritative verification, legal review, and stakeholder interviews.
