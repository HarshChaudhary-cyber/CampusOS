"use client";

import React from "react";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import {
  AdmissionCycleStatus,
  ApplicationStatus,
  FormFieldSchema,
  FormFieldType,
} from "@/types/api";

export const CYCLE_STATUS_LABELS: Record<AdmissionCycleStatus, string> = {
  draft: "Draft",
  scheduled: "Scheduled",
  open: "Open",
  closed: "Closed",
  archived: "Archived",
};

export const CYCLE_STATUS_EXPLANATIONS: Record<AdmissionCycleStatus, string> = {
  draft: "Configuration stage. Dates, programs, and form fields can be edited freely.",
  scheduled: "Published for upcoming intake; applications open on application_open_date.",
  open: "Accepting applications inside the inclusive open–close window. Form schema is locked.",
  closed: "Intake finalized; new applications and draft edits are blocked. Read-only.",
  archived: "Terminal historical archive; preserved permanently for institutional records.",
};

export const APPLICATION_STATUS_LABELS: Record<ApplicationStatus, string> = {
  draft: "Draft",
  submitted: "Submitted",
  under_review: "Under Review",
  approved: "Approved",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
};

export const ALLOWED_CYCLE_TRANSITIONS: Record<
  AdmissionCycleStatus,
  readonly AdmissionCycleStatus[]
> = {
  draft: ["scheduled", "open", "archived"],
  scheduled: ["open", "closed", "archived"],
  open: ["closed"],
  closed: ["archived"],
  archived: [],
};

const STATUS_BADGE_MAP: Record<string, string> = {
  draft: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
  scheduled: "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30",
  open: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  closed: "bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/30",
  archived: "bg-slate-500/10 text-[var(--campus-muted)] border-slate-500/25",
  submitted: "bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-500/30",
  under_review: "bg-violet-500/15 text-violet-700 dark:text-violet-300 border-violet-500/30",
  approved: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  rejected: "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30",
  withdrawn: "bg-slate-500/15 text-[var(--campus-muted)] border-slate-500/30",
  active: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  inactive: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
};

