"use client";

import React, { useState } from "react";
import {
  CompensationInterval,
  DriveStatus,
  EmployerItem,
  InterviewMode,
  InterviewOutcome,
  InterviewStageItem,
  InterviewStageType,
  InterviewStatus,
  OpportunityStatus,
  PlacementApplicationItem,
  PlacementAuditEventItem,
  PlacementDriveItem,
  PlacementInterviewItem,
  PlacementOfferItem,
  PlacementOpportunityItem,
  PlacementOpportunityType,
  PlacementOutcomeItem,
  PlacementSummaryResponse,
  PlacementWorkMode,
  ProgramItem,
} from "@/types/api";
import { EmptyState } from "@/components/ui/StatusStates";

interface PlacementStaffViewsProps {
  section:
    | "overview"
    | "employers"
    | "opportunities"
    | "drives"
    | "applications"
    | "interviews"
    | "offers"
    | "reports";
  busy: boolean;
  canManageEmployers: boolean;
  canViewEmployerContacts: boolean;
  canManageOpportunities: boolean;
  canManageDrives: boolean;
  canEvaluateEligibility: boolean;
  canReviewApplications: boolean;
  canManageInterviews: boolean;
  canManageOffers: boolean;
  canVerifyOutcomes: boolean;
  summary: PlacementSummaryResponse | null;
  employers: EmployerItem[];
  opportunities: PlacementOpportunityItem[];
  drives: PlacementDriveItem[];
  applications: PlacementApplicationItem[];
  interviews: PlacementInterviewItem[];
  offers: PlacementOfferItem[];
  outcomes: PlacementOutcomeItem[];
  auditEvents: PlacementAuditEventItem[];
  programs: ProgramItem[];
  stagesByOpp: Record<string, InterviewStageItem[]>;
  onLoadStages: (oppId: string) => void;
  onCreateEmployer: (payload: {
    name: string;
    industry: string;
    website?: string | null;
    business_email?: string | null;
    business_phone?: string | null;
    city?: string | null;
  }) => void;
  onCreateContact: (
    employerId: string,
    payload: { full_name: string; designation?: string | null; email?: string | null; phone?: string | null; is_primary?: boolean }
  ) => void;
  onCreateOpportunity: (payload: {
    employer_id: string;
    title: string;
    description?: string | null;
    opportunity_type: PlacementOpportunityType;
    work_mode: PlacementWorkMode;
    location?: string | null;
    eligible_program_ids: string[];
    min_cgpa?: string | null;
    compensation_amount?: string | null;
    compensation_currency?: string | null;
    compensation_interval: CompensationInterval;
    vacancy_count?: number | null;
    applications_open_at: string;
    applications_close_at: string;
  }) => void;
  onTransitionOpportunity: (oppId: string, target: OpportunityStatus) => void;
  onCreateDrive: (payload: {
    employer_id?: string | null;
    name: string;
    application_open_at: string;
    application_close_at: string;
    instructions?: string | null;
    opportunity_ids: string[];
  }) => void;
  onTransitionDrive: (driveId: string, target: DriveStatus) => void;
  onVerifyAppEligibility: (appId: string, status: "eligible" | "ineligible", notes: string) => void;
  onReviewApplication: (
    appId: string,
    appNumber: string,
    target: "shortlisted" | "rejected" | "selected",
    reason: string,
    staffNotes: string
  ) => void;
  onCreateStage: (payload: {
    opportunity_id: string;
    stage_order: number;
    name: string;
    stage_type: InterviewStageType;
  }) => void;
  onScheduleInterview: (payload: {
    application_id: string;
    stage_id: string;
    interviewer_name?: string | null;
    scheduled_start_at: string;
    scheduled_end_at: string;
    mode: InterviewMode;
    location_or_instructions?: string | null;
    student_instructions?: string | null;
    staff_notes?: string | null;
  }) => void;
  onUpdateInterview: (
    interviewId: string,
    payload: { status?: InterviewStatus; outcome?: InterviewOutcome; staff_notes?: string | null }
  ) => void;
  onCreateOffer: (payload: {
    application_id: string;
    compensation_amount?: string | null;
    compensation_currency?: string | null;
    compensation_interval: CompensationInterval;
    offer_date: string;
    response_deadline: string;
    offer_terms_summary?: string | null;
  }) => void;
  onVerifyOutcome: (payload: {
    offer_id: string;
    joining_date?: string | null;
    verification_notes?: string | null;
  }) => void;
}

function fmtLabel(val: string): string {
  return val.replace(/_/g, " ").replace(/\b\w/g, (m) => m.toUpperCase());
}

