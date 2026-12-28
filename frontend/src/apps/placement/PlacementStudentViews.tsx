"use client";

import React, { useState } from "react";
import { CheckCircle2, Clock, FileCheck2, HelpCircle, XCircle } from "lucide-react";
import {
  EligibilityEvaluationResponse,
  PlacementApplicationItem,
  PlacementDriveItem,
  PlacementInterviewItem,
  PlacementOfferItem,
  PlacementOpportunityItem,
  PlacementOutcomeItem,
} from "@/types/api";
import { EmptyState } from "@/components/ui/StatusStates";

interface PlacementStudentViewsProps {
  section: "opportunities" | "my_applications" | "my_interviews" | "my_offers";
  canApply: boolean;
  busy: boolean;
  opportunities: PlacementOpportunityItem[];
  drives: PlacementDriveItem[];
  myApplications: PlacementApplicationItem[];
  myInterviews: PlacementInterviewItem[];
  myOffers: PlacementOfferItem[];
  myOutcomes: PlacementOutcomeItem[];
  onCheckEligibility: (
    opportunityId: string,
    driveId?: string | null
  ) => Promise<EligibilityEvaluationResponse | null>;
  onCreateAndSubmit: (payload: {
    opportunityId: string;
    driveId?: string | null;
    statement: string;
    submitImmediately: boolean;
  }) => void;
  onSubmitDraft: (applicationId: string, applicationNumber: string) => void;
  onWithdrawApplication: (applicationId: string, applicationNumber: string, reason: string) => void;
  onRespondOffer: (
    offerId: string,
    offerNumber: string,
    decision: "accepted" | "declined",
    note: string
  ) => void;
}

function formatEligibilityLabel(
  status: string,
  options?: { isVerified?: boolean; preliminaryStatus?: string; requiresStaffVerification?: boolean }
): string {
  if (status === "ineligible") {
    return "Not Eligible";
  }
  if (options?.requiresStaffVerification === true || status === "requires_review") {
    if (options?.preliminaryStatus === "eligible") {
      return "Preliminary Check Passed — Pending Staff Verification";
    }
    return "Pending Staff Verification";
  }
  if (status === "eligible") {
    return options?.isVerified === false ? "Pending Staff Verification" : "Verified Eligible";
  }
  return "Pending Staff Verification";
}

function formatAppStatusLabel(status: string): string {
  return status
    .replace(/_/g, " ")
    .replace(/\b\w/g, (m) => m.toUpperCase());
}

