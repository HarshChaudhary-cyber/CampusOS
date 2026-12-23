# CampusOS — University Discovery Interview Guide

> **Status**: Prepared for `R0` Customer Discovery — **No interviews have been conducted yet and no responses are recorded.** Do not assume commercial viability or product-market fit until interviews are completed across multiple institutions.

---

## 1. Discovery Objectives

1. Identify acute, budget-backed administrative pain points across Indian universities (and evaluate whether private universities are a viable initial beachhead).
2. Validate existing ERP complaints, "shadow spreadsheet" habits, and must-have Day-1 integrations (Payment Gateways, TallyPrime/Zoho Books, OIDC SSO, DLT SMS, AISHE/NAAC/NIRF/ABC).
3. Understand university procurement, security/data-residency expectations, and budget ownership.
4. Test acceptance of the **CampusOS Desktop Experience Prototype** (`prototype/`) across desktop and mobile workflows.

---

## 2. Role-Specific Interview Questions

### A. University Administrators (VC Office / Pro-VC / IT Director / Dean)
1. What are the top 3 operational bottlenecks across departments right now?
2. How is your current ERP/SIS hosted (cloud SaaS vs on-premise), and what data-residency or IT security requirements are mandatory (e.g., India-region hosting, VAPT, SSO, backups)?
3. Who owns the software budget, and what does your procurement/tendering/pilot approval process look like (timeline, committees, legal/DPDP review)?
4. Would you consider replacing core SIS/Exam systems at once, or prefer piloting one wedge workflow (e.g., Admissions or Timetable/Attendance) first?

### B. Registrars & Academic Administrators
1. Walk us through how an admitted student's record flows from Admission Intake → Student ID → Course Registration → Exam Eligibility → Graduation. Where does manual re-entry or Excel bridging happen today?
2. What takes the most staff hours during **AISHE, NIRF, NAAC (Binary/MBGL), and ABC/APAAR** reporting cycles?
3. What configurable academic rules (CBCS credits, detention/promotion, attendance shortage overrides) cause the most pain in your current software?
4. *Prototype Check*: Show the CampusOS **Admissions/SIS + Academics Two-Pane Split**—does comparing records side-by-side in one web desktop help or complicate your daily work?

### C. Faculty Members (Professors / HODs)
1. How do you currently mark daily/class attendance and submit internal assessment marks? How many clicks/seconds does it take?
2. What makes faculty abandon an ERP and revert to personal Excel sheets?
3. How do you handle post-deadline attendance corrections and timetable clashes today?
4. *Prototype Check*: Test **Quick Attendance Marking** and **Class Roster** on both Laptop and Mobile—would you use the CampusOS Desktop widget vs. Mobile view in class?

### D. Students (UG / PG / PhD)
1. Which 3 portal tasks frustrate you most today (checking timetable, attendance %, paying fees, downloading hall tickets/receipts, raising support tickets)?
2. What percentage of your university portal usage happens on a smartphone vs. a laptop?
3. When attendance or fee holds block exam eligibility, how clearly and early are you notified?
4. *Prototype Check*: Test **MobileShell** (`Home → Timetable / Attendance / Notices`)—is anything confusing or hidden?

### E. Cross-Cutting Software, Finance & Integration Probes
1. What software tools sit alongside your ERP today (e.g., TallyPrime, Zoho Books, Moodle/Google Classroom, Razorpay/BillDesk, biometric devices, SMS providers)?
2. If CampusOS handles the student fee sub-ledger and exports structured Tally/Zoho vouchers instead of replacing institutional accounting, does that fit your Finance team's workflow?
3. What support failures or upgrade breakages have you experienced with incumbent ERP vendors?

---

## 3. Structured Interview Recording Template

Copy this template per interview (never fabricate or extrapolate answers):

```markdown
## Interview Record: [INT-YYYY-MM-DD-01]
- **Date & Duration**: 
- **Institution Type**: [ ] Private Univ [ ] Deemed [ ] State/Public [ ] Autonomous College
- **Approximate Student Strength**: 
- **Stakeholder Role**: [ ] Admin [ ] Registrar [ ] Exam Controller [ ] Faculty/HOD [ ] Finance [ ] Student [ ] IT
- **Current ERP / Tools Used**: 

### 1. Observed Workflow Pain Points (Exact Quotes / Facts)
- 

### 2. Shadow Systems & Manual Workarounds
- 

### 3. Mandatory Integrations & Data Residency Requirements
- Accounting: 
- Payments: 
- Identity / LMS / Statutory (ABC/NAD/AISHE): 
- Hosting / Security / DPDP Constraints: 

### 4. Procurement, Budget Owner & Buying Timeline
- Budget Holder: 
- Approval Steps: 

### 5. Desktop Prototype Feedback (Observed Behavior Only)
- Tasks Tested: [ ] Timetable [ ] Attendance [ ] Roster [ ] Academic Split [ ] Search [ ] Mobile
- Friction Observed: 
- Preferred Mode: [ ] Floating Windows [ ] Auto-Maximized Workspaces [ ] Mobile-First

### 6. Follow-Up & Artifacts Requested (e.g., sample rulebooks, fee/Tally export formats)
- 
```
