# CampusOS — Open Questions, Decisions & Assumptions

This document prevents premature assumptions from silently turning into hard-coded constraints. Items below require explicit **Product Owner approval** or **Customer Discovery validation** before implementation.

---

## 1. Decisions Requiring Product Owner Approval

### Product & Market Decisions
| ID | Question | Options / Trade-offs | Current Working Recommendation |
| :--- | :--- | :--- | :--- |
| `OQ-P1` | **Initial Target Segment** | (A) Private / Deemed Universities vs. (B) Autonomous Colleges vs. (C) Affiliated Colleges | Investigate **Private Universities** as initial hypothesis during customer discovery; do not hard-code single-institution assumptions. |
| `OQ-P2` | **Academic Model Priority** | (A) Semester CBCS / NEP 2020 credit-based vs. (B) Annual / Trimester / Competency-based (Medical) | Build flexible `AcademicTerm` + configurable credit/grading rules for **Semester CBCS/NEP** in MVP. |
| `OQ-P3` | **Parent / Guardian Portal in MVP?** | (A) Defer to Phase 2 vs. (B) Include read-only MVP view | Keep optional per tenant policy; confirm in discovery whether Indian private universities expect guardian fee/attendance access on Day 1. |
| `OQ-P4` | **Desktop OS Experience Depth for Students/Faculty** | (A) Full Desktop OS for all roles vs. (B) Full Desktop Shell for Staff/Admin + streamlined Workspace/Mobile View for Students/Faculty | Validate via clickable prototype testing before building complex window dragging for occasional users. |
| `OQ-P5` | **Visual Palette & White-Labeling** | Keep proposed `#10182B / #2864E8 / #8264E8` default + tenant logo vs. full per-tenant primary color theming | Support tenant crest + light/dark mode first; restrict primary color overrides until accessibility contrast checks are automated. |

### Technical & Architectural Decisions (Linked to ADRs)
| ID | Question | Options / Trade-offs | ADR Reference |
| :--- | :--- | :--- | :--- |
| `OQ-T1` | **Backend Language Lock** | Python (`FastAPI`) vs. TypeScript (`NestJS`) | [ADR-002](../architecture/ARCHITECTURE_DECISIONS.md) (*Proposed: FastAPI*) |
| `OQ-T2` | **Multi-Tenant DB Model** | Shared schema + PostgreSQL RLS vs. Schema-per-tenant vs. Enterprise DB-per-tenant | [ADR-005](../architecture/ARCHITECTURE_DECISIONS.md) (*Requiring Approval: Shared + RLS*) |
| `OQ-T3` | **Hosting & Data Residency** | Multi-tenant India Cloud SaaS (`ap-south-1` / Indian provider) vs. Self-hosted on-premise university servers | Design containerized Docker deployment so SaaS is default while single-tenant VPC/on-prem remains technically feasible. |
| `OQ-T4` | **Payment Gateway Launch Partner(s)** | Razorpay vs. Cashfree vs. PayU vs. Bank-direct (HDFC/SBI) | Build `PaymentGatewayPort` adapter; confirm top 1–2 gateways used by interviewed universities. |
| `OQ-T5` | **Primary Accounting Export Target** | TallyPrime XML/CSV vs. Zoho Books API vs. Custom ERP journal CSV | Validate exact ledger voucher format with 3+ University Finance Officers ([ADR-010](../architecture/ARCHITECTURE_DECISIONS.md)). |
| `OQ-T6` | **Institutional OIDC & Email Provider Policy** | Google Workspace / Microsoft Entra ID OIDC vs. SAML; Amazon SES / Postmark / university SMTP for email verification & password resets | Architecture prepared (`user_credentials` provider columns + `ALLOW_SELF_REGISTRATION` / `REQUIRE_EMAIL_VERIFICATION` flags); confirm supported identity & email providers during discovery before `CAMPUSOS-007+`. |
| `OQ-T7` | **Distributed Auth Rate Limiting Store** | Reverse-proxy rate limiting (Nginx/Cloudflare) vs. Redis sliding window | Single-process in-memory rate limiter used in local foundation; approve Redis/edge deployment before scaling Uvicorn beyond 1 worker. |

---

## 2. Commercial, Regulatory & UX Assumptions Requiring Validation

| ID | Assumption | Risk If Wrong | How We Will Validate |
| :--- | :--- | :--- | :--- |
| `ASM-01` | Universities will adopt a browser-based Desktop OS UX and find multi-window workflows faster than multi-tab web ERPs. | Faculty/staff could perceive the Desktop Shell as unfamiliar or slower on small laptops. | Interactive UX usability sessions with 10+ real university staff across roles. |
| `ASM-02` | Indian universities prioritize connected Attendance → Fee → Exam Eligibility → Results enough to migrate off legacy/Excel workflows. | Institutions may resist switching core SIS/Exam due to migration fear and prefer starting with Admissions or Support only. | Discovery interviews with Registrars & Exam Controllers; test wedge-entry vs. full-core adoption appetite. |
| `ASM-03` | Standardized configurable rules (forms, fee templates, grading scales) cover 85%+ of private university variations without custom code forks. | Every university demands bespoke exam/grace-mark rules requiring custom scripts. | Collect real grading, attendance-shortage, and fee-installment rulebooks from 3–5 institutions during discovery. |
| `ASM-04` | Exporting structured Tally/Zoho journals satisfies Finance teams without building a full double-entry GL inside CampusOS. | Institutions without an existing Tally/accounting workflow might expect vendor/payroll GL inside CampusOS. | Finance Officer interviews (`OQ-T5`). |
| `ASM-05` | Universities can rely on manual/CSV attendance in MVP without demanding biometric/RFID hardware on Day 1. | Campuses heavily invested in biometric turnstiles may block adoption unless CSV/API hardware sync is prioritized to MVP. | HOD & IT Admin interviews (keeping facial/biometric capture excluded until DPIA/legal review). |
| `ASM-06` | DPDP Fourth Schedule educational exemptions cover standard academic/attendance processing inside CampusOS without complex minor-consent verification flows for 17-year-old UG entrants. | Legal counsel may require explicit verifiable guardian consent flows at admissions intake (`ADM-01`) for applicants under 18. | Mandatory review with Indian privacy legal counsel prior to live pilot. |

---

## 3. Explicit Non-Commitments (Do Not Assume Yet)

- **No committed commercial pricing tier or licensing model** (per-student vs. per-campus vs. tiered SaaS).
- **No commitment to build native iOS/Android apps** before validating responsive mobile web adoption.
- **No commitment to specific AI LLM vendor/hosting** (cloud API vs. self-hosted model) until post-MVP AI scoping and DPDP data-transfer review.
