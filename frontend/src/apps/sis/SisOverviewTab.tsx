"use client";

import React from "react";
import { GraduationCap, Users } from "lucide-react";
import { StudentStatus, StudentSummaryItem } from "@/types/api";
import { SisStatusBadge, STUDENT_STATUS_LABELS, formatSisDateTime } from "@/apps/sis/sis-helpers";
import { EmptyState } from "@/components/ui/StatusStates";

export interface SisOverviewMetrics {
  totalStudents: number | null;
  byStatus: Record<StudentStatus, number | null>;
  recentStudents: StudentSummaryItem[];
}

export function SisOverviewTab({
  metrics,
  canViewStudents,
  onOpenDirectory,
  onInspectStudent,
}: {
  metrics: SisOverviewMetrics;
  canViewStudents: boolean;
  onOpenDirectory: () => void;
  onInspectStudent: (studentId: string) => void;
}) {
  if (!canViewStudents) {
    return (
      <EmptyState
        title="Directory Overview Restricted"
        description="Your institutional role can inspect academic associations directly but does not grant directory-wide student listing."
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <div className="flex items-center justify-between text-[11px] font-semibold text-[var(--campus-muted)]">
            <span>Total Student Records</span>
            <Users className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
          </div>
          <div className="text-xl font-bold mt-1">{metrics.totalStudents ?? "Unavailable"}</div>
          <div className="text-[11px] text-[var(--campus-muted)] mt-1">
            Scoped to your authorized institutional or department visibility
          </div>
        </div>

        <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <div className="flex items-center justify-between text-[11px] font-semibold text-[var(--campus-muted)]">
            <span>Currently Enrolled</span>
            <GraduationCap className="w-3.5 h-3.5 text-emerald-600" aria-hidden="true" />
          </div>
          <div className="text-xl font-bold mt-1">
            {metrics.byStatus.enrolled ?? "Unavailable"}
          </div>
          <div className="text-[11px] text-[var(--campus-muted)] mt-1">
            On Leave: {metrics.byStatus.on_leave ?? 0} · Suspended:{" "}
            {metrics.byStatus.suspended ?? 0}
          </div>
        </div>

        <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <div className="flex items-center justify-between text-[11px] font-semibold text-[var(--campus-muted)]">
            <span>Completed / Inactive</span>
            <GraduationCap className="w-3.5 h-3.5 text-[#8264E8]" aria-hidden="true" />
          </div>
          <div className="text-xl font-bold mt-1">
            {(metrics.byStatus.graduated ?? 0) + (metrics.byStatus.withdrawn ?? 0)}
          </div>
          <div className="text-[11px] text-[var(--campus-muted)] mt-1">
            Graduated: {metrics.byStatus.graduated ?? 0} · Withdrawn:{" "}
            {metrics.byStatus.withdrawn ?? 0}
          </div>
        </div>
      </div>

      <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5">
        <h3 className="text-xs font-bold">Students by Institutional Status</h3>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
          {(Object.keys(STUDENT_STATUS_LABELS) as StudentStatus[]).map((st) => (
            <div
              key={st}
              className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
            >
              <div className="text-[10px] font-semibold text-[var(--campus-muted)]">
                {STUDENT_STATUS_LABELS[st]}
              </div>
              <div className="text-base font-bold mt-0.5">{metrics.byStatus[st] ?? "—"}</div>
            </div>
          ))}
        </div>
      </div>

      {metrics.totalStudents === null ? null : metrics.totalStudents === 0 ? (
        <div className="p-5 rounded-xl border border-dashed border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
          <h3 className="text-sm font-bold">No enrolled student records yet</h3>
          <p className="text-xs text-[var(--campus-muted)]">
            Student records are created by converting approved admission applications in Admissions
            &amp; Enrollment (M1).
          </p>
          <button
            type="button"
            onClick={onOpenDirectory}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            Open Student Directory
          </button>
        </div>
      ) : (
        <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold">Recently Enrolled Students</h3>
            <button
              type="button"
              onClick={onOpenDirectory}
              className="text-xs font-semibold text-[#2864E8] hover:underline cursor-pointer"
            >
              View Directory →
            </button>
          </div>
          <div className="space-y-1.5">
            {metrics.recentStudents.map((stu) => (
              <div
                key={stu.id}
                className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2 text-xs"
              >
                <div>
                  <span className="font-mono font-bold mr-2">{stu.student_number}</span>
                  <span className="font-semibold">{stu.full_name}</span>
                  <span className="text-[var(--campus-muted)]">
                    {" "}
                    · {stu.program_code} ({stu.cohort_label})
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <SisStatusBadge status={stu.status} />
                  <span className="text-[10px] text-[var(--campus-muted)]">
                    {formatSisDateTime(stu.enrolled_at)}
                  </span>
                  <button
                    type="button"
                    onClick={() => onInspectStudent(stu.id)}
                    className="px-2 py-1 rounded border border-[var(--campus-border)] hover:border-[#2864E8] text-[11px] font-semibold cursor-pointer"
                  >
                    Inspect
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
