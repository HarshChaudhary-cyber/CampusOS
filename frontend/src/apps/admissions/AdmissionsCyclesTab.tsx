"use client";

import React, { useState } from "react";
import { CalendarDays, CheckCircle2, Edit3, Plus, Search } from "lucide-react";
import {
  AcademicYearItem,
  AdmissionCycleDetailItem,
  AdmissionCycleStatus,
  AdmissionCycleSummaryItem,
  CycleProgramInput,
  FormFieldSchema,
  ProgramItem,
} from "@/types/api";
import {
  createAdmissionCycle,
  fetchAdmissionCycleDetail,
  formatAdmissionsApiError,
  transitionAdmissionCycleStatus,
  updateAdmissionCycle,
} from "@/lib/admissions-client";
import {
  AdmissionsStatusBadge,
  ALLOWED_CYCLE_TRANSITIONS,
  CYCLE_STATUS_EXPLANATIONS,
  CYCLE_STATUS_LABELS,
  formatShortDateTime,
  FormSchemaBuilder,
  PendingConfirmation,
} from "@/apps/admissions/admissions-helpers";
import { EmptyState } from "@/components/ui/StatusStates";

interface SelectedProgramDraft {
  enabled: boolean;
  intake_capacity: string;
  is_active: boolean;
}

