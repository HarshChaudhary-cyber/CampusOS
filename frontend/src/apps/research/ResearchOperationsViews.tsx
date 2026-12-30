"use client";

import React, { useState } from "react";
import { EmptyState } from "@/components/ui/StatusStates";
import {
  ResearchAuditEventItem,
  ResearchBudgetHead,
  ResearchDepartmentOption,
  ResearchFundingAwardDetailResponse,
  ResearchFundingAwardItem,
  ResearchFundingType,
  ResearchMilestoneItem,
  ResearchOutputType,
  ResearchProjectItem,
  ResearchProposalItem,
  ResearchPublicationItem,
  ResearchReportsResponse,
} from "@/types/api";

// ---------------------------------------------------------------------------
// Funding Awards & Allocations View
// ---------------------------------------------------------------------------

export function ResearchFundingView({
  awards,
  selectedAwardDetail,
  projects,
  proposals,
  canManageFunding,
  onSelectAward,
  onCreateAward,
  onCreateAllocation,
  busy,
}: {
  awards: ResearchFundingAwardItem[];
  selectedAwardDetail: ResearchFundingAwardDetailResponse | null;
  projects: ResearchProjectItem[];
  proposals: ResearchProposalItem[];
  canManageFunding: boolean;
  onSelectAward: (awardId: string) => Promise<void>;
  onCreateAward: (payload: {
    project_id: string;
    proposal_id?: string | null;
    funding_source: string;
    funding_type: ResearchFundingType;
    sponsor_name: string;
    award_reference_number: string;
    awarded_amount: string;
    currency: string;
    start_date: string;
    end_date: string;
    status: "draft" | "active";
    finance_cost_center_code?: string | null;
  }) => Promise<void>;
  onCreateAllocation: (
    awardId: string,
    payload: {
      budget_head: ResearchBudgetHead;
      description?: string | null;
      fiscal_year?: string | null;
      allocated_amount: string;
      utilized_amount?: string;
    }
  ) => Promise<void>;
  busy: boolean;
}) {
  const [showCreate, setShowCreate] = useState(false);
  const [projectId, setProjectId] = useState("");
  const [proposalId, setProposalId] = useState("");
  const [fundingSource, setFundingSource] = useState("");
  const [fundingType, setFundingType] = useState<ResearchFundingType>("government_grant");
  const [sponsorName, setSponsorName] = useState("");
  const [awardRef, setAwardRef] = useState("");
  const [awardedAmount, setAwardedAmount] = useState("300000.00");
  const [currency, setCurrency] = useState("INR");
  const [startDate, setStartDate] = useState("2026-07-01");
  const [endDate, setEndDate] = useState("2027-06-30");
  const [costCenter, setCostCenter] = useState("");

  const [budgetHead, setBudgetHead] = useState<ResearchBudgetHead>("equipment");
  const [allocAmount, setAllocAmount] = useState("100000.00");
  const [utilAmount, setUtilAmount] = useState("0.00");
  const [allocDesc, setAllocDesc] = useState("");

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const pid = projectId || projects[0]?.id || "";
    if (!pid) return;
    await onCreateAward({
      project_id: pid,
      proposal_id: proposalId || null,
      funding_source: fundingSource,
      funding_type: fundingType,
      sponsor_name: sponsorName,
      award_reference_number: awardRef,
      awarded_amount: awardedAmount,
      currency,
      start_date: startDate,
      end_date: endDate,
      status: "active",
      finance_cost_center_code: costCenter || null,
    });
    setFundingSource("");
    setSponsorName("");
    setAwardRef("");
    setCostCenter("");
    setShowCreate(false);
  };

  const selected = selectedAwardDetail?.award ?? null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-[var(--campus-muted)]">
          Research grant awards and budget-head allocations. Institutional invoice/payment
          accounting remains in Finance.
        </p>
        {canManageFunding && projects.length > 0 && (
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            {showCreate ? "Hide Form" : "Record Funding Award"}
          </button>
        )}
      </div>

      {showCreate && canManageFunding && (
        <form
          onSubmit={handleCreate}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <h3 className="text-xs font-bold">New Research Funding Award</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label htmlFor="fund-proj" className="block text-[11px] font-semibold mb-1">
                Linked Project
              </label>
              <select
                id="fund-proj"
                value={projectId || projects[0]?.id || ""}
                onChange={(e) => setProjectId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.project_code} — {p.title}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="fund-prop" className="block text-[11px] font-semibold mb-1">
                Linked Proposal (Optional)
              </label>
              <select
                id="fund-prop"
                value={proposalId}
                onChange={(e) => setProposalId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">None</option>
                {proposals.map((pr) => (
                  <option key={pr.id} value={pr.id}>
                    {pr.proposal_code} — {pr.title}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="fund-source" className="block text-[11px] font-semibold mb-1">
                Funding Source
              </label>
              <input
                id="fund-source"
                required
                value={fundingSource}
                onChange={(e) => setFundingSource(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-type" className="block text-[11px] font-semibold mb-1">
                Funding Type
              </label>
              <select
                id="fund-type"
                value={fundingType}
                onChange={(e) => setFundingType(e.target.value as ResearchFundingType)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="government_grant">Government Grant</option>
                <option value="internal_seed">Internal Seed</option>
                <option value="industry_sponsored">Industry Sponsored</option>
                <option value="international_grant">International Grant</option>
                <option value="philanthropic">Philanthropic</option>
                <option value="consultancy">Consultancy</option>
                <option value="other">Other</option>
              </select>
            </div>
            <div>
              <label htmlFor="fund-sponsor" className="block text-[11px] font-semibold mb-1">
                Sponsor Name
              </label>
              <input
                id="fund-sponsor"
                required
                value={sponsorName}
                onChange={(e) => setSponsorName(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-ref" className="block text-[11px] font-semibold mb-1">
                Award Reference Number
              </label>
              <input
                id="fund-ref"
                required
                value={awardRef}
                onChange={(e) => setAwardRef(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-amt" className="block text-[11px] font-semibold mb-1">
                Awarded Amount
              </label>
              <input
                id="fund-amt"
                required
                value={awardedAmount}
                onChange={(e) => setAwardedAmount(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-curr" className="block text-[11px] font-semibold mb-1">
                Currency
              </label>
              <input
                id="fund-curr"
                required
                maxLength={3}
                value={currency}
                onChange={(e) => setCurrency(e.target.value.toUpperCase())}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-start" className="block text-[11px] font-semibold mb-1">
                Award Start Date
              </label>
              <input
                id="fund-start"
                type="date"
                required
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-end" className="block text-[11px] font-semibold mb-1">
                Award End Date
              </label>
              <input
                id="fund-end"
                type="date"
                required
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fund-cc" className="block text-[11px] font-semibold mb-1">
                Finance Cost-Center Code (Optional)
              </label>
              <input
                id="fund-cc"
                value={costCenter}
                onChange={(e) => setCostCenter(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            Create Funding Award
          </button>
        </form>
      )}

      {awards.length === 0 ? (
        <EmptyState
          title="No Research Funding Awards"
          description="No funding awards have been recorded within your authorized scope."
        />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          <div className="space-y-2">
            {awards.map((a) => (
              <button
                key={a.id}
                type="button"
                onClick={() => void onSelectAward(a.id)}
                className={`w-full text-left p-3 rounded-xl border cursor-pointer ${
                  selected?.id === a.id
                    ? "border-[#2864E8] bg-[#2864E8]/10"
                    : "border-[var(--campus-border)] bg-[var(--campus-surface)]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-bold text-[#2864E8]">{a.award_code}</span>
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-500/15 uppercase font-semibold">
                    {a.status}
                  </span>
                </div>
                <div className="text-xs font-bold mt-1">
                  {a.funding_source} · {a.sponsor_name}
                </div>
                <div className="text-[11px] text-[var(--campus-muted)]">
                  {a.currency} {a.awarded_amount} (Allocated: {a.allocated_total} · Utilized:{" "}
                  {a.utilized_total})
                </div>
              </button>
            ))}
          </div>

          {selected && (
            <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-3">
              <div>
                <span className="text-[11px] font-bold text-[#2864E8]">{selected.award_code}</span>
                <h3 className="text-sm font-bold">{selected.funding_source}</h3>
                <p className="text-[11px] text-[var(--campus-muted)]">
                  Ref: {selected.award_reference_number} · Project: {selected.project_code} ·
                  Unallocated: {selected.currency} {selected.unallocated_amount}
                </p>
              </div>

              {canManageFunding && selected.status !== "completed" && selected.status !== "cancelled" && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    await onCreateAllocation(selected.id, {
                      budget_head: budgetHead,
                      description: allocDesc || null,
                      allocated_amount: allocAmount,
                      utilized_amount: utilAmount,
                    });
                    setAllocDesc("");
                  }}
                  className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
                >
                  <div className="text-xs font-bold">Allocate Budget Head</div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="alloc-head" className="block text-[11px] font-semibold mb-1">
                        Budget Head
                      </label>
                      <select
                        id="alloc-head"
                        value={budgetHead}
                        onChange={(e) => setBudgetHead(e.target.value as ResearchBudgetHead)}
                        className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="equipment">Equipment</option>
                        <option value="manpower">Manpower</option>
                        <option value="consumables">Consumables</option>
                        <option value="travel">Travel</option>
                        <option value="fellowship_stipend">Fellowship Stipend</option>
                        <option value="publication_fee">Publication Fee</option>
                        <option value="overhead">Overhead</option>
                        <option value="other">Other</option>
                      </select>
                    </div>
                    <div>
                      <label htmlFor="alloc-amt" className="block text-[11px] font-semibold mb-1">
                        Allocated Amount
                      </label>
                      <input
                        id="alloc-amt"
                        required
                        value={allocAmount}
                        onChange={(e) => setAllocAmount(e.target.value)}
                        className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="alloc-util" className="block text-[11px] font-semibold mb-1">
                        Utilized Amount
                      </label>
                      <input
                        id="alloc-util"
                        required
                        value={utilAmount}
                        onChange={(e) => setUtilAmount(e.target.value)}
                        className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="alloc-desc" className="block text-[11px] font-semibold mb-1">
                        Description
                      </label>
                      <input
                        id="alloc-desc"
                        value={allocDesc}
                        onChange={(e) => setAllocDesc(e.target.value)}
                        className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                  </div>
                  <button
                    type="submit"
                    disabled={busy}
                    className="px-3 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                  >
                    Add Allocation
                  </button>
                </form>
              )}

              <div className="space-y-1.5">
                <div className="text-[11px] font-bold">Allocations</div>
                {selectedAwardDetail?.allocations.length === 0 ? (
                  <p className="text-xs text-[var(--campus-muted)]">No budget heads allocated yet.</p>
                ) : (
                  selectedAwardDetail?.allocations.map((al) => (
                    <div
                      key={al.id}
                      className="p-2 rounded-lg bg-[var(--campus-canvas)] flex items-center justify-between text-xs"
                    >
                      <span>
                        <strong>{al.budget_head}</strong>
                        {al.description ? ` — ${al.description}` : ""}
                      </span>
                      <span>
                        {al.currency} {al.utilized_amount} / {al.allocated_amount}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Milestones & Deliverables View
// ---------------------------------------------------------------------------

export function ResearchMilestonesView({
  milestones,
  projects,
  canManageMilestones,
  canSubmitMilestones,
  onCreateMilestone,
  onSubmitDeliverable,
  onReviewMilestone,
  busy,
}: {
  milestones: ResearchMilestoneItem[];
  projects: ResearchProjectItem[];
  canManageMilestones: boolean;
  canSubmitMilestones: boolean;
  onCreateMilestone: (payload: {
    project_id: string;
    title: string;
    description?: string | null;
    planned_due_date: string;
  }) => Promise<void>;
  onSubmitDeliverable: (
    milestoneId: string,
    payload: {
      deliverable_description: string;
      evidence_reference_code?: string | null;
      evidence_summary?: string | null;
    }
  ) => Promise<void>;
  onReviewMilestone: (
    milestoneId: string,
    payload: { decision: "approved" | "revision_requested"; review_feedback?: string | null }
  ) => Promise<void>;
  busy: boolean;
}) {
  const [projectId, setProjectId] = useState("");
  const [title, setTitle] = useState("");
  const [dueDate, setDueDate] = useState("2026-09-30");

  const [submitId, setSubmitId] = useState<string | null>(null);
  const [delivDesc, setDelivDesc] = useState("");
  const [evidenceRef, setEvidenceRef] = useState("");

  const [reviewId, setReviewId] = useState<string | null>(null);
  const [reviewFb, setReviewFb] = useState("");

  return (
    <div className="space-y-4">
      {canManageMilestones && projects.length > 0 && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const pid = projectId || projects[0]?.id || "";
            if (!pid) return;
            await onCreateMilestone({
              project_id: pid,
              title,
              planned_due_date: dueDate,
            });
            setTitle("");
          }}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-end gap-3"
        >
          <div className="min-w-48 flex-1">
            <label htmlFor="mile-proj" className="block text-[11px] font-semibold mb-1">
              Project
            </label>
            <select
              id="mile-proj"
              value={projectId || projects[0]?.id || ""}
              onChange={(e) => setProjectId(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.project_code} — {p.title}
                </option>
              ))}
            </select>
          </div>
          <div className="min-w-48 flex-1">
            <label htmlFor="mile-title" className="block text-[11px] font-semibold mb-1">
              Milestone Title
            </label>
            <input
              id="mile-title"
              required
              minLength={3}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>
          <div>
            <label htmlFor="mile-due" className="block text-[11px] font-semibold mb-1">
              Planned Due Date
            </label>
            <input
              id="mile-due"
              type="date"
              required
              value={dueDate}
              onChange={(e) => setDueDate(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            Add Milestone
          </button>
        </form>
      )}

      {milestones.length === 0 ? (
        <EmptyState
          title="No Project Milestones"
          description="No milestones are scheduled under your authorized projects."
        />
      ) : (
        <div className="space-y-2">
          {milestones.map((m) => (
            <div
              key={m.id}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-bold">
                    {m.title}{" "}
                    <span className="text-[11px] font-normal text-[var(--campus-muted)]">
                      ({m.project_code})
                    </span>
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    Due: {m.planned_due_date} · Status: <strong>{m.status}</strong> · Submission:{" "}
                    <strong>{m.submission_state}</strong>
                    {m.evidence_reference_code ? ` · Ref: ${m.evidence_reference_code}` : ""}
                  </div>
                </div>
                <div className="flex gap-1.5">
                  {canSubmitMilestones && m.status !== "completed" && m.status !== "cancelled" && (
                    <button
                      type="button"
                      onClick={() => {
                        setSubmitId(m.id);
                        setDelivDesc(m.deliverable_description ?? "");
                        setEvidenceRef(m.evidence_reference_code ?? "");
                      }}
                      className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                    >
                      Submit Deliverable
                    </button>
                  )}
                  {canManageMilestones && m.submission_state === "submitted" && (
                    <button
                      type="button"
                      onClick={() => {
                        setReviewId(m.id);
                        setReviewFb("");
                      }}
                      className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                    >
                      Review Deliverable
                    </button>
                  )}
                </div>
              </div>

              {m.deliverable_description && (
                <p className="text-xs text-[var(--campus-text)] bg-[var(--campus-canvas)] p-2 rounded-lg">
                  {m.deliverable_description}
                </p>
              )}

              {submitId === m.id && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    await onSubmitDeliverable(m.id, {
                      deliverable_description: delivDesc,
                      evidence_reference_code: evidenceRef || null,
                    });
                    setSubmitId(null);
                  }}
                  className="p-3 rounded-lg border border-[#2864E8]/40 bg-[#2864E8]/5 space-y-2"
                >
                  <div>
                    <label htmlFor={`deliv-${m.id}`} className="block text-[11px] font-semibold mb-1">
                      Deliverable Summary
                    </label>
                    <textarea
                      id={`deliv-${m.id}`}
                      required
                      minLength={5}
                      rows={2}
                      value={delivDesc}
                      onChange={(e) => setDelivDesc(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                  <div>
                    <label htmlFor={`evref-${m.id}`} className="block text-[11px] font-semibold mb-1">
                      Institutional Reference Code (No file paths/URLs)
                    </label>
                    <input
                      id={`evref-${m.id}`}
                      value={evidenceRef}
                      onChange={(e) => setEvidenceRef(e.target.value)}
                      placeholder="e.g. DOC-RES-2026-01"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-3 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                    >
                      Submit
                    </button>
                    <button
                      type="button"
                      onClick={() => setSubmitId(null)}
                      className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              )}

              {reviewId === m.id && (
                <div className="p-3 rounded-lg border border-[#2864E8]/40 bg-[#2864E8]/5 space-y-2">
                  <label htmlFor={`revfb-${m.id}`} className="block text-[11px] font-semibold">
                    Review Feedback
                  </label>
                  <input
                    id={`revfb-${m.id}`}
                    value={reviewFb}
                    onChange={(e) => setReviewFb(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        await onReviewMilestone(m.id, {
                          decision: "approved",
                          review_feedback: reviewFb || null,
                        });
                        setReviewId(null);
                      }}
                      className="px-3 py-1 rounded-lg bg-emerald-600 text-white text-xs font-semibold cursor-pointer"
                    >
                      Approve &amp; Complete
                    </button>
                    <button
                      type="button"
                      disabled={busy || reviewFb.trim().length < 3}
                      onClick={async () => {
                        await onReviewMilestone(m.id, {
                          decision: "revision_requested",
                          review_feedback: reviewFb,
                        });
                        setReviewId(null);
                      }}
                      className="px-3 py-1 rounded-lg bg-amber-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Request Revision
                    </button>
                    <button
                      type="button"
                      onClick={() => setReviewId(null)}
                      className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Publications & Outputs View
// ---------------------------------------------------------------------------

export function ResearchPublicationsView({
  publications,
  departments,
  projects,
  canManagePublications,
  canVerifyPublications,
  isStudentView,
  onCreatePublication,
  onVerifyPublication,
  busy,
}: {
  publications: ResearchPublicationItem[];
  departments: ResearchDepartmentOption[];
  projects: ResearchProjectItem[];
  canManagePublications: boolean;
  canVerifyPublications: boolean;
  isStudentView: boolean;
  onCreatePublication: (payload: {
    project_id?: string | null;
    department_id: string;
    title: string;
    output_type: ResearchOutputType;
    publication_date?: string | null;
    doi?: string | null;
    venue_name?: string | null;
    submit_for_verification?: boolean;
    authors: Array<{ author_name: string; author_order: number; is_corresponding: boolean }>;
  }) => Promise<void>;
  onVerifyPublication: (
    publicationId: string,
    payload: { verification_status: "verified" | "needs_revision" | "rejected"; verification_notes?: string | null }
  ) => Promise<void>;
  busy: boolean;
}) {
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [outputType, setOutputType] = useState<ResearchOutputType>("journal_article");
  const [deptId, setDeptId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [pubDate, setPubDate] = useState("2026-08-15");
  const [doi, setDoi] = useState("");
  const [venueName, setVenueName] = useState("");
  const [authorName, setAuthorName] = useState("");

  const [verifyId, setVerifyId] = useState<string | null>(null);
  const [verifyNotes, setVerifyNotes] = useState("");

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-[var(--campus-muted)]">
          Research outputs and explicit institutional verification states (supplying a DOI alone does
          not verify an output).
        </p>
        {canManagePublications && (
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            {showCreate ? "Hide Form" : "Register Output"}
          </button>
        )}
      </div>

      {showCreate && canManagePublications && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const dId = deptId || departments[0]?.id || "";
            if (!dId) return;
            await onCreatePublication({
              project_id: projectId || null,
              department_id: dId,
              title,
              output_type: outputType,
              publication_date: pubDate || null,
              doi: doi || null,
              venue_name: venueName || null,
              submit_for_verification: true,
              authors: [{ author_name: authorName, author_order: 1, is_corresponding: true }],
            });
            setTitle("");
            setDoi("");
            setVenueName("");
            setAuthorName("");
            setShowCreate(false);
          }}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label htmlFor="pub-title" className="block text-[11px] font-semibold mb-1">
                Output Title
              </label>
              <input
                id="pub-title"
                required
                minLength={3}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="pub-type" className="block text-[11px] font-semibold mb-1">
                Output Type
              </label>
              <select
                id="pub-type"
                value={outputType}
                onChange={(e) => setOutputType(e.target.value as ResearchOutputType)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="journal_article">Journal Article</option>
                <option value="conference_paper">Conference Paper</option>
                <option value="book">Book</option>
                <option value="book_chapter">Book Chapter</option>
                <option value="patent_reference">Patent Reference</option>
                <option value="dataset">Dataset</option>
                <option value="other">Other</option>
              </select>
            </div>
            <div>
              <label htmlFor="pub-dept" className="block text-[11px] font-semibold mb-1">
                Department
              </label>
              <select
                id="pub-dept"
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
              <label htmlFor="pub-proj" className="block text-[11px] font-semibold mb-1">
                Linked Project (Optional)
              </label>
              <select
                id="pub-proj"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">Independent Output</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.project_code} — {p.title}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="pub-author" className="block text-[11px] font-semibold mb-1">
                Corresponding Author Name
              </label>
              <input
                id="pub-author"
                required
                minLength={2}
                value={authorName}
                onChange={(e) => setAuthorName(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="pub-doi" className="block text-[11px] font-semibold mb-1">
                DOI (Optional)
              </label>
              <input
                id="pub-doi"
                value={doi}
                onChange={(e) => setDoi(e.target.value)}
                placeholder="10.1109/EXAMPLE.2026.01"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="pub-venue" className="block text-[11px] font-semibold mb-1">
                Journal / Conference / Publisher
              </label>
              <input
                id="pub-venue"
                value={venueName}
                onChange={(e) => setVenueName(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="pub-date" className="block text-[11px] font-semibold mb-1">
                Publication Date
              </label>
              <input
                id="pub-date"
                type="date"
                value={pubDate}
                onChange={(e) => setPubDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            Register &amp; Submit for Verification
          </button>
        </form>
      )}

      {publications.length === 0 ? (
        <EmptyState
          title="No Research Outputs Recorded"
          description="No publications or outputs match your authorized role scope."
        />
      ) : (
        <div className="space-y-2">
          {publications.map((pub) => (
            <div
              key={pub.id}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="text-xs font-bold">
                    <span className="text-[#2864E8] mr-1.5">{pub.output_code}</span>
                    {pub.title}
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {pub.output_type} · {pub.venue_name ?? "Venue N/A"} ·{" "}
                    {pub.doi ? `DOI: ${pub.doi}` : "No DOI"} · Authors:{" "}
                    {pub.authors.map((a) => a.author_name).join(", ") || "N/A"}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-[#8264E8]/15 font-bold uppercase">
                    {pub.verification_status}
                  </span>
                  {canVerifyPublications && pub.verification_status !== "verified" && (
                    <button
                      type="button"
                      onClick={() => {
                        setVerifyId(pub.id);
                        setVerifyNotes("");
                      }}
                      className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                    >
                      Verify Output
                    </button>
                  )}
                </div>
              </div>

              {!isStudentView && pub.internal_notes && (
                <div className="text-[11px] p-2 rounded bg-amber-500/10 text-amber-800 dark:text-amber-300">
                  Internal Notes: {pub.internal_notes}
                </div>
              )}

              {verifyId === pub.id && (
                <div className="p-3 rounded-lg border border-[#2864E8]/40 bg-[#2864E8]/5 space-y-2">
                  <label htmlFor={`ver-notes-${pub.id}`} className="block text-[11px] font-semibold">
                    Verification Notes
                  </label>
                  <input
                    id={`ver-notes-${pub.id}`}
                    value={verifyNotes}
                    onChange={(e) => setVerifyNotes(e.target.value)}
                    placeholder="Bibliographic verification notes..."
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        await onVerifyPublication(pub.id, {
                          verification_status: "verified",
                          verification_notes: verifyNotes || null,
                        });
                        setVerifyId(null);
                      }}
                      className="px-3 py-1 rounded-lg bg-emerald-600 text-white text-xs font-semibold cursor-pointer"
                    >
                      Confirm Verified
                    </button>
                    <button
                      type="button"
                      disabled={busy || verifyNotes.trim().length < 3}
                      onClick={async () => {
                        await onVerifyPublication(pub.id, {
                          verification_status: "needs_revision",
                          verification_notes: verifyNotes,
                        });
                        setVerifyId(null);
                      }}
                      className="px-3 py-1 rounded-lg bg-amber-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Needs Revision
                    </button>
                    <button
                      type="button"
                      onClick={() => setVerifyId(null)}
                      className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Reports & Audit Trail View
// ---------------------------------------------------------------------------

export function ResearchReportsView({
  reports,
  auditEvents,
  canViewAudit,
}: {
  reports: ResearchReportsResponse | null;
  auditEvents: ResearchAuditEventItem[];
  canViewAudit: boolean;
}) {
  if (!reports) {
    return (
      <EmptyState
        title="No Research Report Data"
        description="Institutional research reporting metrics are not available for your current scope."
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
          <div className="text-[11px] text-[var(--campus-muted)]">Total Projects</div>
          <div className="text-lg font-bold">{reports.summary.total_projects}</div>
          <div className="text-[11px] text-emerald-800 dark:text-emerald-300">
            {reports.summary.active_projects} Active
          </div>
        </div>
        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
          <div className="text-[11px] text-[var(--campus-muted)]">Proposals</div>
          <div className="text-lg font-bold">{reports.summary.total_proposals}</div>
          <div className="text-[11px] text-[var(--campus-muted)]">
            {reports.summary.pending_review_proposals} Pending Review
          </div>
        </div>
        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
          <div className="text-[11px] text-[var(--campus-muted)]">Funding Awards</div>
          <div className="text-lg font-bold">{reports.summary.total_funding_awards}</div>
          <div className="text-[11px] text-[var(--campus-muted)]">
            {reports.summary.funding_totals_by_currency
              .map((c) => `${c.currency} ${c.awarded_total}`)
              .join(" · ") || "No active currency totals"}
          </div>
        </div>
        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
          <div className="text-[11px] text-[var(--campus-muted)]">Publications</div>
          <div className="text-lg font-bold">{reports.summary.total_publications}</div>
          <div className="text-[11px] text-[#2864E8]">
            {reports.summary.verified_publications} Verified
          </div>
        </div>
      </div>

      <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
        <h3 className="text-xs font-bold">Department Research Breakdown</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead>
              <tr className="border-b border-[var(--campus-border)] text-[11px] text-[var(--campus-muted)]">
                <th className="py-1.5 pr-3">Department</th>
                <th className="py-1.5 pr-3">Projects</th>
                <th className="py-1.5 pr-3">Active</th>
                <th className="py-1.5 pr-3">Proposals</th>
                <th className="py-1.5">Verified Outputs</th>
              </tr>
            </thead>
            <tbody>
              {reports.department_breakdown.map((d) => (
                <tr key={d.department_id} className="border-b border-[var(--campus-border)]/50">
                  <td className="py-1.5 pr-3 font-semibold">
                    {d.department_code} — {d.department_name}
                  </td>
                  <td className="py-1.5 pr-3">{d.project_count}</td>
                  <td className="py-1.5 pr-3">{d.active_project_count}</td>
                  <td className="py-1.5 pr-3">{d.proposal_count}</td>
                  <td className="py-1.5">{d.verified_publication_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {canViewAudit && auditEvents.length > 0 && (
        <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
          <h3 className="text-xs font-bold">Recent Research Governance Audit Trail</h3>
          <ul className="space-y-1 text-[11px] text-[var(--campus-muted)]">
            {auditEvents.map((ev) => (
              <li key={ev.id}>
                <strong>{ev.action}</strong> ({ev.entity_type})
                {ev.actor_name ? ` by ${ev.actor_name}` : ""}
                {ev.reason ? ` — ${ev.reason}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
