"use client";

import React from "react";
import { AcademicAssociationStatus, StudentStatus } from "@/types/api";

export const STUDENT_STATUS_LABELS: Record<StudentStatus, string> = {
  enrolled: "Enrolled",
  on_leave: "On Leave",
  graduated: "Graduated",
  suspended: "Suspended",
  withdrawn: "Withdrawn",
};

export const ACADEMIC_ASSOC_STATUS_LABELS: Record<AcademicAssociationStatus, string> = {
  active: "Active",
  completed: "Completed",
  deferred: "Deferred",
  discontinued: "Discontinued",
};

const STATUS_BADGE_MAP: Record<string, string> = {
  enrolled: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/30",
  active: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/30",
  on_leave: "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/30",
  deferred: "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/30",
  graduated: "bg-blue-500/15 text-blue-800 dark:text-blue-300 border-blue-500/30",
  completed: "bg-blue-500/15 text-blue-800 dark:text-blue-300 border-blue-500/30",
  suspended: "bg-rose-500/15 text-rose-800 dark:text-rose-300 border-rose-500/30",
  discontinued: "bg-rose-500/15 text-rose-800 dark:text-rose-300 border-rose-500/30",
  withdrawn: "bg-slate-500/15 text-slate-800 dark:text-slate-300 border-slate-500/30",
};

export function SisStatusBadge({ status }: { status: string }) {
  const cls = STATUS_BADGE_MAP[status] ?? STATUS_BADGE_MAP.withdrawn;
  const label =
    STUDENT_STATUS_LABELS[status as StudentStatus] ??
    ACADEMIC_ASSOC_STATUS_LABELS[status as AcademicAssociationStatus] ??
    status;
  return (
    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase border ${cls}`}>
      {label}
    </span>
  );
}

export function formatSisDateTime(iso: string | null | undefined): string {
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

export interface PendingSisConfirmation {
  title: string;
  detail: string;
  confirmLabel: string;
  destructive?: boolean;
  run: () => Promise<void>;
}