export function PlacementStaffViews({
  section,
  busy,
  canManageEmployers,
  canViewEmployerContacts,
  canManageOpportunities,
  canManageDrives,
  canEvaluateEligibility,
  canReviewApplications,
  canManageInterviews,
  canManageOffers,
  canVerifyOutcomes,
  summary,
  employers,
  opportunities,
  drives,
  applications,
  interviews,
  offers,
  outcomes,
  auditEvents,
  programs,
  stagesByOpp,
  onLoadStages,
  onCreateEmployer,
  onCreateContact,
  onCreateOpportunity,
  onTransitionOpportunity,
  onCreateDrive,
  onTransitionDrive,
  onVerifyAppEligibility,
  onReviewApplication,
  onCreateStage,
  onScheduleInterview,
  onUpdateInterview,
  onCreateOffer,
  onVerifyOutcome,
}: PlacementStaffViewsProps) {
  // Employer form state
  const [empName, setEmpName] = useState("");
  const [empIndustry, setEmpIndustry] = useState("Software & Cloud");
  const [empEmail, setEmpEmail] = useState("");
  const [empPhone, setEmpPhone] = useState("");
  const [empCity, setEmpCity] = useState("");
  const [contactEmployerId, setContactEmployerId] = useState("");
  const [contactName, setContactName] = useState("");
  const [contactRole, setContactRole] = useState("University Recruiter");
  const [contactEmail, setContactEmail] = useState("");

  // Opportunity form state
  const [oppEmpId, setOppEmpId] = useState("");
  const [oppTitle, setOppTitle] = useState("");
  const [oppType, setOppType] = useState<PlacementOpportunityType>("full_time");
  const [oppMode, setOppMode] = useState<PlacementWorkMode>("hybrid");
  const [oppLocation, setOppLocation] = useState("Bengaluru");
  const [oppProgId, setOppProgId] = useState("");
  const [oppMinCgpa, setOppMinCgpa] = useState("");
  const [oppCompAmt, setOppCompAmt] = useState("1200000");
  const [oppCompCur, setOppCompCur] = useState("INR");
  const [oppCompInt, setOppCompInt] = useState<CompensationInterval>("annual");
  const [oppVacancy, setOppVacancy] = useState("2");
  const [oppOpenAt, setOppOpenAt] = useState(() =>
    new Date(Date.now() - 3600_000).toISOString().slice(0, 16)
  );
  const [oppCloseAt, setOppCloseAt] = useState(() =>
    new Date(Date.now() + 14 * 86400_000).toISOString().slice(0, 16)
  );

  // Drive form state
  const [drvEmpId, setDrvEmpId] = useState("");
  const [drvName, setDrvName] = useState("");
  const [drvOppId, setDrvOppId] = useState("");
  const [drvInstructions, setDrvInstructions] = useState("");
  const [drvOpenAt, setDrvOpenAt] = useState(() =>
    new Date(Date.now() - 3600_000).toISOString().slice(0, 16)
  );
  const [drvCloseAt, setDrvCloseAt] = useState(() =>
    new Date(Date.now() + 10 * 86400_000).toISOString().slice(0, 16)
  );

  // Review state
  const [reviewReasons, setReviewReasons] = useState<Record<string, string>>({});
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});

  // Stage & Interview form state
  const [stgOppId, setStgOppId] = useState("");
  const [stgOrder, setStgOrder] = useState("1");
  const [stgName, setStgName] = useState("Technical Interview");
  const [stgType, setStgType] = useState<InterviewStageType>("technical");
  const [ivAppId, setIvAppId] = useState("");
  const [ivStageId, setIvStageId] = useState("");
  const [ivInterviewer, setIvInterviewer] = useState("Campus Hiring Panel");
  const [ivMode, setIvMode] = useState<InterviewMode>("in_person");
  const [ivLocation, setIvLocation] = useState("Placement Seminar Hall 1");
  const [ivStart, setIvStart] = useState(() =>
    new Date(Date.now() + 86400_000).toISOString().slice(0, 16)
  );
  const [ivEnd, setIvEnd] = useState(() =>
    new Date(Date.now() + 86400_000 + 3600_000).toISOString().slice(0, 16)
  );
  const [ivStaffNote, setIvStaffNote] = useState("");

  // Offer & Outcome form state
  const [offAppId, setOffAppId] = useState("");
  const [offAmt, setOffAmt] = useState("1200000");
  const [offCur, setOffCur] = useState("INR");
  const [offInt, setOffInt] = useState<CompensationInterval>("annual");
  const [offDate, setOffDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [offDeadline, setOffDeadline] = useState(() =>
    new Date(Date.now() + 7 * 86400_000).toISOString().slice(0, 10)
  );
  const [offSummary, setOffSummary] = useState("Standard full-time graduate offer.");

  if (section === "overview") {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {[
            { label: "Active Employers", value: summary?.active_employers ?? employers.length },
            { label: "Open Opportunities", value: summary?.open_opportunities ?? 0 },
            { label: "Active Drives", value: summary?.active_drives ?? 0 },
            { label: "Total Applications", value: summary?.total_applications ?? applications.length },
            { label: "Shortlisted", value: summary?.shortlisted_applications ?? 0 },
            { label: "Offers Issued", value: summary?.offers_issued ?? offers.length },
            { label: "Offers Accepted", value: summary?.offers_accepted ?? 0 },
            {
              label: "Verified Placements",
              value: (summary?.verified_placements ?? 0) + (summary?.verified_internships ?? 0),
            },
          ].map((card) => (
            <div
              key={card.label}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]"
            >
              <div className="text-[11px] font-semibold text-[var(--campus-muted)]">
                {card.label}
              </div>
              <div className="text-xl font-bold mt-1">{card.value}</div>
            </div>
          ))}
        </div>

        <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
          <h3 className="text-sm font-bold">Placement Workflow Governance</h3>
          <p className="text-xs text-[var(--campus-muted)]">
            Track partner employers, publish opportunities &amp; placement drives, evaluate student
            eligibility against authoritative SIS &amp; Examination records, manage interviews,
            issue offers with concurrency-safe vacancy limits, and verify final outcomes.
          </p>
        </div>
      </div>
    );
  }

  if (section === "employers") {
    return (
      <div className="space-y-4">
        {canManageEmployers && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                onCreateEmployer({
                  name: empName,
                  industry: empIndustry,
                  business_email: empEmail || null,
                  business_phone: empPhone || null,
                  city: empCity || null,
                });
                setEmpName("");
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
            >
              <h3 className="text-sm font-bold">Add Partner Employer</h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input
                  type="text"
                  required
                  aria-label="Employer name"
                  value={empName}
                  onChange={(e) => setEmpName(e.target.value)}
                  placeholder="Employer name (e.g. Acme Cloud Labs)"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  required
                  aria-label="Employer industry"
                  value={empIndustry}
                  onChange={(e) => setEmpIndustry(e.target.value)}
                  placeholder="Industry"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="email"
                  aria-label="Employer business email"
                  value={empEmail}
                  onChange={(e) => setEmpEmail(e.target.value)}
                  placeholder="Business email"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  aria-label="Employer city"
                  value={empCity}
                  onChange={(e) => setEmpCity(e.target.value)}
                  placeholder="City"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  aria-label="Employer business phone"
                  value={empPhone}
                  onChange={(e) => setEmpPhone(e.target.value)}
                  placeholder="Business phone"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs sm:col-span-2"
                />
              </div>
              <button
                type="submit"
                disabled={busy}
                className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Create Employer
              </button>
            </form>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!contactEmployerId) return;
                onCreateContact(contactEmployerId, {
                  full_name: contactName,
                  designation: contactRole || null,
                  email: contactEmail || null,
                  is_primary: true,
                });
                setContactName("");
                setContactEmail("");
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
            >
              <h3 className="text-sm font-bold">Add Recruiter Contact</h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <select
                  aria-label="Select employer for contact"
                  value={contactEmployerId}
                  onChange={(e) => setContactEmployerId(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs sm:col-span-2"
                >
                  <option value="">Select employer...</option>
                  {employers.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.employer_code} — {emp.name}
                    </option>
                  ))}
                </select>
                <input
                  type="text"
                  required
                  aria-label="Contact full name"
                  value={contactName}
                  onChange={(e) => setContactName(e.target.value)}
                  placeholder="Contact full name"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  aria-label="Contact designation"
                  value={contactRole}
                  onChange={(e) => setContactRole(e.target.value)}
                  placeholder="Designation"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="email"
                  aria-label="Contact email"
                  value={contactEmail}
                  onChange={(e) => setContactEmail(e.target.value)}
                  placeholder="Recruiter email"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs sm:col-span-2"
                />
              </div>
              <button
                type="submit"
                disabled={busy || !contactEmployerId}
                className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Add Contact
              </button>
            </form>
          </div>
        )}

        {employers.length === 0 ? (
          <EmptyState
            title="No Employers Registered"
            description="Create an institutional employer partner to start publishing placement opportunities."
          />
        ) : (
          <div className="space-y-2.5">
            {employers.map((emp) => (
              <div
                key={emp.id}
                className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-1.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="text-xs font-mono text-[var(--campus-muted)] mr-2">
                      {emp.employer_code}
                    </span>
                    <span className="text-sm font-bold">{emp.name}</span>
                    <span className="text-xs text-[var(--campus-muted)] ml-2">
                      · {emp.industry}
                    </span>
                  </div>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-700 text-white">
                    {fmtLabel(emp.status)}
                  </span>
                </div>
                {canViewEmployerContacts && emp.contacts.length > 0 && (
                  <div className="text-xs text-[var(--campus-muted)]">
                    Contacts:{" "}
                    {emp.contacts
                      .map((c) => `${c.full_name}${c.email ? ` (${c.email})` : ""}`)
                      .join(", ")}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  if (section === "opportunities") {
    return (
      <div className="space-y-4">
        {canManageOpportunities && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!oppEmpId) return;
              onCreateOpportunity({
                employer_id: oppEmpId,
                title: oppTitle,
                opportunity_type: oppType,
                work_mode: oppMode,
                location: oppLocation || null,
                eligible_program_ids: oppProgId ? [oppProgId] : [],
                min_cgpa: oppMinCgpa || null,
                compensation_amount: oppCompInt === "unpaid" ? null : oppCompAmt || null,
                compensation_currency: oppCompInt === "unpaid" ? null : oppCompCur || null,
                compensation_interval: oppCompInt,
                vacancy_count: oppVacancy ? Number(oppVacancy) : null,
                applications_open_at: new Date(oppOpenAt).toISOString(),
                applications_close_at: new Date(oppCloseAt).toISOString(),
              });
              setOppTitle("");
            }}
            className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-3"
          >
            <h3 className="text-sm font-bold">Create Placement Opportunity</h3>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
              <select
                aria-label="Opportunity employer"
                required
                value={oppEmpId}
                onChange={(e) => setOppEmpId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">Select employer...</option>
                {employers
                  .filter((e) => e.status === "active")
                  .map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.name}
                    </option>
                  ))}
              </select>
              <input
                type="text"
                required
                aria-label="Opportunity title"
                value={oppTitle}
                onChange={(e) => setOppTitle(e.target.value)}
                placeholder="Role title (e.g. Software Engineer)"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <select
                aria-label="Opportunity type"
                value={oppType}
                onChange={(e) => setOppType(e.target.value as PlacementOpportunityType)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="full_time">Full-time Employment</option>
                <option value="internship">Internship</option>
                <option value="graduate_trainee">Graduate Trainee</option>
              </select>
              <select
                aria-label="Eligible program restriction"
                value={oppProgId}
                onChange={(e) => setOppProgId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">All Academic Programs</option>
                {programs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.code} — {p.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Work mode"
                value={oppMode}
                onChange={(e) => setOppMode(e.target.value as PlacementWorkMode)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="hybrid">Hybrid</option>
                <option value="onsite">Onsite</option>
                <option value="remote">Remote</option>
              </select>
              <input
                type="text"
                aria-label="Opportunity location"
                value={oppLocation}
                onChange={(e) => setOppLocation(e.target.value)}
                placeholder="Location"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="number"
                min="1"
                aria-label="Vacancy count"
                value={oppVacancy}
                onChange={(e) => setOppVacancy(e.target.value)}
                placeholder="Vacancies"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="number"
                step="0.01"
                aria-label="Compensation amount"
                value={oppCompAmt}
                onChange={(e) => setOppCompAmt(e.target.value)}
                placeholder="Compensation"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <div className="flex gap-2">
                <input
                  type="text"
                  maxLength={3}
                  aria-label="Compensation currency"
                  value={oppCompCur}
                  onChange={(e) => setOppCompCur(e.target.value.toUpperCase())}
                  placeholder="INR"
                  className="w-20 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <select
                  aria-label="Compensation interval"
                  value={oppCompInt}
                  onChange={(e) => setOppCompInt(e.target.value as CompensationInterval)}
                  className="flex-1 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="annual">Annual</option>
                  <option value="monthly">Monthly</option>
                  <option value="unpaid">Unpaid</option>
                </select>
              </div>
              <input
                type="datetime-local"
                aria-label="Applications open at"
                value={oppOpenAt}
                onChange={(e) => setOppOpenAt(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="datetime-local"
                aria-label="Applications close at"
                value={oppCloseAt}
                onChange={(e) => setOppCloseAt(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="number"
                step="0.1"
                min="0"
                max="10"
                aria-label="Minimum CGPA optional"
                value={oppMinCgpa}
                onChange={(e) => setOppMinCgpa(e.target.value)}
                placeholder="Min CGPA (optional, triggers manual review)"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
            </div>
            <button
              type="submit"
              disabled={busy || !oppEmpId}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              Create Draft Opportunity
            </button>
          </form>
        )}

        <div className="space-y-2.5">
          {opportunities.map((opp) => (
            <div
              key={opp.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-3"
            >
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-mono text-[var(--campus-muted)]">
                    {opp.opportunity_code}
                  </span>
                  <span className="text-sm font-bold">{opp.title}</span>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                    {fmtLabel(opp.status)}
                  </span>
                </div>
                <div className="text-xs text-[var(--campus-muted)]">
                  {opp.employer_name} · {fmtLabel(opp.opportunity_type)} · Accepted:{" "}
                  {opp.accepted_count}/{opp.vacancy_count ?? "∞"} · Criteria v{opp.criteria_version}
                </div>
              </div>
              {canManageOpportunities && (
                <div className="flex flex-wrap gap-2">
                  {opp.status === "draft" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onTransitionOpportunity(opp.id, "open")}
                      className="px-3 py-1 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Open Opportunity
                    </button>
                  )}
                  {opp.status === "open" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onTransitionOpportunity(opp.id, "closed")}
                      className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Close Opportunity
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (section === "drives") {
    return (
      <div className="space-y-4">
        {canManageDrives && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              onCreateDrive({
                employer_id: drvEmpId || null,
                name: drvName,
                application_open_at: new Date(drvOpenAt).toISOString(),
                application_close_at: new Date(drvCloseAt).toISOString(),
                instructions: drvInstructions || null,
                opportunity_ids: drvOppId ? [drvOppId] : [],
              });
              setDrvName("");
            }}
            className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
          >
            <h3 className="text-sm font-bold">Create Placement Drive</h3>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              <input
                type="text"
                required
                aria-label="Drive name"
                value={drvName}
                onChange={(e) => setDrvName(e.target.value)}
                placeholder="Drive name (e.g. Spring Campus Drive 2027)"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <select
                aria-label="Drive employer optional"
                value={drvEmpId}
                onChange={(e) => setDrvEmpId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">All / Multi-Employer Drive</option>
                {employers.map((emp) => (
                  <option key={emp.id} value={emp.id}>
                    {emp.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Link opportunity to drive"
                value={drvOppId}
                onChange={(e) => setDrvOppId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">Select linked opportunity...</option>
                {opportunities.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.opportunity_code} — {o.title}
                  </option>
                ))}
              </select>
              <input
                type="text"
                aria-label="Drive instructions"
                value={drvInstructions}
                onChange={(e) => setDrvInstructions(e.target.value)}
                placeholder="Candidate instructions"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="datetime-local"
                aria-label="Drive open at"
                value={drvOpenAt}
                onChange={(e) => setDrvOpenAt(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="datetime-local"
                aria-label="Drive close at"
                value={drvCloseAt}
                onChange={(e) => setDrvCloseAt(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
            </div>
            <button
              type="submit"
              disabled={busy}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              Create Draft Drive
            </button>
          </form>
        )}

        <div className="space-y-2.5">
          {drives.map((drv) => (
            <div
              key={drv.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
            >
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-mono text-[var(--campus-muted)]">
                    {drv.drive_code}
                  </span>
                  <span className="text-sm font-bold">{drv.name}</span>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                    {fmtLabel(drv.status)}
                  </span>
                </div>
                <div className="text-xs text-[var(--campus-muted)]">
                  Linked Roles: {drv.opportunities.map((o) => o.title).join(", ") || "None"}
                </div>
              </div>
              {canManageDrives && (
                <div className="flex flex-wrap gap-2">
                  {(drv.status === "draft" || drv.status === "scheduled") && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onTransitionDrive(drv.id, "open")}
                      className="px-3 py-1 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Open Drive
                    </button>
                  )}
                  {drv.status === "open" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onTransitionDrive(drv.id, "completed")}
                      className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Complete Drive
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (section === "applications") {
    return (
      <div className="space-y-3">
        <h3 className="text-sm font-bold">Student Placement Applications ({applications.length})</h3>
        {applications.length === 0 ? (
          <EmptyState
            title="No Applications Submitted"
            description="Student applications in your institutional scope will appear here for eligibility verification and shortlisting."
          />
        ) : (
          applications.map((app) => (
            <div
              key={app.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-xs font-mono text-[var(--campus-muted)] mr-2">
                    {app.application_number}
                  </span>
                  <span className="text-sm font-bold">
                    {app.student_name} ({app.student_number})
                  </span>
                  <span className="text-xs text-[var(--campus-muted)] ml-2">
                    · {app.department_code}/{app.program_code} · {app.opportunity_title}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                    {fmtLabel(app.status)}
                  </span>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold border border-[var(--campus-border)]">
                    Eligibility:{" "}
                    {app.eligibility_status === "eligible"
                      ? "Verified Eligible"
                      : app.eligibility_status === "requires_review"
                        ? "Pending Staff Verification"
                        : "Not Eligible"}
                  </span>
                </div>
              </div>

              {app.eligibility_status === "requires_review" && canEvaluateEligibility && (
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onVerifyAppEligibility(
                        app.id,
                        "eligible",
                        "Manually verified academic record by placement officer."
                      )
                    }
                    className="px-2.5 py-1 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                  >
                    Approve Manual Eligibility
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onVerifyAppEligibility(
                        app.id,
                        "ineligible",
                        "Did not meet manual academic cutoff check."
                      )
                    }
                    className="px-2.5 py-1 rounded-lg border border-rose-700 text-rose-700 text-xs font-semibold cursor-pointer disabled:opacity-50"
                  >
                    Mark Ineligible
                  </button>
                </div>
              )}

              {canReviewApplications &&
                ["submitted", "shortlisted"].includes(app.status) && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2 pt-1">
                    <input
                      type="text"
                      aria-label={`Decision reason for ${app.application_number}`}
                      value={reviewReasons[app.id] ?? ""}
                      onChange={(e) =>
                        setReviewReasons((p) => ({ ...p, [app.id]: e.target.value }))
                      }
                      placeholder="Shortlist / selection / rejection reason..."
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    />
                    <input
                      type="text"
                      aria-label={`Staff review notes for ${app.application_number}`}
                      value={reviewNotes[app.id] ?? ""}
                      onChange={(e) =>
                        setReviewNotes((p) => ({ ...p, [app.id]: e.target.value }))
                      }
                      placeholder="Internal staff-only evaluation notes..."
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    />
                    <div className="flex flex-wrap gap-2 md:col-span-2">
                      {app.status === "submitted" && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            onReviewApplication(
                              app.id,
                              app.application_number,
                              "shortlisted",
                              reviewReasons[app.id] || "Shortlisted after initial screening",
                              reviewNotes[app.id] || ""
                            )
                          }
                          className="px-3 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                        >
                          Shortlist
                        </button>
                      )}
                      {app.status === "shortlisted" && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            onReviewApplication(
                              app.id,
                              app.application_number,
                              "selected",
                              reviewReasons[app.id] || "Selected after employer interviews",
                              reviewNotes[app.id] || ""
                            )
                          }
                          className="px-3 py-1 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                        >
                          Mark Selected
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          onReviewApplication(
                            app.id,
                            app.application_number,
                            "rejected",
                            reviewReasons[app.id] || "Not selected in this round",
                            reviewNotes[app.id] || ""
                          )
                        }
                        className="px-3 py-1 rounded-lg border border-rose-700 text-rose-700 text-xs font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                )}
            </div>
          ))
        )}
      </div>
    );
  }

  if (section === "interviews") {
    const selectedIvApp = applications.find((a) => a.id === ivAppId) ?? null;
    const availableStages = selectedIvApp ? stagesByOpp[selectedIvApp.opportunity_id] ?? [] : [];
    return (
      <div className="space-y-4">
        {canManageInterviews && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!stgOppId) return;
                onCreateStage({
                  opportunity_id: stgOppId,
                  stage_order: Number(stgOrder) || 1,
                  name: stgName,
                  stage_type: stgType,
                });
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
            >
              <h3 className="text-sm font-bold">Configure Interview Stage</h3>
              <select
                aria-label="Opportunity for interview stage"
                required
                value={stgOppId}
                onChange={(e) => {
                  setStgOppId(e.target.value);
                  if (e.target.value) onLoadStages(e.target.value);
                }}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">Select opportunity...</option>
                {opportunities.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.opportunity_code} — {o.title}
                  </option>
                ))}
              </select>
              <div className="grid grid-cols-3 gap-2">
                <input
                  type="number"
                  min="1"
                  aria-label="Stage order"
                  value={stgOrder}
                  onChange={(e) => setStgOrder(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  required
                  aria-label="Stage name"
                  value={stgName}
                  onChange={(e) => setStgName(e.target.value)}
                  placeholder="Stage name"
                  className="col-span-2 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <select
                aria-label="Stage type"
                value={stgType}
                onChange={(e) => setStgType(e.target.value as InterviewStageType)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="technical">Technical Interview</option>
                <option value="screening">Screening</option>
                <option value="aptitude_test">Aptitude Test</option>
                <option value="hr">HR Round</option>
                <option value="panel">Final Panel</option>
              </select>
              <button
                type="submit"
                disabled={busy || !stgOppId}
                className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Add Interview Stage
              </button>
            </form>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!ivAppId || !ivStageId) return;
                onScheduleInterview({
                  application_id: ivAppId,
                  stage_id: ivStageId,
                  interviewer_name: ivInterviewer || null,
                  scheduled_start_at: new Date(ivStart).toISOString(),
                  scheduled_end_at: new Date(ivEnd).toISOString(),
                  mode: ivMode,
                  location_or_instructions: ivLocation || null,
                  student_instructions: "Bring university ID card.",
                  staff_notes: ivStaffNote || null,
                });
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
            >
              <h3 className="text-sm font-bold">Schedule Candidate Interview</h3>
              <select
                aria-label="Shortlisted application"
                required
                value={ivAppId}
                onChange={(e) => {
                  const id = e.target.value;
                  setIvAppId(id);
                  setIvStageId("");
                  const app = applications.find((a) => a.id === id);
                  if (app) onLoadStages(app.opportunity_id);
                }}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">Select shortlisted application...</option>
                {applications
                  .filter((a) => ["submitted", "shortlisted", "selected"].includes(a.status))
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.application_number} — {a.student_name} ({a.opportunity_title})
                    </option>
                  ))}
              </select>
              <select
                aria-label="Interview stage"
                required
                value={ivStageId}
                onChange={(e) => setIvStageId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">Select stage...</option>
                {availableStages.map((s) => (
                  <option key={s.id} value={s.id}>
                    Stage {s.stage_order}: {s.name}
                  </option>
                ))}
              </select>
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="datetime-local"
                  aria-label="Interview start time"
                  value={ivStart}
                  onChange={(e) => setIvStart(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="datetime-local"
                  aria-label="Interview end time"
                  value={ivEnd}
                  onChange={(e) => setIvEnd(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <select
                  aria-label="Interview mode"
                  value={ivMode}
                  onChange={(e) => setIvMode(e.target.value as InterviewMode)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="in_person">In Person</option>
                  <option value="online_link">Online Meeting</option>
                  <option value="panel_room">Panel Room</option>
                </select>
                <input
                  type="text"
                  aria-label="Interview location"
                  value={ivLocation}
                  onChange={(e) => setIvLocation(e.target.value)}
                  placeholder="Room or instructions"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  aria-label="Interviewer name"
                  value={ivInterviewer}
                  onChange={(e) => setIvInterviewer(e.target.value)}
                  placeholder="Interviewer"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="text"
                  aria-label="Staff-only interview notes"
                  value={ivStaffNote}
                  onChange={(e) => setIvStaffNote(e.target.value)}
                  placeholder="Staff-only note"
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <button
                type="submit"
                disabled={busy || !ivAppId || !ivStageId}
                className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Schedule Interview
              </button>
            </form>
          </div>
        )}

        <div className="space-y-2.5">
          {interviews.map((iv) => (
            <div
              key={iv.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
            >
              <div className="space-y-1 text-xs">
                <div className="font-bold text-sm">
                  {iv.student_name} — Stage {iv.stage_order}: {iv.stage_name} ({iv.opportunity_title})
                </div>
                <div className="text-[var(--campus-muted)]">
                  {new Date(iv.scheduled_start_at).toLocaleString()} · {fmtLabel(iv.status)} ·
                  Outcome: {fmtLabel(iv.outcome)}
                </div>
                {iv.staff_notes && (
                  <div className="text-[var(--campus-muted)]">Staff Notes: {iv.staff_notes}</div>
                )}
              </div>
              {canManageInterviews && iv.outcome === "pending" && (
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onUpdateInterview(iv.id, { status: "completed", outcome: "passed" })
                    }
                    className="px-3 py-1 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                  >
                    Mark Passed
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onUpdateInterview(iv.id, { status: "completed", outcome: "failed" })
                    }
                    className="px-3 py-1 rounded-lg border border-rose-700 text-rose-700 text-xs font-semibold cursor-pointer disabled:opacity-50"
                  >
                    Mark Failed
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (section === "offers") {
    return (
      <div className="space-y-4">
        {canManageOffers && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!offAppId) return;
              onCreateOffer({
                application_id: offAppId,
                compensation_amount: offInt === "unpaid" ? null : offAmt || null,
                compensation_currency: offInt === "unpaid" ? null : offCur || null,
                compensation_interval: offInt,
                offer_date: offDate,
                response_deadline: offDeadline,
                offer_terms_summary: offSummary || null,
              });
              setOffAppId("");
            }}
            className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5"
          >
            <h3 className="text-sm font-bold">Issue Employer Offer</h3>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
              <select
                aria-label="Selected application for offer"
                required
                value={offAppId}
                onChange={(e) => setOffAppId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">Select selected application...</option>
                {applications
                  .filter((a) => a.status === "selected")
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.application_number} — {a.student_name} ({a.opportunity_title})
                    </option>
                  ))}
              </select>
              <input
                type="number"
                step="0.01"
                aria-label="Offer compensation amount"
                value={offAmt}
                onChange={(e) => setOffAmt(e.target.value)}
                placeholder="Offer compensation"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <div className="flex gap-2">
                <input
                  type="text"
                  maxLength={3}
                  aria-label="Offer currency"
                  value={offCur}
                  onChange={(e) => setOffCur(e.target.value.toUpperCase())}
                  className="w-20 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <select
                  aria-label="Offer compensation interval"
                  value={offInt}
                  onChange={(e) => setOffInt(e.target.value as CompensationInterval)}
                  className="flex-1 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="annual">Annual</option>
                  <option value="monthly">Monthly</option>
                  <option value="unpaid">Unpaid</option>
                </select>
              </div>
              <input
                type="date"
                aria-label="Offer date"
                value={offDate}
                onChange={(e) => setOffDate(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="date"
                aria-label="Offer response deadline"
                value={offDeadline}
                onChange={(e) => setOffDeadline(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <input
                type="text"
                aria-label="Offer terms summary"
                value={offSummary}
                onChange={(e) => setOffSummary(e.target.value)}
                placeholder="Terms summary"
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
            </div>
            <button
              type="submit"
              disabled={busy || !offAppId}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              Record Offer
            </button>
          </form>
        )}

        <div className="space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--campus-muted)]">
            Recorded Offers ({offers.length})
          </h4>
          {offers.map((off) => (
            <div
              key={off.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
            >
              <div className="space-y-1 text-xs">
                <div className="font-bold text-sm">
                  {off.offer_number} — {off.student_name} ({off.opportunity_title})
                </div>
                <div className="text-[var(--campus-muted)]">
                  {off.employer_name} · Status: {fmtLabel(off.status)} · Deadline:{" "}
                  {off.response_deadline}
                </div>
              </div>
              {canVerifyOutcomes && off.status === "accepted" && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    onVerifyOutcome({
                      offer_id: off.id,
                      verification_notes: "Offer letter & acceptance verified by placement office.",
                    })
                  }
                  className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  Verify Final Placement Outcome
                </button>
              )}
            </div>
          ))}
        </div>

        <div className="space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--campus-muted)]">
            Verified Outcomes ({outcomes.length})
          </h4>
          {outcomes.map((out) => (
            <div
              key={out.id}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <div>
                <span className="font-mono text-[var(--campus-muted)] mr-2">
                  {out.outcome_number}
                </span>
                <span className="font-bold">
                  {out.student_name} ({out.department_code}) — {out.employer_name}
                </span>
              </div>
              <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-700 text-white">
                {fmtLabel(out.verification_status)}
              </span>
            </div>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
        <h3 className="text-sm font-bold">Department Placement Breakdown</h3>
        {summary?.department_breakdown.length ? (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead>
                <tr className="border-b border-[var(--campus-border)] text-[var(--campus-muted)]">
                  <th className="py-1.5 pr-3">Department</th>
                  <th className="py-1.5 pr-3">Applications</th>
                  <th className="py-1.5 pr-3">Shortlisted</th>
                  <th className="py-1.5 pr-3">Offers Accepted</th>
                  <th className="py-1.5">Verified Placements</th>
                </tr>
              </thead>
              <tbody>
                {summary.department_breakdown.map((d) => (
                  <tr key={d.department_id} className="border-b border-[var(--campus-border)]/50">
                    <td className="py-1.5 pr-3 font-semibold">
                      {d.department_code} — {d.department_name}
                    </td>
                    <td className="py-1.5 pr-3">{d.total_applications}</td>
                    <td className="py-1.5 pr-3">{d.shortlisted_count}</td>
                    <td className="py-1.5 pr-3">{d.offers_accepted}</td>
                    <td className="py-1.5">{d.verified_placements}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-xs text-[var(--campus-muted)]">No department statistics yet.</p>
        )}
      </div>

      {auditEvents.length > 0 && (
        <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
          <h4 className="text-sm font-bold">Placement Governance Audit Trail ({auditEvents.length})</h4>
          <ul className="space-y-1.5 text-xs">
            {auditEvents.slice(0, 20).map((ev) => (
              <li
                key={ev.id}
                className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
              >
                <span className="font-semibold">{ev.action}</span> · {ev.entity_type} ·{" "}
                {ev.actor_name ?? "System"} · {new Date(ev.created_at).toLocaleString()}
                {ev.reason ? ` — ${ev.reason}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