export function AdmissionsCyclesTab({
  cycles,
  total,
  page,
  pageSize,
  searchQuery,
  statusFilter,
  programsCatalog,
  academicYears,
  canManageCycles,
  busy,
  onSearchChange,
  onStatusFilterChange,
  onPageChange,
  onBusyChange,
  onError,
  onSuccess,
  onSessionExpired,
  onConfirm,
  onReload,
}: {
  cycles: AdmissionCycleSummaryItem[];
  total: number;
  page: number;
  pageSize: number;
  searchQuery: string;
  statusFilter: string;
  programsCatalog: ProgramItem[];
  academicYears: AcademicYearItem[];
  canManageCycles: boolean;
  busy: boolean;
  onSearchChange: (q: string) => void;
  onStatusFilterChange: (s: string) => void;
  onPageChange: (nextPage: number) => void;
  onBusyChange: (b: boolean) => void;
  onError: (msg: string) => void;
  onSuccess: (msg: string) => void;
  onSessionExpired: () => void;
  onConfirm: (pending: PendingConfirmation) => void;
  onReload: () => Promise<void>;
}) {
  const [selectedCycle, setSelectedCycle] = useState<AdmissionCycleDetailItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // Create / edit cycle form state
  const [formOpen, setFormOpen] = useState(false);
  const [editingCycle, setEditingCycle] = useState<AdmissionCycleDetailItem | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [academicYearId, setAcademicYearId] = useState("");
  const [description, setDescription] = useState("");
  const [adminNotes, setAdminNotes] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [appOpenDate, setAppOpenDate] = useState("");
  const [appCloseDate, setAppCloseDate] = useState("");
  const [formFields, setFormFields] = useState<FormFieldSchema[]>([]);
  const [programSelections, setProgramSelections] = useState<Record<string, SelectedProgramDraft>>(
    {}
  );

  const openCreateForm = () => {
    setEditingCycle(null);
    setCode("");
    setName("");
    setAcademicYearId("");
    setDescription("");
    setAdminNotes("");
    setStartDate("");
    setEndDate("");
    setAppOpenDate("");
    setAppCloseDate("");
    setFormFields([]);
    const defaults: Record<string, SelectedProgramDraft> = {};
    for (const p of programsCatalog.filter((prog) => prog.status === "active")) {
      defaults[p.id] = { enabled: false, intake_capacity: "", is_active: true };
    }
    setProgramSelections(defaults);
    setFormOpen(true);
  };

  const openEditForm = (detail: AdmissionCycleDetailItem) => {
    setEditingCycle(detail);
    setCode(detail.code);
    setName(detail.name);
    setAcademicYearId(detail.academic_year_id ?? "");
    setDescription(detail.description ?? "");
    setAdminNotes(detail.admin_notes ?? "");
    setStartDate(detail.start_date);
    setEndDate(detail.end_date);
    setAppOpenDate(detail.application_open_date);
    setAppCloseDate(detail.application_close_date);
    setFormFields(detail.form_schema.fields);
    const map: Record<string, SelectedProgramDraft> = {};
    for (const p of programsCatalog.filter((prog) => prog.status === "active")) {
      map[p.id] = { enabled: false, intake_capacity: "", is_active: true };
    }
    for (const cp of detail.programs) {
      map[cp.program_id] = {
        enabled: true,
        intake_capacity: cp.intake_capacity !== null ? String(cp.intake_capacity) : "",
        is_active: cp.is_active,
      };
    }
    setProgramSelections(map);
    setFormOpen(true);
  };

  const loadDetail = async (cycleId: string) => {
    setDetailLoading(true);
    try {
      const detail = await fetchAdmissionCycleDetail(cycleId);
      setSelectedCycle(detail);
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to load admission cycle details.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    } finally {
      setDetailLoading(false);
    }
  };

  const validateCycleFormLocally = (): string | null => {
    if (!editingCycle && code.trim().length < 2) {
      return "Cycle code must be at least 2 characters.";
    }
    if (name.trim().length < 2) {
      return "Cycle name must be at least 2 characters.";
    }
    if (!startDate || !endDate || !appOpenDate || !appCloseDate) {
      return "Cycle start/end dates and application open/close dates are required.";
    }
    if (startDate >= endDate) {
      return "Cycle start_date must be strictly before end_date.";
    }
    if (appOpenDate > appCloseDate) {
      return "application_open_date must be on or before application_close_date.";
    }
    if (appOpenDate < startDate || appCloseDate > endDate) {
      return "Application open and close dates must fall within [start_date, end_date].";
    }
    const seenKeys = new Set<string>();
    for (const f of formFields) {
      if (!/^[a-z][a-z0-9_]{0,63}$/.test(f.key.trim())) {
        return `Invalid form field key "${f.key}". Use lowercase letters, digits, or '_'.`;
      }
      if (seenKeys.has(f.key.trim())) {
        return `Duplicate form field key "${f.key}".`;
      }
      seenKeys.add(f.key.trim());
      if (!f.label.trim()) {
        return `Form field "${f.key}" requires a display label.`;
      }
      if (f.field_type === "select" && (!f.options || f.options.length === 0)) {
        return `Dropdown field "${f.label}" requires at least one option.`;
      }
    }
    return null;
  };

  const handleSaveCycle = async (e: React.FormEvent) => {
    e.preventDefault();
    const localError = validateCycleFormLocally();
    if (localError) {
      onError(localError);
      return;
    }

    const selectedPrograms: CycleProgramInput[] = Object.entries(programSelections)
      .filter(([, cfg]) => cfg.enabled)
      .map(([pid, cfg]) => ({
        program_id: pid,
        intake_capacity: cfg.intake_capacity.trim() ? Number(cfg.intake_capacity) : null,
        is_active: cfg.is_active,
      }));

    onBusyChange(true);
    try {
      let saved: AdmissionCycleDetailItem;
      if (editingCycle) {
        const isOpen = editingCycle.status === "open";
        saved = await updateAdmissionCycle(editingCycle.id, {
          ...(isOpen ? {} : { academic_year_id: academicYearId || null }),
          name: name.trim(),
          description: description.trim() || null,
          admin_notes: adminNotes.trim() || null,
          start_date: startDate,
          end_date: endDate,
          application_open_date: appOpenDate,
          application_close_date: appCloseDate,
          ...(isOpen ? {} : { form_schema: { fields: formFields } }),
          programs: selectedPrograms,
        });
        onSuccess(`Admission cycle ${saved.code} updated.`);
      } else {
        saved = await createAdmissionCycle({
          academic_year_id: academicYearId || null,
          name: name.trim(),
          code: code.trim(),
          description: description.trim() || null,
          admin_notes: adminNotes.trim() || null,
          start_date: startDate,
          end_date: endDate,
          application_open_date: appOpenDate,
          application_close_date: appCloseDate,
          form_schema: { fields: formFields },
          programs: selectedPrograms,
        });
        onSuccess(`Admission cycle ${saved.code} created in Draft status.`);
      }
      setFormOpen(false);
      setEditingCycle(null);
      setSelectedCycle(saved);
      await onReload();
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to save admission cycle.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    } finally {
      onBusyChange(false);
    }
  };

  const requestTransition = (cycle: AdmissionCycleSummaryItem, target: AdmissionCycleStatus) => {
    const windowSummary = `${cycle.application_open_date} to ${cycle.application_close_date} (inclusive)`;
    onConfirm({
      title: `Transition ${cycle.code} to ${CYCLE_STATUS_LABELS[target]}?`,
      detail:
        target === "open"
          ? `Opens intake for cycle ${cycle.code}. Requires today to fall within ${windowSummary} and locks form schema changes.`
          : target === "closed"
            ? `Closes intake for cycle ${cycle.code}. New applications, draft edits, and submissions will be blocked.`
            : target === "archived"
              ? `Permanently archives cycle ${cycle.code}. Historical applications remain readable, but the cycle becomes read-only.`
              : `Schedules cycle ${cycle.code} ahead of its opening window (${windowSummary}).`,
      confirmLabel: `Mark ${CYCLE_STATUS_LABELS[target]}`,
      destructive: target === "archived" || target === "closed",
      run: async () => {
        const updated = await transitionAdmissionCycleStatus(cycle.id, target);
        setSelectedCycle(updated);
        onSuccess(`Admission cycle ${updated.code} transitioned to ${CYCLE_STATUS_LABELS[target]}.`);
        await onReload();
      },
    });
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const isEditingOpenCycle = editingCycle?.status === "open";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search
              className="w-3.5 h-3.5 text-[var(--campus-muted)] absolute left-2.5 top-2.5"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Search admission cycles"
              value={searchQuery}
              onChange={(e) => {
                onPageChange(0);
                onSearchChange(e.target.value);
              }}
              placeholder="Search code or name..."
              className="pl-8 pr-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            />
          </div>

          <select
            aria-label="Filter cycles by status"
            value={statusFilter}
            onChange={(e) => {
              onPageChange(0);
              onStatusFilterChange(e.target.value);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All statuses</option>
            {(Object.keys(CYCLE_STATUS_LABELS) as AdmissionCycleStatus[]).map((st) => (
              <option key={st} value={st}>
                {CYCLE_STATUS_LABELS[st]}
              </option>
            ))}
          </select>
        </div>

        {canManageCycles && (
          <button
            type="button"
            onClick={openCreateForm}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] hover:bg-[#1f54c9] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Create admission cycle</span>
          </button>
        )}
      </div>

      {formOpen && canManageCycles && (
        <form
          onSubmit={(e) => void handleSaveCycle(e)}
          className="p-4 rounded-xl border border-[#2864E8]/40 bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold">
              {editingCycle
                ? `Edit Admission Cycle (${editingCycle.code})`
                : "New Admission Cycle (Draft)"}
            </h3>
            <button
              type="button"
              onClick={() => {
                setFormOpen(false);
                setEditingCycle(null);
              }}
              className="text-xs text-[var(--campus-muted)] hover:underline cursor-pointer"
            >
              Cancel
            </button>
          </div>

          {isEditingOpenCycle && (
            <div className="p-2.5 rounded-lg border border-amber-500/35 bg-amber-500/10 text-[11px]">
              This cycle is <strong>Open</strong>. Academic year association and application form
              fields are locked to protect in-flight applications.
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
              <label htmlFor="cycle-code" className="block text-[11px] font-semibold mb-1">
                Cycle Code
              </label>
              <input
                id="cycle-code"
                type="text"
                required
                disabled={Boolean(editingCycle)}
                value={code}
                onChange={(e) => setCode(e.target.value.toUpperCase())}
                placeholder="e.g. FALL27"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-mono disabled:opacity-60"
              />
            </div>
            <div>
              <label htmlFor="cycle-name" className="block text-[11px] font-semibold mb-1">
                Cycle Name
              </label>
              <input
                id="cycle-name"
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Fall 2027 Undergraduate Intake"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="cycle-year" className="block text-[11px] font-semibold mb-1">
                Academic Year (Optional)
              </label>
              <select
                id="cycle-year"
                disabled={isEditingOpenCycle}
                value={academicYearId}
                onChange={(e) => setAcademicYearId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
              >
                <option value="">No specific academic year</option>
                {academicYears
                  .filter((y) => y.status !== "archived")
                  .map((y) => (
                    <option key={y.id} value={y.id}>
                      {y.code} — {y.name}
                    </option>
                  ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-4 gap-2.5">
            <div>
              <label htmlFor="cycle-start" className="block text-[11px] font-semibold mb-1">
                Cycle Start Date
              </label>
              <input
                id="cycle-start"
                type="date"
                required
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="cycle-end" className="block text-[11px] font-semibold mb-1">
                Cycle End Date
              </label>
              <input
                id="cycle-end"
                type="date"
                required
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="cycle-app-open" className="block text-[11px] font-semibold mb-1">
                Application Open Date (Inclusive)
              </label>
              <input
                id="cycle-app-open"
                type="date"
                required
                value={appOpenDate}
                onChange={(e) => setAppOpenDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="cycle-app-close" className="block text-[11px] font-semibold mb-1">
                Application Close Date (Inclusive)
              </label>
              <input
                id="cycle-app-close"
                type="date"
                required
                value={appCloseDate}
                onChange={(e) => setAppCloseDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div>
              <label htmlFor="cycle-desc" className="block text-[11px] font-semibold mb-1">
                Description
              </label>
              <textarea
                id="cycle-desc"
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="cycle-notes" className="block text-[11px] font-semibold mb-1">
                Administrative Notes (Staff Only)
              </label>
              <textarea
                id="cycle-notes"
                rows={2}
                value={adminNotes}
                onChange={(e) => setAdminNotes(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>

          <div className="space-y-2">
            <p className="text-xs font-semibold">Supported Active Programs &amp; Intake Capacity</p>
            {programsCatalog.filter((p) => p.status === "active").length === 0 ? (
              <p className="text-[11px] text-[var(--campus-muted)]">
                No active academic programs found. Create or activate programs in Academic
                Management (M3) before scheduling or opening an admission cycle.
              </p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                {programsCatalog
                  .filter((p) => p.status === "active")
                  .map((p) => {
                    const sel = programSelections[p.id] ?? {
                      enabled: false,
                      intake_capacity: "",
                      is_active: true,
                    };
                    return (
                      <div
                        key={p.id}
                        className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
                      >
                        <label className="inline-flex items-center gap-2 text-xs font-medium cursor-pointer">
                          <input
                            type="checkbox"
                            checked={sel.enabled}
                            onChange={(e) =>
                              setProgramSelections((prev) => ({
                                ...prev,
                                [p.id]: { ...sel, enabled: e.target.checked },
                              }))
                            }
                          />
                          <span>
                            {p.code} — {p.name}
                          </span>
                        </label>
                        {sel.enabled && (
                          <div className="flex items-center gap-2">
                            <label htmlFor={`cap-${p.id}`} className="sr-only">
                              Intake capacity for {p.code}
                            </label>
                            <input
                              id={`cap-${p.id}`}
                              type="number"
                              min={1}
                              max={50000}
                              value={sel.intake_capacity}
                              onChange={(e) =>
                                setProgramSelections((prev) => ({
                                  ...prev,
                                  [p.id]: { ...sel, intake_capacity: e.target.value },
                                }))
                              }
                              placeholder="Seats"
                              className="w-20 px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            />
                            <label className="inline-flex items-center gap-1 text-[11px] cursor-pointer">
                              <input
                                type="checkbox"
                                checked={sel.is_active}
                                onChange={(e) =>
                                  setProgramSelections((prev) => ({
                                    ...prev,
                                    [p.id]: { ...sel, is_active: e.target.checked },
                                  }))
                                }
                              />
                              <span>Active</span>
                            </label>
                          </div>
                        )}
                      </div>
                    );
                  })}
              </div>
            )}
          </div>

          <FormSchemaBuilder
            fields={formFields}
            disabled={isEditingOpenCycle}
            onChange={setFormFields}
          />

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{editingCycle ? "Save Changes" : "Create Cycle"}</span>
            </button>
          </div>
        </form>
      )}

      {cycles.length === 0 ? (
        <EmptyState
          title="No admission cycles match your filter"
          description="Adjust the search or status filter, or create a new draft admission cycle."
        />
      ) : (
        <div className="space-y-2">
          {cycles.map((c) => {
            const transitions = ALLOWED_CYCLE_TRANSITIONS[c.status] ?? [];
            const canEdit = canManageCycles && c.status !== "closed" && c.status !== "archived";
            return (
              <div
                key={c.id}
                className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-3"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-bold font-mono">{c.code}</span>
                    <span className="text-xs font-semibold">{c.name}</span>
                    <AdmissionsStatusBadge status={c.status} />
                    {c.academic_year_code && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-500/10 text-[var(--campus-muted)]">
                        {c.academic_year_code}
                      </span>
                    )}
                  </div>
                  <p className="text-[11px] text-[var(--campus-muted)] flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center gap-1">
                      <CalendarDays className="w-3 h-3" aria-hidden="true" />
                      Application Window (inclusive):{" "}
                      <strong>
                        {c.application_open_date} → {c.application_close_date}
                      </strong>
                    </span>
                    <span>· Cycle: {c.start_date} → {c.end_date}</span>
                    <span>· Programs: {c.program_count}</span>
                  </p>
                  <p className="text-[10px] text-[var(--campus-muted)]">
                    {CYCLE_STATUS_EXPLANATIONS[c.status]}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => void loadDetail(c.id)}
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                  >
                    Details
                  </button>
                  {canEdit && (
                    <button
                      type="button"
                      onClick={async () => {
                        setDetailLoading(true);
                        try {
                          const detail = await fetchAdmissionCycleDetail(c.id);
                          openEditForm(detail);
                        } catch (err) {
                          const parsed = formatAdmissionsApiError(err, "Failed to load cycle.");
                          if (parsed.isSessionExpired) onSessionExpired();
                          onError(parsed.message);
                        } finally {
                          setDetailLoading(false);
                        }
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                    >
                      <Edit3 className="w-3 h-3" aria-hidden="true" />
                      <span>Edit</span>
                    </button>
                  )}
                  {canManageCycles &&
                    transitions.map((nextStatus) => (
                      <button
                        key={nextStatus}
                        type="button"
                        disabled={busy}
                        onClick={() => requestTransition(c, nextStatus)}
                        className={`px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                          nextStatus === "open"
                            ? "bg-emerald-600 text-white"
                            : nextStatus === "archived"
                              ? "border border-slate-500/30 text-[var(--campus-muted)]"
                              : "border border-[#2864E8]/40 text-[#2864E8]"
                        }`}
                      >
                        {CYCLE_STATUS_LABELS[nextStatus]}
                      </button>
                    ))}
                </div>
              </div>
            );
          })}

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
        <p className="text-xs text-[var(--campus-muted)]">Loading cycle details...</p>
      )}

      {selectedCycle && (
        <section
          aria-label={`Cycle Detail ${selectedCycle.code}`}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="flex items-center gap-2">
                <h3 className="text-sm font-bold">
                  {selectedCycle.code} — {selectedCycle.name}
                </h3>
                <AdmissionsStatusBadge status={selectedCycle.status} />
              </div>
              <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                Application window: {selectedCycle.application_open_date} to{" "}
                {selectedCycle.application_close_date} (both dates inclusive)
              </p>
            </div>
            <button
              type="button"
              onClick={() => setSelectedCycle(null)}
              className="text-xs text-[var(--campus-muted)] hover:underline cursor-pointer"
            >
              Close Detail
            </button>
          </div>

          {selectedCycle.description && <p className="text-xs">{selectedCycle.description}</p>}
          {selectedCycle.admin_notes && (
            <p className="text-[11px] text-[var(--campus-muted)]">
              <strong>Admin Notes:</strong> {selectedCycle.admin_notes}
            </p>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-[11px]">
            <div>Opened: {formatShortDateTime(selectedCycle.opened_at)}</div>
            <div>Closed: {formatShortDateTime(selectedCycle.closed_at)}</div>
            <div>Archived: {formatShortDateTime(selectedCycle.archived_at)}</div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-1.5">
              <h4 className="text-xs font-bold">Supported Programs ({selectedCycle.programs.length})</h4>
              {selectedCycle.programs.length === 0 ? (
                <p className="text-[11px] text-[var(--campus-muted)]">No programs linked.</p>
              ) : (
                <ul className="space-y-1 text-xs">
                  {selectedCycle.programs.map((p) => (
                    <li key={p.program_id} className="flex items-center justify-between gap-2">
                      <span>
                        <strong>{p.program_code}</strong> — {p.program_name}
                      </span>
                      <span className="text-[11px] text-[var(--campus-muted)]">
                        {p.intake_capacity ? `${p.intake_capacity} seats` : "No cap"} ·{" "}
                        {p.is_active ? "Active" : "Inactive"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-1.5">
              <h4 className="text-xs font-bold">
                Configured Form Fields ({selectedCycle.form_schema.fields.length})
              </h4>
              {selectedCycle.form_schema.fields.length === 0 ? (
                <p className="text-[11px] text-[var(--campus-muted)]">No custom form fields.</p>
              ) : (
                <ul className="space-y-1 text-xs">
                  {selectedCycle.form_schema.fields.map((f) => (
                    <li key={f.key} className="flex items-center justify-between gap-2">
                      <span>
                        {f.label} <span className="font-mono text-[10px]">({f.key})</span>
                      </span>
                      <span className="text-[11px] text-[var(--campus-muted)]">
                        {f.field_type} {f.required ? "· Required" : "· Optional"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