export function AdmissionsStatusBadge({ status }: { status: string }) {
  const cls = STATUS_BADGE_MAP[status] ?? STATUS_BADGE_MAP.draft;
  const label =
    CYCLE_STATUS_LABELS[status as AdmissionCycleStatus] ??
    APPLICATION_STATUS_LABELS[status as ApplicationStatus] ??
    status;
  return (
    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase border ${cls}`}>
      {label}
    </span>
  );
}

export function formatShortDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export interface PendingConfirmation {
  title: string;
  detail: string;
  confirmLabel: string;
  destructive?: boolean;
  run: () => Promise<void>;
}

const FIELD_TYPES: readonly { value: FormFieldType; label: string }[] = [
  { value: "text", label: "Short Text" },
  { value: "textarea", label: "Long Text" },
  { value: "number", label: "Decimal Number" },
  { value: "integer", label: "Whole Number (Integer)" },
  { value: "boolean", label: "Checkbox (Yes/No)" },
  { value: "date", label: "Calendar Date" },
  { value: "select", label: "Dropdown Choice" },
];

export function FormSchemaBuilder({
  fields,
  disabled = false,
  onChange,
}: {
  fields: FormFieldSchema[];
  disabled?: boolean;
  onChange: (next: FormFieldSchema[]) => void;
}) {
  const addField = () => {
    const idx = fields.length + 1;
    onChange([
      ...fields,
      {
        key: `field_${idx}`,
        label: `Custom Field ${idx}`,
        field_type: "text",
        required: false,
      },
    ]);
  };

  const updateAt = (index: number, patch: Partial<FormFieldSchema>) => {
    onChange(
      fields.map((f, i) => {
        if (i !== index) return f;
        const merged = { ...f, ...patch };
        if (patch.field_type && patch.field_type !== f.field_type) {
          if (patch.field_type === "select") {
            merged.options = merged.options && merged.options.length > 0 ? merged.options : ["Option 1"];
          } else {
            merged.options = null;
          }
          if (patch.field_type !== "text" && patch.field_type !== "textarea") {
            merged.min_length = null;
            merged.max_length = null;
          }
          if (patch.field_type !== "number" && patch.field_type !== "integer") {
            merged.min_value = null;
            merged.max_value = null;
          }
        }
        return merged;
      })
    );
  };

  const moveAt = (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= fields.length) return;
    const copy = [...fields];
    const [item] = copy.splice(index, 1);
    if (!item) return;
    copy.splice(target, 0, item);
    onChange(copy);
  };

  const removeAt = (index: number) => {
    onChange(fields.filter((_, i) => i !== index));
  };

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-xs font-semibold">Application Form Fields</p>
          <p className="text-[11px] text-[var(--campus-muted)]">
            Configure structured intake questions validated automatically by the backend.
          </p>
        </div>
        {!disabled && (
          <button
            type="button"
            onClick={addField}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Add Form Field</span>
          </button>
        )}
      </div>

      {fields.length === 0 ? (
        <p className="text-[11px] text-[var(--campus-muted)] p-3 rounded-lg border border-dashed border-[var(--campus-border)]">
          No custom application fields defined yet. Add fields above or leave empty for basic intake.
        </p>
      ) : (
        <div className="space-y-2">
          {fields.map((field, index) => (
            <div
              key={index}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-bold text-[var(--campus-muted)]">
                  Field #{index + 1}
                </span>
                {!disabled && (
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => moveAt(index, -1)}
                      disabled={index === 0}
                      aria-label={`Move field ${index + 1} up`}
                      className="p-1 rounded border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                    >
                      <ArrowUp className="w-3 h-3" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => moveAt(index, 1)}
                      disabled={index === fields.length - 1}
                      aria-label={`Move field ${index + 1} down`}
                      className="p-1 rounded border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                    >
                      <ArrowDown className="w-3 h-3" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => removeAt(index)}
                      aria-label={`Remove field ${field.label || index + 1}`}
                      className="p-1 rounded border border-rose-500/30 text-rose-600 dark:text-rose-400 cursor-pointer"
                    >
                      <Trash2 className="w-3 h-3" aria-hidden="true" />
                    </button>
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                <div>
                  <label
                    htmlFor={`ff-key-${index}`}
                    className="block text-[11px] font-medium mb-0.5"
                  >
                    Field Key
                  </label>
                  <input
                    id={`ff-key-${index}`}
                    type="text"
                    disabled={disabled}
                    value={field.key}
                    onChange={(e) => updateAt(index, { key: e.target.value.toLowerCase() })}
                    placeholder="e.g. entrance_score"
                    className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs font-mono disabled:opacity-60"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label
                    htmlFor={`ff-label-${index}`}
                    className="block text-[11px] font-medium mb-0.5"
                  >
                    Display Label
                  </label>
                  <input
                    id={`ff-label-${index}`}
                    type="text"
                    disabled={disabled}
                    value={field.label}
                    onChange={(e) => updateAt(index, { label: e.target.value })}
                    placeholder="e.g. Entrance Exam Score"
                    className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                  />
                </div>
                <div>
                  <label
                    htmlFor={`ff-type-${index}`}
                    className="block text-[11px] font-medium mb-0.5"
                  >
                    Input Type
                  </label>
                  <select
                    id={`ff-type-${index}`}
                    disabled={disabled}
                    value={field.field_type}
                    onChange={(e) =>
                      updateAt(index, { field_type: e.target.value as FormFieldType })
                    }
                    className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                  >
                    {FIELD_TYPES.map((ft) => (
                      <option key={ft.value} value={ft.value}>
                        {ft.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-center">
                <label className="inline-flex items-center gap-2 text-xs cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={disabled}
                    checked={field.required}
                    onChange={(e) => updateAt(index, { required: e.target.checked })}
                  />
                  <span>Required on submit</span>
                </label>

                {(field.field_type === "text" || field.field_type === "textarea") && (
                  <>
                    <div>
                      <label
                        htmlFor={`ff-minlen-${index}`}
                        className="block text-[11px] text-[var(--campus-muted)]"
                      >
                        Min Length
                      </label>
                      <input
                        id={`ff-minlen-${index}`}
                        type="number"
                        min={0}
                        max={5000}
                        disabled={disabled}
                        value={field.min_length ?? ""}
                        onChange={(e) =>
                          updateAt(index, {
                            min_length: e.target.value === "" ? null : Number(e.target.value),
                          })
                        }
                        className="w-full px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor={`ff-maxlen-${index}`}
                        className="block text-[11px] text-[var(--campus-muted)]"
                      >
                        Max Length
                      </label>
                      <input
                        id={`ff-maxlen-${index}`}
                        type="number"
                        min={1}
                        max={5000}
                        disabled={disabled}
                        value={field.max_length ?? ""}
                        onChange={(e) =>
                          updateAt(index, {
                            max_length: e.target.value === "" ? null : Number(e.target.value),
                          })
                        }
                        className="w-full px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                      />
                    </div>
                  </>
                )}

                {(field.field_type === "number" || field.field_type === "integer") && (
                  <>
                    <div>
                      <label
                        htmlFor={`ff-minval-${index}`}
                        className="block text-[11px] text-[var(--campus-muted)]"
                      >
                        Min Value
                      </label>
                      <input
                        id={`ff-minval-${index}`}
                        type="number"
                        step={field.field_type === "integer" ? 1 : "any"}
                        disabled={disabled}
                        value={field.min_value ?? ""}
                        onChange={(e) =>
                          updateAt(index, {
                            min_value: e.target.value === "" ? null : Number(e.target.value),
                          })
                        }
                        className="w-full px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor={`ff-maxval-${index}`}
                        className="block text-[11px] text-[var(--campus-muted)]"
                      >
                        Max Value
                      </label>
                      <input
                        id={`ff-maxval-${index}`}
                        type="number"
                        step={field.field_type === "integer" ? 1 : "any"}
                        disabled={disabled}
                        value={field.max_value ?? ""}
                        onChange={(e) =>
                          updateAt(index, {
                            max_value: e.target.value === "" ? null : Number(e.target.value),
                          })
                        }
                        className="w-full px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                      />
                    </div>
                  </>
                )}

                {field.field_type === "select" && (
                  <div className="sm:col-span-2">
                    <label
                      htmlFor={`ff-opts-${index}`}
                      className="block text-[11px] text-[var(--campus-muted)]"
                    >
                      Dropdown Options (comma-separated)
                    </label>
                    <input
                      id={`ff-opts-${index}`}
                      type="text"
                      disabled={disabled}
                      value={(field.options ?? []).join(", ")}
                      onChange={(e) =>
                        updateAt(index, {
                          options: e.target.value
                            .split(",")
                            .map((s) => s.trim())
                            .filter(Boolean),
                        })
                      }
                      placeholder="General, OBC, SC, ST"
                      className="w-full px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                    />
                  </div>
                )}
              </div>

              <div>
                <label
                  htmlFor={`ff-help-${index}`}
                  className="block text-[11px] text-[var(--campus-muted)]"
                >
                  Optional Help Text
                </label>
                <input
                  id={`ff-help-${index}`}
                  type="text"
                  disabled={disabled}
                  value={field.help_text ?? ""}
                  onChange={(e) =>
                    updateAt(index, { help_text: e.target.value ? e.target.value : null })
                  }
                  placeholder="Guidance displayed to admissions staff"
                  className="w-full px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs disabled:opacity-60"
                />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function DynamicApplicationForm({
  fields,
  values,
  disabled = false,
  idPrefix,
  onChange,
}: {
  fields: FormFieldSchema[];
  values: Record<string, unknown>;
  disabled?: boolean;
  idPrefix: string;
  onChange: (next: Record<string, unknown>) => void;
}) {
  if (fields.length === 0) {
    return (
      <p className="text-[11px] text-[var(--campus-muted)]">
        This admission cycle has no additional custom form fields.
      </p>
    );
  }

  const setFieldVal = (key: string, val: unknown) => {
    const next = { ...values };
    if (val === "" || val === undefined) {
      delete next[key];
    } else {
      next[key] = val;
    }
    onChange(next);
  };

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
      {fields.map((f) => {
        const inputId = `${idPrefix}-${f.key}`;
        const raw = values[f.key];
        const labelNode = (
          <label htmlFor={inputId} className="block text-[11px] font-semibold mb-1">
            {f.label}
            {f.required && <span className="text-rose-500 ml-0.5">*</span>}
          </label>
        );

        if (f.field_type === "boolean") {
          return (
            <div key={f.key} className="sm:col-span-2">
              <label className="inline-flex items-center gap-2 text-xs font-medium cursor-pointer">
                <input
                  id={inputId}
                  type="checkbox"
                  disabled={disabled}
                  checked={Boolean(raw)}
                  onChange={(e) => setFieldVal(f.key, e.target.checked)}
                />
                <span>
                  {f.label}
                  {f.required ? " *" : ""}
                </span>
              </label>
              {f.help_text && (
                <p className="text-[10px] text-[var(--campus-muted)] mt-0.5">{f.help_text}</p>
              )}
            </div>
          );
        }

        if (f.field_type === "textarea") {
          return (
            <div key={f.key} className="sm:col-span-2">
              {labelNode}
              <textarea
                id={inputId}
                rows={3}
                disabled={disabled}
                value={typeof raw === "string" ? raw : ""}
                onChange={(e) => setFieldVal(f.key, e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
              />
              {f.help_text && (
                <p className="text-[10px] text-[var(--campus-muted)] mt-0.5">{f.help_text}</p>
              )}
            </div>
          );
        }

        if (f.field_type === "select") {
          return (
            <div key={f.key}>
              {labelNode}
              <select
                id={inputId}
                disabled={disabled}
                value={typeof raw === "string" ? raw : ""}
                onChange={(e) => setFieldVal(f.key, e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
              >
                <option value="">Select option...</option>
                {(f.options ?? []).map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
              {f.help_text && (
                <p className="text-[10px] text-[var(--campus-muted)] mt-0.5">{f.help_text}</p>
              )}
            </div>
          );
        }

        if (f.field_type === "number" || f.field_type === "integer") {
          return (
            <div key={f.key}>
              {labelNode}
              <input
                id={inputId}
                type="number"
                step={f.field_type === "integer" ? 1 : "any"}
                min={f.min_value ?? undefined}
                max={f.max_value ?? undefined}
                disabled={disabled}
                value={typeof raw === "number" ? String(raw) : ""}
                onChange={(e) => {
                  if (e.target.value === "") {
                    setFieldVal(f.key, "");
                  } else {
                    const num =
                      f.field_type === "integer"
                        ? parseInt(e.target.value, 10)
                        : Number(e.target.value);
                    if (!Number.isNaN(num)) {
                      setFieldVal(f.key, num);
                    }
                  }
                }}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
              />
              {f.help_text && (
                <p className="text-[10px] text-[var(--campus-muted)] mt-0.5">{f.help_text}</p>
              )}
            </div>
          );
        }

        return (
          <div key={f.key}>
            {labelNode}
            <input
              id={inputId}
              type={f.field_type === "date" ? "date" : "text"}
              disabled={disabled}
              value={typeof raw === "string" ? raw : ""}
              onChange={(e) => setFieldVal(f.key, e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
            />
            {f.help_text && (
              <p className="text-[10px] text-[var(--campus-muted)] mt-0.5">{f.help_text}</p>
            )}
          </div>
        );
      })}
    </div>
  );
}