export function PlacementStudentViews({
  section,
  canApply,
  busy,
  opportunities,
  drives,
  myApplications,
  myInterviews,
  myOffers,
  myOutcomes,
  onCheckEligibility,
  onCreateAndSubmit,
  onSubmitDraft,
  onWithdrawApplication,
  onRespondOffer,
}: PlacementStudentViewsProps) {
  const [selectedOppId, setSelectedOppId] = useState<string>("");
  const [selectedDriveId, setSelectedDriveId] = useState<string>("");
  const [eligResult, setEligResult] = useState<EligibilityEvaluationResponse | null>(null);
  const [eligChecking, setEligChecking] = useState(false);
  const [statement, setStatement] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [offerNotes, setOfferNotes] = useState<Record<string, string>>({});

  const selectedOpp = opportunities.find((o) => o.id === selectedOppId) ?? null;
  const openOpportunities = opportunities.filter((o) => o.status === "open");

  const handleInspectOpportunity = async (oppId: string, drvId?: string | null) => {
    setSelectedOppId(oppId);
    setSelectedDriveId(drvId ?? "");
    setEligChecking(true);
    try {
      const res = await onCheckEligibility(oppId, drvId || null);
      setEligResult(res);
    } finally {
      setEligChecking(false);
    }
  };

  if (section === "opportunities") {
    return (
      <div className="space-y-4">
        <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
          <h3 className="text-sm font-bold">Open Placement &amp; Internship Opportunities</h3>
          <p className="text-xs text-[var(--campus-muted)]">
            Review role requirements and verify your personal eligibility from your official
            university academic record before submitting an application.
          </p>
        </div>

        {drives.filter((d) => d.status === "open" || d.status === "scheduled").length > 0 && (
          <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--campus-muted)]">
              Active Placement Drives
            </h4>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {drives
                .filter((d) => d.status === "open" || d.status === "scheduled")
                .map((drv) => (
                  <div
                    key={drv.id}
                    className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-bold">{drv.name}</span>
                      <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                        {formatAppStatusLabel(drv.status)}
                      </span>
                    </div>
                    <div className="text-[11px] text-[var(--campus-muted)]">
                      {drv.drive_code} · Window: {new Date(drv.application_open_at).toLocaleDateString()} –{" "}
                      {new Date(drv.application_close_at).toLocaleDateString()}
                    </div>
                    {drv.instructions && (
                      <p className="text-xs text-[var(--campus-text)]">{drv.instructions}</p>
                    )}
                    {drv.opportunities.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        {drv.opportunities.map((linked) => (
                          <button
                            key={linked.id}
                            type="button"
                            onClick={() => void handleInspectOpportunity(linked.id, drv.id)}
                            className="px-2.5 py-1 rounded-md text-[11px] font-semibold bg-[#2864E8] text-white cursor-pointer hover:opacity-90"
                          >
                            Check Drive Role: {linked.title}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
            </div>
          </div>
        )}

        {openOpportunities.length === 0 ? (
          <EmptyState
            title="No Open Placement Opportunities"
            description="There are currently no open campus job or internship postings available for application."
          />
        ) : (
          <div className="space-y-2.5">
            {openOpportunities.map((opp) => (
              <div
                key={opp.id}
                className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-col md:flex-row md:items-center justify-between gap-3"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-mono text-[var(--campus-muted)]">
                      {opp.opportunity_code}
                    </span>
                    <span className="text-sm font-bold">{opp.title}</span>
                    <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-700 text-white">
                      {formatAppStatusLabel(opp.opportunity_type)}
                    </span>
                  </div>
                  <div className="text-xs text-[var(--campus-muted)]">
                    {opp.employer_name} · {opp.work_mode}
                    {opp.location ? ` (${opp.location})` : ""} · Closes{" "}
                    {new Date(opp.applications_close_at).toLocaleDateString()}
                  </div>
                  <div className="text-xs text-[var(--campus-text)]">
                    Compensation:{" "}
                    {opp.compensation_interval === "unpaid"
                      ? "Unpaid"
                      : opp.compensation_amount
                        ? `${opp.compensation_currency ?? ""} ${opp.compensation_amount} (${opp.compensation_interval})`
                        : "Disclosed during drive"}
                    {opp.vacancy_count !== null &&
                      ` · Remaining Seats: ${opp.remaining_vacancies ?? 0} of ${opp.vacancy_count}`}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => void handleInspectOpportunity(opp.id, null)}
                  disabled={busy || eligChecking}
                  className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  Check Eligibility &amp; Apply
                </button>
              </div>
            ))}
          </div>
        )}

        {selectedOpp && (
          <div className="p-4 rounded-xl border-2 border-[#2864E8]/40 bg-[var(--campus-surface)] space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h4 className="text-sm font-bold">
                  Eligibility Check: {selectedOpp.title} ({selectedOpp.employer_name})
                </h4>
                {selectedDriveId && (
                  <p className="text-[11px] text-[var(--campus-muted)]">
                    Applying via selected placement drive
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => {
                  setSelectedOppId("");
                  setSelectedDriveId("");
                  setEligResult(null);
                }}
                className="text-xs font-semibold text-[var(--campus-muted)] hover:underline cursor-pointer"
              >
                Close
              </button>
            </div>

            {eligChecking ? (
              <p className="text-xs text-[var(--campus-muted)]">
                Evaluating eligibility against your official university record...
              </p>
            ) : eligResult ? (
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  {eligResult.eligibility_status === "eligible" &&
                  eligResult.requires_staff_verification === false ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-700" aria-hidden="true" />
                  ) : eligResult.eligibility_status === "ineligible" ? (
                    <XCircle className="w-4 h-4 text-rose-700" aria-hidden="true" />
                  ) : (
                    <HelpCircle className="w-4 h-4 text-amber-700" aria-hidden="true" />
                  )}
                  <span className="text-xs font-bold">
                    Eligibility Result:{" "}
                    {formatEligibilityLabel(eligResult.eligibility_status, {
                      preliminaryStatus: eligResult.preliminary_status,
                      requiresStaffVerification:
                        eligResult.requires_staff_verification ?? true,
                    })}
                  </span>
                </div>
                {eligResult.verification_notice && (
                  <p className="text-xs text-[var(--campus-muted)]">
                    {eligResult.verification_notice}
                  </p>
                )}

                <ul className="space-y-1.5">
                  {eligResult.reasons.map((r, idx) => (
                    <li
                      key={`${r.rule}-${idx}`}
                      className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    >
                      <span className="font-semibold uppercase text-[10px] mr-2 text-[var(--campus-muted)]">
                        {r.rule.replace(/_/g, " ")}:
                      </span>
                      <span>{r.message}</span>
                    </li>
                  ))}
                </ul>

                {eligResult.can_submit_application && canApply ? (
                  <div className="space-y-2 pt-1">
                    <label
                      htmlFor="plc-student-statement"
                      className="block text-xs font-semibold"
                    >
                      Personal Statement / Cover Note (Optional)
                    </label>
                    <textarea
                      id="plc-student-statement"
                      value={statement}
                      onChange={(e) => setStatement(e.target.value)}
                      rows={2}
                      placeholder="Briefly describe your coursework, projects, or interest in this role."
                      className="w-full px-3 py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    />
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          onCreateAndSubmit({
                            opportunityId: selectedOpp.id,
                            driveId: selectedDriveId || null,
                            statement,
                            submitImmediately: true,
                          })
                        }
                        className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Submit Application
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          onCreateAndSubmit({
                            opportunityId: selectedOpp.id,
                            driveId: selectedDriveId || null,
                            statement,
                            submitImmediately: false,
                          })
                        }
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Save Draft
                      </button>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs font-semibold text-rose-700">
                    You cannot submit an application for this posting based on the eligibility checks
                    above.
                  </p>
                )}
              </div>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  if (section === "my_applications") {
    return (
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-bold">My Placement Applications ({myApplications.length})</h3>
          <input
            type="text"
            aria-label="Withdrawal reason"
            value={withdrawReason}
            onChange={(e) => setWithdrawReason(e.target.value)}
            placeholder="Optional withdrawal reason..."
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs w-64"
          />
        </div>
        {myApplications.length === 0 ? (
          <EmptyState
            title="No Applications Yet"
            description="Browse open placement opportunities to verify your eligibility and submit your first application."
          />
        ) : (
          <div className="space-y-2.5">
            {myApplications.map((app) => (
              <div
                key={app.id}
                className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="text-xs font-mono text-[var(--campus-muted)] mr-2">
                      {app.application_number}
                    </span>
                    <span className="text-sm font-bold">{app.opportunity_title}</span>
                    <span className="text-xs text-[var(--campus-muted)] ml-2">
                      ({app.employer_name})
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                      {formatAppStatusLabel(app.status)}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold border border-[var(--campus-border)]">
                      {formatEligibilityLabel(app.eligibility_status, {
                        isVerified: app.is_eligibility_verified,
                        requiresStaffVerification:
                          app.pending_staff_verification ??
                          app.eligibility_status === "requires_review",
                      })}
                    </span>
                  </div>
                </div>
                {app.eligibility_status === "requires_review" && (
                  <p className="text-xs text-[var(--campus-muted)]">
                    Awaiting placement officer verification of your academic eligibility before
                    shortlisting.
                  </p>
                )}
                {app.decision_reason && (
                  <p className="text-xs text-[var(--campus-muted)]">
                    Decision Note: {app.decision_reason}
                  </p>
                )}
                {canApply && (
                  <div className="flex flex-wrap gap-2">
                    {app.status === "draft" && (
                      <button
                        type="button"
                        disabled={busy || app.eligibility_status === "ineligible"}
                        onClick={() => onSubmitDraft(app.id, app.application_number)}
                        className="px-3 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Submit Draft
                      </button>
                    )}
                    {["draft", "submitted", "shortlisted"].includes(app.status) && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          onWithdrawApplication(
                            app.id,
                            app.application_number,
                            withdrawReason || "Withdrawn by student"
                          )
                        }
                        className="px-3 py-1 rounded-lg border border-rose-700 text-rose-700 text-xs font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Withdraw
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  if (section === "my_interviews") {
    return (
      <div className="space-y-3">
        <h3 className="text-sm font-bold">My Scheduled Interviews ({myInterviews.length})</h3>
        {myInterviews.length === 0 ? (
          <EmptyState
            title="No Interviews Scheduled"
            description="Scheduled interview rounds and instructions for your shortlisted applications will appear here."
          />
        ) : (
          <div className="space-y-2.5">
            {myInterviews.map((iv) => (
              <div
                key={iv.id}
                className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-1.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-sm font-bold">
                    Stage {iv.stage_order}: {iv.stage_name} — {iv.opportunity_title}
                  </div>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                    {formatAppStatusLabel(iv.status)} · Outcome: {formatAppStatusLabel(iv.outcome)}
                  </span>
                </div>
                <div className="text-xs text-[var(--campus-muted)] flex items-center gap-1.5">
                  <Clock className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>
                    {new Date(iv.scheduled_start_at).toLocaleString()} –{" "}
                    {new Date(iv.scheduled_end_at).toLocaleTimeString()} · Mode:{" "}
                    {formatAppStatusLabel(iv.mode)}
                  </span>
                </div>
                {iv.location_or_instructions && (
                  <p className="text-xs">Location / Venue: {iv.location_or_instructions}</p>
                )}
                {iv.student_instructions && (
                  <p className="text-xs text-[var(--campus-muted)]">
                    Candidate Instructions: {iv.student_instructions}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2.5">
        <h3 className="text-sm font-bold">My Offers ({myOffers.length})</h3>
        {myOffers.length === 0 ? (
          <EmptyState
            title="No Placement Offers Yet"
            description="Issued employer offers requiring your decision will appear here."
          />
        ) : (
          myOffers.map((off) => (
            <div
              key={off.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-xs font-mono text-[var(--campus-muted)] mr-2">
                    {off.offer_number}
                  </span>
                  <span className="text-sm font-bold">
                    {off.opportunity_title} — {off.employer_name}
                  </span>
                </div>
                <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-700 text-white">
                  {formatAppStatusLabel(off.status)}
                </span>
              </div>
              <div className="text-xs text-[var(--campus-muted)]">
                Offer Date: {off.offer_date} · Response Deadline: {off.response_deadline} ·
                Compensation:{" "}
                {off.compensation_interval === "unpaid"
                  ? "Unpaid"
                  : off.compensation_amount
                    ? `${off.compensation_currency ?? ""} ${off.compensation_amount} (${off.compensation_interval})`
                    : "Per offer letter"}
              </div>
              {off.offer_terms_summary && <p className="text-xs">{off.offer_terms_summary}</p>}
              {off.status === "pending_student_response" && canApply && (
                <div className="space-y-2 pt-1">
                  <input
                    type="text"
                    aria-label={`Offer response note for ${off.offer_number}`}
                    value={offerNotes[off.id] ?? ""}
                    onChange={(e) =>
                      setOfferNotes((prev) => ({ ...prev, [off.id]: e.target.value }))
                    }
                    placeholder="Optional acceptance or decline note..."
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        onRespondOffer(
                          off.id,
                          off.offer_number,
                          "accepted",
                          offerNotes[off.id] ?? ""
                        )
                      }
                      className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Accept Offer
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        onRespondOffer(
                          off.id,
                          off.offer_number,
                          "declined",
                          offerNotes[off.id] ?? ""
                        )
                      }
                      className="px-3 py-1.5 rounded-lg border border-rose-700 text-rose-700 text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Decline Offer
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))
        )}
      </div>

      <div className="space-y-2.5">
        <h3 className="text-sm font-bold flex items-center gap-1.5">
          <FileCheck2 className="w-4 h-4 text-emerald-700" aria-hidden="true" />
          <span>My Verified Placement History ({myOutcomes.length})</span>
        </h3>
        {myOutcomes.length === 0 ? (
          <p className="text-xs text-[var(--campus-muted)]">
            No final verified placement or internship outcomes recorded yet.
          </p>
        ) : (
          myOutcomes.map((out) => (
            <div
              key={out.id}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <div>
                <span className="font-mono text-[var(--campus-muted)] mr-2">
                  {out.outcome_number}
                </span>
                <span className="font-bold">
                  {out.employer_name} — {out.opportunity_title}
                </span>
                <span className="text-[var(--campus-muted)] ml-2">
                  ({formatAppStatusLabel(out.outcome_category)})
                </span>
              </div>
              <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-700 text-white">
                {formatAppStatusLabel(out.verification_status)}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
