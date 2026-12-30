"use client";

import React, { useState } from "react";
import { EmptyState } from "@/components/ui/StatusStates";
import {
  ResearchDepartmentOption,
  ResearchParticipantCandidateItem,
  ResearchProjectItem,
  ResearchProposalDecision,
  ResearchProposalDetailResponse,
  ResearchProposalItem,
} from "@/types/api";

interface ProposalsViewProps {
  proposals: ResearchProposalItem[];
  selectedDetail: ResearchProposalDetailResponse | null;
  departments: ResearchDepartmentOption[];
  projects: ResearchProjectItem[];
  candidates: ResearchParticipantCandidateItem[];
  canSubmit: boolean;
  canReview: boolean;
  canDecide: boolean;
  isStudentView: boolean;
  onSelectProposal: (proposalId: string) => Promise<void>;
  onCreateProposal: (payload: {
    project_id?: string | null;
    department_id: string;
    title: string;
    abstract: string;
    research_area: string;
    estimated_budget: string;
    requested_funding_amount: string;
    currency: string;
  }) => Promise<void>;
  onSubmitProposal: (proposalId: string) => Promise<void>;
  onReviseProposal: (proposalId: string, reason?: string | null) => Promise<void>;
  onAssignReviewer: (
    proposalId: string,
    payload: { reviewer_user_id: string; start_review: boolean; internal_notes?: string | null }
  ) => Promise<void>;
  onRecordReviewNote: (
    proposalId: string,
    payload: { applicant_feedback?: string | null; internal_reviewer_notes?: string | null }
  ) => Promise<void>;
  onDecideProposal: (
    proposalId: string,
    payload: {
      decision: ResearchProposalDecision;
      decision_reason: string;
      applicant_feedback?: string | null;
      internal_reviewer_notes?: string | null;
    }
  ) => Promise<void>;
  busy: boolean;
}

