# CampusOS

> **"One university. One connected platform. Complete institutional management."**

**CampusOS** is a greenfield, commercial-grade **University Management and Operations Platform** designed to unify academic, administrative, and campus operations inside a distinctive, browser-based **desktop operating environment**.

---

## Project Status

| Attribute | Current State |
| :--- | :--- |
| **Phase** | Phase 0 — Product Discovery, Requirements & Architecture Blueprint (`CAMPUSOS-001`) |
| **Code Status** | Documentation & planning only (no application code, UI, or infrastructure deployed yet) |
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
- [System Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) — Modular monolith design, component boundaries, API/storage/job/notification architecture.
- [Architecture Decisions (ADRs)](docs/architecture/ARCHITECTURE_DECISIONS.md) — Evaluated technical choices labeled as *Proposed*, *Accepted*, or *Requiring Approval*.
- [Conceptual Data Model](docs/architecture/CONCEPTUAL_DATA_MODEL.md) — Core domain entities, relationships, ownership boundaries, and tenant keys.
- [Security & Threat Model](docs/architecture/SECURITY_AND_THREAT_MODEL.md) — Threat analysis, pre-pilot security controls, Indian DPDP Act alignment, and open risks.

### UI / UX
- [CampusOS Desktop Experience](docs/ui-ux/CAMPUSOS_DESKTOP_EXPERIENCE.md) — Desktop OS shell specification, windowing, workspaces, role defaults, theming, and mobile behavior.

### Project Governance
- [Development Roadmap](docs/project/DEVELOPMENT_ROADMAP.md) — Engineering milestones, dependency sequence, and verification gates.
- [Open Questions & Assumptions](docs/project/OPEN_QUESTIONS_AND_ASSUMPTIONS.md) — Unresolved product/technical decisions and commercial assumptions awaiting validation.

---

## Non-Goals for `CAMPUSOS-001`

- No application source code, UI scaffolds, database migrations, or container infrastructure are included in this phase.
- No prior codebase or assumptions from SyncShift are reused.
- No claims of legal compliance or market validation are made without authoritative verification and stakeholder interviews.
