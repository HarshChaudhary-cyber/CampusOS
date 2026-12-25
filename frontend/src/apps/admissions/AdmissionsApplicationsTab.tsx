"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  CheckCircle2,
  Clock,
  FileCheck2,
  GraduationCap,
  Plus,
  Search,
  Send,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import {
  AcademicYearItem,
  AdmissionCycleDetailItem,
  AdmissionCycleSummaryItem,
  ApplicantSummaryItem,
  ApplicationDetailItem,
  ApplicationStatus,
  ApplicationSummaryItem,
  ProgramItem,
} from "@/types/api";
import { convertApprovedApplication, formatSisApiError } from "@/lib/sis-client";
import {
  createApplication,
  decideApplication,
  fetchAdmissionCycleDetail,
  fetchApplicationDetail,
  formatAdmissionsApiError,
  reviewApplication,
  submitApplication,
  updateApplicationDraft,
  withdrawApplication,
} from "@/lib/admissions-client";
import {
  AdmissionsStatusBadge,
  APPLICATION_STATUS_LABELS,
  DynamicApplicationForm,
  formatShortDateTime,
  PendingConfirmation,
} from "@/apps/admissions/admissions-helpers";
import { EmptyState } from "@/components/ui/StatusStates";

export function AdmissionsApplicationsTab({
  currentUserId,
  applications,
  total,
  page,
  pageSize,
  searchQuery,
  cycleFilterId,
  programFilterId,
  statusFilter,
  cycles,
  applicants,
  programsCatalog,
  academicYears = [],
  selectedApplicationId,
  canCreateApplications,
  canReviewApplications,
  canDecideApplications,
  canConvertStudents = false,
  busy,
  onSearchChange,
  onCycleFilterChange,
  onProgramFilterChange,
  onStatusFilterChange,
  onPageChange,
  onSelectApplicationId,
  onBusyChange,
  onError,
  onSuccess,
  onSessionExpired,
  onConfirm,
  onReload,
}: {
  currentUserId: string;
  applications: ApplicationSummaryItem[];
  total: number;
  page: number;
  pageSize: number;
  searchQuery: string;
  cycleFilterId: string;
  programFilterId: string;
  statusFilter: string;
  cycles: AdmissionCycleSummaryItem[];
  applicants: ApplicantSummaryItem[];
  programsCatalog: ProgramItem[];
  academicYears?: AcademicYearItem[];
  selectedApplicationId: string | null;
  canCreateApplications: boolean;
  canReviewApplications: boolean;
  canDecideApplications: boolean;
  canConvertStudents?: boolean;
  busy: boolean;
  onSearchChange: (q: string) => void;
  onCycleFilterChange: (id: string) => void;
  onProgramFilterChange: (id: string) => void;
  onStatusFilterChange: (s: string) => void;
  onPageChange: (p: number) => void;
  onSelectApplicationId: (id: string | null) => void;
  onBusyChange: (b: boolean) => void;
  onError: (msg: string) => void;
  onSuccess: (msg: string) => void;
  onSessionExpired: () => void;
  onConfirm: (pending: PendingConfirmation) => void;
  onReload: () => Promise<void>;
}) {
  const [selectedDetail, setSelectedDetail] = useState<ApplicationDetailItem | null>(null);
  const [selectedCycleForDetail, setSelectedCycleForDetail] =
    useState<AdmissionCycleDetailItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // Create Draft Application form state
  const [createOpen, setCreateOpen] = useState(false);
  const [createCycleId, setCreateCycleId] = useState("");
  const [createCycleDetail, setCreateCycleDetail] = useState<AdmissionCycleDetailItem | null>(null);
  const [createProgramId, setCreateProgramId] = useState("");
  const [createApplicantId, setCreateApplicantId] = useState("");
  const [createAnswers, setCreateAnswers] = useState<Record<string, unknown>>({});

  // Edit / Review / Reject / Withdraw / Convert controls inside detail view
  const [draftAnswers, setDraftAnswers] = useState<Record<string, unknown>>({});
  const [reviewNotes, setReviewNotes] = useState("");
  const [decisionNotes, setDecisionNotes] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [convertAcademicYearId, setConvertAcademicYearId] = useState("");
  const [convertPreferredName, setConvertPreferredName] = useState("");
  const [convertInstitutionalEmail, setConvertInstitutionalEmail] = useState("");
  const [convertNotes, setConvertNotes] = useState("");

  const openCycles = useMemo(() => cycles.filter((c) => c.status === "open"), [cycles]);
  const onErrorRef = useRef(onError);
  const onSessionExpiredRef = useRef(onSessionExpired);
  useEffect(() => {
    onErrorRef.current = onError;
    onSessionExpiredRef.current = onSessionExpired;
  }, [onError, onSessionExpired]);

  useEffect(() => {
    if (!selectedApplicationId) {
      setSelectedDetail(null);
      setSelectedCycleForDetail(null);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    fetchApplicationDetail(selectedApplicationId)
      .then(async (detail) => {
        if (cancelled) return;
        setSelectedDetail(detail);
        setDraftAnswers(detail.submitted_data ?? {});
        setReviewNotes("");
        setDecisionNotes("");
        setWithdrawReason("");
        setConvertAcademicYearId("");
        setConvertPreferredName("");
        setConvertInstitutionalEmail("");
        setConvertNotes("");
        const cycleDet = await fetchAdmissionCycleDetail(detail.cycle_id).catch(() => null);
        if (!cancelled) setSelectedCycleForDetail(cycleDet);
      })
      .catch((err) => {
        if (cancelled) return;
        const parsed = formatAdmissionsApiError(err, "Failed to load application details.");
        if (parsed.isSessionExpired) onSessionExpiredRef.current();
        onErrorRef.current(parsed.message);
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedApplicationId]);

  const handleSelectCreateCycle = async (cid: string) => {
    setCreateCycleId(cid);
    setCreateProgramId("");
    setCreateAnswers({});
    if (!cid) {
      setCreateCycleDetail(null);
      return;
    }
    try {
      const det = await fetchAdmissionCycleDetail(cid);
      setCreateCycleDetail(det);
      const firstActive = det.programs.find((p) => p.is_active);
      if (firstActive) setCreateProgramId(firstActive.program_id);
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to load selected cycle.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    }
  };

  const handleCreateDraft = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!createCycleId || !createProgramId || !createApplicantId) {
      onError("Select an open admission cycle, an active supported program, and an applicant.");
      return;
    }
    onBusyChange(true);
    try {
      const created = await createApplication({
        cycle_id: createCycleId,
        applicant_id: createApplicantId,
        program_id: createProgramId,
        submitted_data: createAnswers,
      });
      onSuccess(`Created draft application ${created.application_number}.`);
      setCreateOpen(false);
      onSelectApplicationId(created.id);
      await onReload();
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to create application.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    } finally {
      onBusyChange(false);
    }
  };

  const handleSaveDraftAnswers = async () => {
    if (!selectedDetail) return;
    onBusyChange(true);
    try {
      const updated = await updateApplicationDraft(selectedDetail.id, draftAnswers);
      setSelectedDetail(updated);
      setDraftAnswers(updated.submitted_data ?? {});
      onSuccess(`Saved draft answers for ${updated.application_number}.`);
      await onReload();
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to save draft answers.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    } finally {
      onBusyChange(false);
    }
  };

  const reloadDetailAndList = async (id: string) => {
    const refreshed = await fetchApplicationDetail(id);
    setSelectedDetail(refreshed);
    setDraftAnswers(refreshed.submitted_data ?? {});
    await onReload();
  };

  const handleSubmitDraft = () => {
    if (!selectedDetail) return;
    onConfirm({
      title: `Submit ${selectedDetail.application_number}?`,
      detail:
        "Validates all required application form fields inside the active application window and moves status from Draft to Submitted.",
      confirmLabel: "Submit Application",
      run: async () => {
        await submitApplication(selectedDetail.id);
        onSuccess(`Application ${selectedDetail.application_number} submitted for review.`);
        await reloadDetailAndList(selectedDetail.id);
      },
    });
  };

  const handleStartReview = () => {
    if (!selectedDetail) return;
    onConfirm({
      title: `Begin Review for ${selectedDetail.application_number}?`,
      detail: "Transitions status from Submitted to Under Review and records reviewer metadata.",
      confirmLabel: "Move to Under Review",
      run: async () => {
        await reviewApplication(selectedDetail.id, reviewNotes.trim() || null);
        onSuccess(`Application ${selectedDetail.application_number} is now Under Review.`);
        await reloadDetailAndList(selectedDetail.id);
      },
    });
  };

  const handleApprove = () => {
    if (!selectedDetail) return;
    onConfirm({
      title: `Approve ${selectedDetail.application_number}?`,
      detail: `Marks ${selectedDetail.applicant_name}'s application for ${selectedDetail.program_code} as Approved. Enforces maker-checker rules and writes an audit event.`,
      confirmLabel: "Approve Application",
      run: async () => {
        await decideApplication(selectedDetail.id, {
          decision: "approved",
          notes: decisionNotes.trim() || null,
        });
        onSuccess(`Application ${selectedDetail.application_number} approved.`);
        await reloadDetailAndList(selectedDetail.id);
      },
    });
  };

  const handleReject = () => {
    if (!selectedDetail) return;
    if (!decisionNotes.trim()) {
      onError("Decision notes are required when rejecting an application.");
      return;
    }
    onConfirm({
      title: `Reject ${selectedDetail.application_number}?`,
      detail:
        "Marks this application as Rejected (terminal status). Decision notes will be recorded in status history.",
      confirmLabel: "Reject Application",
      destructive: true,
      run: async () => {
        await decideApplication(selectedDetail.id, {
          decision: "rejected",
          notes: decisionNotes.trim(),
        });
        onSuccess(`Application ${selectedDetail.application_number} rejected.`);
        await reloadDetailAndList(selectedDetail.id);
      },
    });
  };

  const handleWithdraw = () => {
    if (!selectedDetail) return;
    if (withdrawReason.trim().length < 3) {
      onError("Provide a withdrawal reason of at least 3 characters.");
      return;
    }
    onConfirm({
      title: `Withdraw ${selectedDetail.application_number}?`,
      detail:
        "Marks this application as Withdrawn (terminal outcome). Historical status logs are preserved.",
      confirmLabel: "Withdraw Application",
      destructive: true,
      run: async () => {
        await withdrawApplication(selectedDetail.id, withdrawReason.trim());
        onSuccess(`Application ${selectedDetail.application_number} withdrawn.`);
        await reloadDetailAndList(selectedDetail.id);
      },
    });
  };

  const handleConvertToStudent = () => {
    if (!selectedDetail) return;
    onConfirm({
      title: `Convert ${selectedDetail.application_number} to Student Record?`,
      detail: `Allocates a unique institutional student number and enrolls ${selectedDetail.applicant_name} in ${selectedDetail.program_code} — ${selectedDetail.program_name}.`,
      confirmLabel: "Create Student Record",
      run: async () => {
        try {
          const created = await convertApprovedApplication({
            application_id: selectedDetail.id,
            academic_year_id: convertAcademicYearId || undefined,
            preferred_name: convertPreferredName.trim() || undefined,
            institutional_email: convertInstitutionalEmail.trim() || undefined,
            notes: convertNotes.trim() || undefined,
          });
          onSuccess(
            `Created student record ${created.student_number} from application ${selectedDetail.application_number}.`
          );
          await reloadDetailAndList(selectedDetail.id);
        } catch (err) {
          onError(formatSisApiError(err, "Unable to convert application to student record."));
        }
      },
    });
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const makerCheckerBlocked =
    selectedDetail !== null &&
    (currentUserId === selectedDetail.created_by_user_id ||
      currentUserId === selectedDetail.submitted_by_user_id);

  const cycleIsOpenForDetail =
    selectedCycleForDetail === null || selectedCycleForDetail.status === "open";
  const canEditDraft =
    selectedDetail?.status === "draft" && canCreateApplications && cycleIsOpenForDetail;
  const canSubmit =
    selectedDetail?.status === "draft" && canCreateApplications && cycleIsOpenForDetail;
  const canReview = selectedDetail?.status === "submitted" && canReviewApplications;
  const canDecide = selectedDetail?.status === "under_review" && canDecideApplications;
  const canConvert =
    selectedDetail?.status === "approved" &&
    !selectedDetail.converted_student_id &&
    canConvertStudents;
  const canWithdraw =
    selectedDetail !== null &&
    !selectedDetail.converted_student_id &&
    canCreateApplications &&
    ["draft", "submitted", "under_review", "approved"].includes(selectedDetail.status);

  return (
    <div className="space-y-4">
      <div className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[11px] text-[var(--campus-muted)]">
        <strong>Application Lifecycle:</strong> Draft → Submitted → Under Review → Approved or
        Rejected · <em>Withdrawn</em> is permitted prior to final rejection/withdrawal.
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search
              className="w-3.5 h-3.5 text-[var(--campus-muted)] absolute left-2.5 top-2.5"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Search applications"
              value={searchQuery}
              onChange={(e) => {
                onPageChange(0);
                onSearchChange(e.target.value);
              }}
              placeholder="Search number or applicant..."
              className="pl-8 pr-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            />
          </div>

          <select
            aria-label="Filter applications by cycle"
            value={cycleFilterId}
            onChange={(e) => {
              onPageChange(0);
              onCycleFilterChange(e.target.value);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All cycles</option>
            {cycles.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} ({APPLICATION_STATUS_LABELS[c.status as ApplicationStatus] ?? c.status})
              </option>
            ))}
          </select>

          <select
            aria-label="Filter applications by program"
            value={programFilterId}
            onChange={(e) => {
              onPageChange(0);
              onProgramFilterChange(e.target.value);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All programs</option>
            {programsCatalog.map((p) => (
              <option key={p.id} value={p.id}>
                {p.code} — {p.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter applications by status"
            value={statusFilter}
            onChange={(e) => {
              onPageChange(0);
              onStatusFilterChange(e.target.value);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All statuses</option>
            {(Object.keys(APPLICATION_STATUS_LABELS) as ApplicationStatus[]).map((st) => (
              <option key={st} value={st}>
                {APPLICATION_STATUS_LABELS[st]}
              </option>
            ))}
          </select>
        </div>

        {canCreateApplications && (
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setCreateOpen((v) => !v);
              if (!createOpen && openCycles[0] && !createCycleId) {
                void handleSelectCreateCycle(openCycles[0].id);
              }
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] hover:bg-[#1f54c9] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            <span>New Application</span>
          </button>
        )}
      </div>

      {createOpen && canCreateApplications && (
        <form
          onSubmit={(e) => void handleCreateDraft(e)}
          className="p-4 rounded-xl border border-[#2864E8]/40 bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold">Create Draft Application</h3>
            <button
              type="button"
              onClick={() => setCreateOpen(false)}
              className="text-xs text-[var(--campus-muted)] hover:underline cursor-pointer"
            >
              Cancel
            </button>
          </div>

          {openCycles.length === 0 ? (
            <p className="text-xs text-amber-600 dark:text-amber-300">
              No admission cycles are currently Open. Open an admission cycle within its application
              window before creating applications.
            </p>
          ) : (
            <>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div>
                  <label htmlFor="app-create-cycle" className="block text-[11px] font-semibold mb-1">
                    Open Admission Cycle
                  </label>
                  <select
                    id="app-create-cycle"
                    required
                    value={createCycleId}
                    onChange={(e) => void handleSelectCreateCycle(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select open cycle...</option>
                    {openCycles.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="app-create-program"
                    className="block text-[11px] font-semibold mb-1"
                  >
                    Program in Cycle
                  </label>
                  <select
                    id="app-create-program"
                    required
                    value={createProgramId}
                    onChange={(e) => setCreateProgramId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select program...</option>
                    {(createCycleDetail?.programs ?? [])
                      .filter((p) => p.is_active)
                      .map((p) => (
                        <option key={p.program_id} value={p.program_id}>
                          {p.program_code} — {p.program_name}
                        </option>
                      ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="app-create-applicant"
                    className="block text-[11px] font-semibold mb-1"
                  >
                    Existing Applicant
                  </label>
                  <select
                    id="app-create-applicant"
                    required
                    value={createApplicantId}
                    onChange={(e) => setCreateApplicantId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select applicant...</option>
                    {applicants
                      .filter((a) => a.status === "active")
                      .map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.full_name} ({a.normalized_email})
                        </option>
                      ))}
                  </select>
                </div>
              </div>

              {createCycleDetail?.form_schema && (
                <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]/50 space-y-2">
                  <p className="text-[11px] font-semibold">
                    Form Answers (Optional while Draft; required fields validated on Submit)
                  </p>
                  <DynamicApplicationForm
                    fields={createCycleDetail.form_schema.fields}
                    values={createAnswers}
                    idPrefix="create-app"
                    onChange={setCreateAnswers}
                  />
                </div>
              )}

              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Create Draft Application</span>
                </button>
              </div>
            </>
          )}
        </form>
      )}

      {applications.length === 0 ? (
        <EmptyState
          title="No applications match your filter"
          description="No institutional applications are currently visible under your scope and filters."
        />
      ) : (
        <div className="space-y-2">
          <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
            <table className="w-full text-left text-xs">
              <thead className="bg-[var(--campus-canvas)] text-[11px] uppercase text-[var(--campus-muted)]">
                <tr>
                  <th className="px-3 py-2">Application #</th>
                  <th className="px-3 py-2">Applicant</th>
                  <th className="px-3 py-2">Cycle / Program</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--campus-border)]">
                {applications.map((app) => (
                  <tr key={app.id} className="bg-[var(--campus-surface)]">
                    <td className="px-3 py-2 font-mono font-bold">{app.application_number}</td>
                    <td className="px-3 py-2">
                      <div className="font-semibold">{app.applicant_name}</div>
                      <div className="text-[10px] text-[var(--campus-muted)] font-mono">
                        {app.applicant_email}
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <div>
                        {app.cycle_code} · <strong>{app.program_code}</strong>
                      </div>
                      <div className="text-[10px] text-[var(--campus-muted)]">{app.program_name}</div>
                    </td>
                    <td className="px-3 py-2">
                      <AdmissionsStatusBadge status={app.status} />
                    </td>
                    <td className="px-3 py-2 text-right">
                      <button
                        type="button"
                        onClick={() => onSelectApplicationId(app.id)}
                        className="px-2.5 py-1 rounded border border-[var(--campus-border)] hover:border-[#2864E8] text-[11px] font-semibold cursor-pointer"
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-between pt-1 text-xs">
              <span className="text-[var(--campus-muted)]">
                Showing {page * pageSize + 1}–{Math.min((page + 1) * pageSize, total)} of {total}
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  disabled={page === 0}
                  onClick={() => onPageChange(page - 1)}
                  className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page + 1 >= totalPages}
                  onClick={() => onPageChange(page + 1)}
                  className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {detailLoading && (
        <p className="text-xs text-[var(--campus-muted)]">Loading application workspace...</p>
      )}

      {selectedDetail && (
        <section
          aria-label={`Application Detail ${selectedDetail.application_number}`}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-bold font-mono">{selectedDetail.application_number}</h3>
                <AdmissionsStatusBadge status={selectedDetail.status} />
                <span className="text-xs font-semibold">{selectedDetail.applicant_name}</span>
              </div>
              <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                Cycle: {selectedDetail.cycle_code} · Program: {selectedDetail.program_code} —{" "}
                {selectedDetail.program_name}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onSelectApplicationId(null)}
              className="text-xs text-[var(--campus-muted)] hover:underline cursor-pointer"
            >
              Close Application
            </button>
          </div>

          <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2.5">
            <h4 className="text-xs font-bold">Form Responses</h4>
            {selectedCycleForDetail?.form_schema ? (
              <DynamicApplicationForm
                fields={selectedCycleForDetail.form_schema.fields}
                values={canEditDraft ? draftAnswers : selectedDetail.submitted_data}
                disabled={!canEditDraft || busy}
                idPrefix={`edit-${selectedDetail.id}`}
                onChange={setDraftAnswers}
              />
            ) : (
              <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                {Object.entries(selectedDetail.submitted_data).map(([k, v]) => (
                  <div key={k}>
                    <dt className="text-[10px] uppercase text-[var(--campus-muted)] font-mono">
                      {k}
                    </dt>
                    <dd className="font-medium">{String(v)}</dd>
                  </div>
                ))}
              </dl>
            )}

            {(canEditDraft || canSubmit) && (
              <div className="flex flex-wrap gap-2 pt-2">
                {canEditDraft && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleSaveDraftAnswers()}
                    className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer disabled:opacity-50"
                  >
                    Save Draft
                  </button>
                )}
                {canSubmit && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleSubmitDraft}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                  >
                    <Send className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Submit Application</span>
                  </button>
                )}
              </div>
            )}

            {selectedDetail.status === "draft" && !cycleIsOpenForDetail && (
              <p className="text-[11px] text-amber-600 dark:text-amber-300">
                Cycle {selectedDetail.cycle_code} is no longer Open; draft edits and submission are
                locked.
              </p>
            )}
          </div>

          {canReview && (
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
              <h4 className="text-xs font-bold">Start Application Review</h4>
              <label htmlFor="review-notes" className="block text-[11px] text-[var(--campus-muted)]">
                Review Notes (Optional)
              </label>
              <textarea
                id="review-notes"
                rows={2}
                value={reviewNotes}
                onChange={(e) => setReviewNotes(e.target.value)}
                placeholder="Initial eligibility or prerequisite review comments"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <button
                type="button"
                disabled={busy}
                onClick={handleStartReview}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#8264E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                <FileCheck2 className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Move to Under Review</span>
              </button>
            </div>
          )}

          {canDecide && (
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
              <h4 className="text-xs font-bold">Admission Decision</h4>
              {makerCheckerBlocked && (
                <div className="p-2 rounded-lg border border-amber-500/35 bg-amber-500/10 flex items-center gap-2 text-[11px]">
                  <ShieldAlert className="w-3.5 h-3.5 text-amber-600 shrink-0" aria-hidden="true" />
                  <span>
                    Maker-checker policy: you created or submitted this application, so self-approval
                    is disabled. A separate authorized reviewer must approve it.
                  </span>
                </div>
              )}
              <label htmlFor="decision-notes" className="block text-[11px] text-[var(--campus-muted)]">
                Decision Notes (Optional for approval, required for rejection)
              </label>
              <textarea
                id="decision-notes"
                rows={2}
                value={decisionNotes}
                onChange={(e) => setDecisionNotes(e.target.value)}
                placeholder="Record admission decision rationale"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={busy || makerCheckerBlocked}
                  onClick={handleApprove}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-40"
                >
                  <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Approve Application</span>
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleReject}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Reject Application</span>
                </button>
              </div>
            </div>
          )}

          {selectedDetail.converted_student_number && (
            <div
              role="status"
              className="p-3 rounded-lg border border-emerald-500/40 bg-emerald-500/10 flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <div className="flex items-center gap-2 font-semibold text-emerald-700 dark:text-emerald-300">
                <GraduationCap className="w-4 h-4 shrink-0" aria-hidden="true" />
                <span>
                  Enrolled Student Record:{" "}
                  <span className="font-mono">{selectedDetail.converted_student_number}</span>
                </span>
              </div>
              <Link
                href="/workspace/sis"
                className="text-xs font-semibold text-[#2864E8] hover:underline"
              >
                Open SIS Workspace →
              </Link>
            </div>
          )}

          {canConvert && (
            <div className="p-3 rounded-lg border border-[#2864E8]/35 bg-[var(--campus-surface)] space-y-2.5">
              <h4 className="text-xs font-bold flex items-center gap-1.5">
                <GraduationCap className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                <span>Convert Approved Application to Student Record (SIS)</span>
              </h4>
              <p className="text-[11px] text-[var(--campus-muted)]">
                Allocates a concurrency-safe student number and initializes the canonical student
                profile and academic program association.
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                <label className="space-y-1">
                  <span className="block text-[11px] font-medium">
                    Cohort Academic Year (Optional)
                  </span>
                  <select
                    aria-label="Conversion Academic Year"
                    value={convertAcademicYearId}
                    onChange={(e) => setConvertAcademicYearId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                  >
                    <option value="">Use Admission Cycle Cohort</option>
                    {academicYears.map((y) => (
                      <option key={y.id} value={y.id}>
                        {y.code} — {y.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] font-medium">
                    Institutional Email (Optional)
                  </span>
                  <input
                    type="email"
                    value={convertInstitutionalEmail}
                    onChange={(e) => setConvertInstitutionalEmail(e.target.value)}
                    placeholder="student@university.edu"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] font-medium">
                    Preferred Name (Optional)
                  </span>
                  <input
                    type="text"
                    value={convertPreferredName}
                    onChange={(e) => setConvertPreferredName(e.target.value)}
                    placeholder="Optional preferred display name"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] font-medium">Enrollment Notes (Optional)</span>
                  <input
                    type="text"
                    value={convertNotes}
                    onChange={(e) => setConvertNotes(e.target.value)}
                    placeholder="Initial SIS enrollment notes"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                  />
                </label>
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={handleConvertToStudent}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                <GraduationCap className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Convert to Student Record</span>
              </button>
            </div>
          )}

          {canWithdraw && (
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
              <h4 className="text-xs font-bold">Withdraw Application</h4>
              <label htmlFor="withdraw-reason" className="block text-[11px] text-[var(--campus-muted)]">
                Withdrawal Reason (Required)
              </label>
              <div className="flex flex-wrap gap-2">
                <input
                  id="withdraw-reason"
                  type="text"
                  value={withdrawReason}
                  onChange={(e) => setWithdrawReason(e.target.value)}
                  placeholder="Reason for withdrawing application"
                  className="flex-1 min-w-52 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleWithdraw}
                  className="px-3 py-1.5 rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  Withdraw
                </button>
              </div>
            </div>
          )}

          <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
            <h4 className="text-xs font-bold flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
              <span>Status History &amp; Provenance</span>
            </h4>
            <ul className="space-y-1.5 text-xs">
              {selectedDetail.status_history.map((h) => (
                <li
                  key={h.id}
                  className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                >
                  <div>
                    <span className="font-semibold">
                      {h.from_status
                        ? `${APPLICATION_STATUS_LABELS[h.from_status]} → ${APPLICATION_STATUS_LABELS[h.to_status]}`
                        : `Created as ${APPLICATION_STATUS_LABELS[h.to_status]}`}
                    </span>
                    {h.notes && (
                      <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">{h.notes}</p>
                    )}
                  </div>
                  <div className="text-[10px] text-[var(--campus-muted)] text-right">
                    <div>{formatShortDateTime(h.created_at)}</div>
                    <div className="font-mono">corr: {h.correlation_id ?? "-"}</div>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}
    </div>
  );
}