export function ResearchProposalsView({
  proposals,
  selectedDetail,
  departments,
  projects,
  candidates,
  canSubmit,
  canReview,
  canDecide,
  isStudentView,
  onSelectProposal,
  onCreateProposal,
  onSubmitProposal,
  onReviseProposal,
  onAssignReviewer,
  onRecordReviewNote,
  onDecideProposal,
  busy,
}: ProposalsViewProps) {
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [abstract, setAbstract] = useState("");
  const [area, setArea] = useState("");
  const [deptId, setDeptId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [estBudget, setEstBudget] = useState("250000.00");
  const [reqAmount, setReqAmount] = useState("200000.00");
  const [currency, setCurrency] = useState("INR");

  const [reviewerId, setReviewerId] = useState("");
  const [applicantFeedback, setApplicantFeedback] = useState("");
  const [internalNotes, setInternalNotes] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [pendingDecision, setPendingDecision] = useState<ResearchProposalDecision | null>(null);
  const [reviseReason, setReviseReason] = useState("");

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const resolvedDept = deptId || departments[0]?.id || "";
    if (!resolvedDept) return;
    await onCreateProposal({
      project_id: projectId || null,
      department_id: resolvedDept,
      title,
      abstract,
      research_area: area,
      estimated_budget: estBudget,
      requested_funding_amount: reqAmount,
      currency,
    });
    setTitle("");
    setAbstract("");
    setArea("");
    setShowCreate(false);
  };

  const selected = selectedDetail?.proposal ?? null;
  const showReviewerInternal = !isStudentView && (canReview || canDecide);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-[var(--campus-muted)]">
          Versioned grant proposals and institutional committee review.
        </p>
        {canSubmit && (
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            {showCreate ? "Hide Form" : "New Research Proposal"}
          </button>
        )}
      </div>

      {showCreate && canSubmit && (
        <form
          onSubmit={handleCreate}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <h3 className="text-xs font-bold">Draft Research Proposal (v1)</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label htmlFor="prop-title" className="block text-[11px] font-semibold mb-1">
                Proposal Title
              </label>
              <input
                id="prop-title"
                required
                minLength={3}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="prop-area" className="block text-[11px] font-semibold mb-1">
                Research Area
              </label>
              <input
                id="prop-area"
                required
                minLength={2}
                value={area}
                onChange={(e) => setArea(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="prop-dept" className="block text-[11px] font-semibold mb-1">
                Department
              </label>
              <select
                id="prop-dept"
                value={deptId || departments[0]?.id || ""}
                onChange={(e) => setDeptId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="prop-proj" className="block text-[11px] font-semibold mb-1">
                Linked Project (Optional)
              </label>
              <select
                id="prop-proj"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">Standalone Proposal</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.project_code} — {p.title}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="prop-est" className="block text-[11px] font-semibold mb-1">
                Estimated Budget
              </label>
              <input
                id="prop-est"
                required
                value={estBudget}
                onChange={(e) => setEstBudget(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="prop-req" className="block text-[11px] font-semibold mb-1">
                Requested Funding Amount
              </label>
              <input
                id="prop-req"
                required
                value={reqAmount}
                onChange={(e) => setReqAmount(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="prop-curr" className="block text-[11px] font-semibold mb-1">
                Currency (ISO-4217)
              </label>
              <input
                id="prop-curr"
                required
                maxLength={3}
                value={currency}
                onChange={(e) => setCurrency(e.target.value.toUpperCase())}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>
          <div>
            <label htmlFor="prop-abstract" className="block text-[11px] font-semibold mb-1">
              Abstract
            </label>
            <textarea
              id="prop-abstract"
              required
              minLength={10}
              rows={2}
              value={abstract}
              onChange={(e) => setAbstract(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            Create Draft Proposal
          </button>
        </form>
      )}

      {proposals.length === 0 ? (
        <EmptyState
          title="No Research Proposals Found"
          description="No proposals are currently visible under your institutional role and scope."
        />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          <div className="space-y-2">
            {proposals.map((pr) => (
              <button
                key={pr.id}
                type="button"
                onClick={() => void onSelectProposal(pr.id)}
                className={`w-full text-left p-3 rounded-xl border cursor-pointer ${
                  selected?.id === pr.id
                    ? "border-[#2864E8] bg-[#2864E8]/10"
                    : "border-[var(--campus-border)] bg-[var(--campus-surface)]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-bold text-[#2864E8]">
                    {pr.proposal_code} (v{pr.version_number})
                  </span>
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-500/15 uppercase font-semibold">
                    {pr.status}
                  </span>
                </div>
                <div className="text-xs font-bold mt-1">{pr.title}</div>
                <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                  {pr.currency} {pr.requested_funding_amount} / {pr.estimated_budget} ·{" "}
                  {pr.department_name ?? pr.department_code}
                </div>
              </button>
            ))}
          </div>

          {selected && (
            <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="text-[11px] font-bold text-[#2864E8]">
                    {selected.proposal_code} · Version {selected.version_number}
                  </span>
                  <h3 className="text-sm font-bold">{selected.title}</h3>
                  <p className="text-[11px] text-[var(--campus-muted)]">
                    Submitted by: {selected.submitted_by_name ?? "Researcher"} · Requested:{" "}
                    {selected.currency} {selected.requested_funding_amount}
                  </p>
                </div>
                <span className="text-[10px] px-2 py-0.5 rounded-full bg-[#8264E8]/15 font-bold uppercase">
                  {selected.status}
                </span>
              </div>

              <p className="text-xs">{selected.abstract}</p>

              {selected.decision_reason && (
                <div className="p-2.5 rounded-lg bg-[var(--campus-canvas)] text-xs">
                  <div className="text-[10px] font-bold uppercase text-[var(--campus-muted)]">
                    Decision Reason
                  </div>
                  <p>{selected.decision_reason}</p>
                </div>
              )}

              {selected.applicant_feedback && (
                <div className="p-2.5 rounded-lg bg-[var(--campus-canvas)] text-xs">
                  <div className="text-[10px] font-bold uppercase text-[var(--campus-muted)]">
                    Applicant-Visible Review Feedback
                  </div>
                  <p>{selected.applicant_feedback}</p>
                </div>
              )}

              {showReviewerInternal && selected.internal_reviewer_notes && (
                <div className="p-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs">
                  <div className="text-[10px] font-bold uppercase text-amber-800 dark:text-amber-300">
                    Internal Reviewer Notes (Committee Only)
                  </div>
                  <p>{selected.internal_reviewer_notes}</p>
                </div>
              )}

              {canSubmit && selected.status === "draft" && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void onSubmitProposal(selected.id)}
                  className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                >
                  Submit Proposal v{selected.version_number}
                </button>
              )}

              {canSubmit && selected.status === "rejected" && (
                <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
                  <label htmlFor="prop-revise-reason" className="block text-[11px] font-semibold">
                    Revision Summary for v{selected.version_number + 1}
                  </label>
                  <input
                    id="prop-revise-reason"
                    value={reviseReason}
                    onChange={(e) => setReviseReason(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={async () => {
                      await onReviseProposal(selected.id, reviseReason || null);
                      setReviseReason("");
                    }}
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                  >
                    Create Revision v{selected.version_number + 1}
                  </button>
                </div>
              )}

              {(canReview || canDecide) &&
                (selected.status === "submitted" || selected.status === "under_review") && (
                  <div className="space-y-3 pt-2 border-t border-[var(--campus-border)]">
                    {canReview && (
                      <div className="space-y-2">
                        <label htmlFor="prop-reviewer" className="block text-[11px] font-semibold">
                          Assign Institutional Reviewer
                        </label>
                        <div className="flex flex-wrap gap-2">
                          <select
                            id="prop-reviewer"
                            value={reviewerId}
                            onChange={(e) => setReviewerId(e.target.value)}
                            className="flex-1 min-w-44 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                          >
                            <option value="">Select reviewer...</option>
                            {candidates
                              .filter(
                                (c) =>
                                  c.participant_type !== "student" &&
                                  c.user_id !== selected.submitted_by_user_id
                              )
                              .map((c) => (
                                <option key={c.user_id} value={c.user_id}>
                                  {c.full_name}
                                </option>
                              ))}
                          </select>
                          <button
                            type="button"
                            disabled={busy || !reviewerId}
                            onClick={() =>
                              void onAssignReviewer(selected.id, {
                                reviewer_user_id: reviewerId,
                                start_review: true,
                                internal_notes: internalNotes || null,
                              })
                            }
                            className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                          >
                            Assign &amp; Start Review
                          </button>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                          <div>
                            <label
                              htmlFor="prop-app-fb"
                              className="block text-[11px] font-semibold mb-1"
                            >
                              Applicant-Visible Feedback
                            </label>
                            <textarea
                              id="prop-app-fb"
                              rows={2}
                              value={applicantFeedback}
                              onChange={(e) => setApplicantFeedback(e.target.value)}
                              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            />
                          </div>
                          <div>
                            <label
                              htmlFor="prop-int-notes"
                              className="block text-[11px] font-semibold mb-1"
                            >
                              Internal Reviewer Notes
                            </label>
                            <textarea
                              id="prop-int-notes"
                              rows={2}
                              value={internalNotes}
                              onChange={(e) => setInternalNotes(e.target.value)}
                              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            />
                          </div>
                        </div>

                        <button
                          type="button"
                          disabled={busy || (!applicantFeedback && !internalNotes)}
                          onClick={async () => {
                            await onRecordReviewNote(selected.id, {
                              applicant_feedback: applicantFeedback || null,
                              internal_reviewer_notes: internalNotes || null,
                            });
                            setApplicantFeedback("");
                            setInternalNotes("");
                          }}
                          className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                        >
                          Save Review Feedback
                        </button>
                      </div>
                    )}

                    {canDecide && (
                      <div className="space-y-2 pt-2 border-t border-[var(--campus-border)]">
                        <label
                          htmlFor="prop-decision-reason"
                          className="block text-[11px] font-semibold"
                        >
                          Decision Rationale (Required for Approval/Rejection)
                        </label>
                        <input
                          id="prop-decision-reason"
                          value={decisionReason}
                          onChange={(e) => setDecisionReason(e.target.value)}
                          placeholder="State official review decision reason..."
                          className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                        />
                        <div className="flex gap-2">
                          <button
                            type="button"
                            disabled={busy || decisionReason.trim().length < 3}
                            onClick={() => setPendingDecision("approved")}
                            className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                          >
                            Approve Proposal
                          </button>
                          <button
                            type="button"
                            disabled={busy || decisionReason.trim().length < 3}
                            onClick={() => setPendingDecision("rejected")}
                            className="px-3 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                          >
                            Reject Proposal
                          </button>
                        </div>

                        {pendingDecision && (
                          <div className="p-2.5 rounded-lg border border-[#2864E8]/40 bg-[#2864E8]/5 flex flex-wrap items-center justify-between gap-2">
                            <span className="text-xs font-semibold">
                              Confirm proposal decision: {pendingDecision.toUpperCase()}?
                            </span>
                            <div className="flex gap-2">
                              <button
                                type="button"
                                disabled={busy}
                                onClick={async () => {
                                  await onDecideProposal(selected.id, {
                                    decision: pendingDecision,
                                    decision_reason: decisionReason,
                                    applicant_feedback: applicantFeedback || null,
                                    internal_reviewer_notes: internalNotes || null,
                                  });
                                  setPendingDecision(null);
                                  setDecisionReason("");
                                }}
                                className="px-3 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                              >
                                Confirm Decision
                              </button>
                              <button
                                type="button"
                                onClick={() => setPendingDecision(null)}
                                className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
                              >
                                Cancel
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}

              {selectedDetail && selectedDetail.versions.length > 0 && (
                <div className="pt-2 border-t border-[var(--campus-border)]">
                  <div className="text-[11px] font-bold mb-1">Preserved Submission Versions</div>
                  <ul className="space-y-1 text-[11px] text-[var(--campus-muted)]">
                    {selectedDetail.versions.map((v) => (
                      <li key={v.id}>
                        v{v.version_number}: {v.title} ({v.currency} {v.requested_funding_amount})
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {selectedDetail && selectedDetail.reviews.length > 0 && (
                <div className="pt-2 border-t border-[var(--campus-border)]">
                  <div className="text-[11px] font-bold mb-1">Review &amp; Decision Log</div>
                  <ul className="space-y-1 text-[11px] text-[var(--campus-muted)]">
                    {selectedDetail.reviews.map((r) => (
                      <li key={r.id}>
                        v{r.version_number} · <strong>{r.event_type}</strong> ({r.to_status})
                        {r.decision_reason ? ` — ${r.decision_reason}` : ""}
                        {r.applicant_feedback ? ` · Feedback: ${r.applicant_feedback}` : ""}
                        {showReviewerInternal && r.internal_reviewer_notes
                          ? ` · Internal: ${r.internal_reviewer_notes}`
                          : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
