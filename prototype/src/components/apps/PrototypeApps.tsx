"use client";

import React, { useState } from "react";
import {
  CheckCircle2,
  AlertTriangle,
  FileText,
  Folder,
  ArrowRight,
  Lock,
  ShieldCheck,
} from "lucide-react";
import { AppId, PersonaId, ThemeMode } from "@/components/shell/types";
import {
  SAMPLE_ATTENDANCE_COURSES,
  SAMPLE_EXPLORER_TREE,
  SAMPLE_NOTICES,
  SAMPLE_ROSTER,
  SAMPLE_TIMETABLE,
} from "@/data/sampleData";

interface AppBodyProps {
  appId: AppId;
  personaId: PersonaId;
  theme: ThemeMode;
  onOpenApp: (appId: AppId) => void;
  onTriggerSplit?: (left: AppId, right: AppId) => void;
}

export function PrototypeAppContent({
  appId,
  personaId,
  theme,
  onOpenApp,
  onTriggerSplit,
}: AppBodyProps) {
  const isDark = theme === "dark";
  const cardCls = isDark
    ? "bg-[#10182B]/70 border-white/10"
    : "bg-[#F3F5FA] border-slate-200";
  const mutedCls = isDark ? "text-slate-400" : "text-slate-600";

  const [rosterState, setRosterState] = useState(SAMPLE_ROSTER);
  const [attendanceSaved, setAttendanceSaved] = useState(false);
  const [selectedFolderIdx, setSelectedFolderIdx] = useState(0);
  const [acknowledgedNotices, setAcknowledgedNotices] = useState<string[]>([]);

  const toggleStudentPresent = (id: string) => {
    setAttendanceSaved(false);
    setRosterState((prev) =>
      prev.map((s) => (s.id === id ? { ...s, present: !s.present } : s))
    );
  };

  switch (appId) {
    case "timetable":
      return (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold">
                {personaId === "faculty"
                  ? "Today's Teaching Schedule"
                  : personaId === "admin"
                  ? "Published Institutional Timetable (Sample)"
                  : "Today's Timetable · CSE Sem 5 (Section A)"}
              </h3>
              <p className={`text-xs ${mutedCls}`}>
                Timetable Version v2.1 · Zero room/faculty/section clashes detected
              </p>
            </div>
            {personaId === "faculty" && (
              <button
                type="button"
                onClick={() => onOpenApp("attendance")}
                className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1f53c7] cursor-pointer"
              >
                Mark Today&apos;s Attendance
              </button>
            )}
          </div>

          <div className="space-y-2">
            {SAMPLE_TIMETABLE.map((slot) => (
              <div
                key={slot.id}
                className={`p-3 rounded-xl border flex flex-wrap items-center justify-between gap-2 ${cardCls}`}
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold text-[#2864E8]">{slot.code}</span>
                    <span className="text-xs font-semibold">{slot.title}</span>
                  </div>
                  <p className={`text-[11px] mt-0.5 ${mutedCls}`}>
                    {slot.time} · {slot.room} · {slot.faculty}
                  </p>
                </div>
                <span
                  className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                    slot.status === "Next Up"
                      ? "bg-[#2864E8] text-white"
                      : slot.status === "Completed"
                      ? "bg-emerald-500/15 text-emerald-500"
                      : isDark
                      ? "bg-white/10 text-slate-300"
                      : "bg-slate-200 text-slate-700"
                  }`}
                >
                  {slot.status}
                </span>
              </div>
            ))}
          </div>
        </div>
      );

    case "attendance":
      if (personaId === "faculty") {
        const presentCount = rosterState.filter((s) => s.present).length;
        return (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-bold">
                  Mark Session Attendance · CS301 (Section A)
                </h3>
                <p className={`text-xs ${mutedCls}`}>
                  Session: 23 Dec 2026 · 09:00 AM · {presentCount}/{rosterState.length} Present
                </p>
              </div>
              <div className="flex items-center gap-2">
                {onTriggerSplit && (
                  <button
                    type="button"
                    onClick={() => onTriggerSplit("roster", "attendance")}
                    className={`px-2.5 py-1.5 rounded-lg border text-xs font-medium cursor-pointer ${cardCls}`}
                  >
                    Split w/ Roster
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setAttendanceSaved(true)}
                  className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1f53c7] cursor-pointer"
                >
                  Save Session Log
                </button>
              </div>
            </div>

            {attendanceSaved && (
              <div
                role="status"
                className="p-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-emerald-500 text-xs font-medium flex items-center gap-2"
              >
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                Sample attendance log saved locally for demonstration (no backend connected).
              </div>
            )}

            <div className="space-y-2">
              {rosterState.map((student) => (
                <div
                  key={student.id}
                  className={`p-2.5 rounded-xl border flex items-center justify-between gap-3 ${cardCls}`}
                >
                  <div>
                    <div className="text-xs font-semibold">
                      {student.name}{" "}
                      <span className={`font-normal ${mutedCls}`}>({student.id})</span>
                    </div>
                    <div className={`text-[11px] ${mutedCls}`}>
                      Cumulative: {student.attendancePct}%
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => toggleStudentPresent(student.id)}
                    aria-pressed={student.present}
                    className={`px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                      student.present
                        ? "bg-emerald-600 text-white"
                        : "bg-rose-600 text-white"
                    }`}
                  >
                    {student.present ? "Present" : "Absent"}
                  </button>
                </div>
              ))}
            </div>
          </div>
        );
      }

      return (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold">
                {personaId === "admin"
                  ? "Institutional Attendance Overview (Sample)"
                  : "My Attendance Ledger · Fall 2026"}
              </h3>
              <p className={`text-xs ${mutedCls}`}>
                Minimum 75% required for End-Semester Exam eligibility
              </p>
            </div>
            <span className="px-2.5 py-1 rounded-full bg-emerald-500/15 text-emerald-500 text-xs font-semibold">
              Overall: 83.3%
            </span>
          </div>

          <div className="space-y-2.5">
            {SAMPLE_ATTENDANCE_COURSES.map((c) => {
              const pct = Math.round((c.attended / c.total) * 1000) / 10;
              return (
                <div key={c.code} className={`p-3 rounded-xl border ${cardCls}`}>
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-xs font-semibold">
                      <span className="text-[#2864E8] mr-1.5">{c.code}</span>
                      {c.title}
                    </div>
                    <span
                      className={`text-xs font-bold ${
                        pct < 78 ? "text-amber-500" : "text-emerald-500"
                      }`}
                    >
                      {pct}% ({c.attended}/{c.total})
                    </span>
                  </div>
                  <div className="mt-2 h-1.5 rounded-full bg-slate-500/20 overflow-hidden">
                    <div
                      className={`h-full rounded-full ${
                        pct < 78 ? "bg-amber-500" : "bg-[#2864E8]"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      );

    case "roster":
      return (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold">Class Roster · CS301 (Section A)</h3>
              <p className={`text-xs ${mutedCls}`}>
                6 sample students shown · Synced from Course Registration (M3)
              </p>
            </div>
            <button
              type="button"
              onClick={() => onOpenApp("attendance")}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold flex items-center gap-1 cursor-pointer"
            >
              Open Attendance <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className={`border-b ${isDark ? "border-white/10" : "border-slate-200"}`}>
                  <th className="py-2 pr-3 font-semibold">Student ID</th>
                  <th className="py-2 pr-3 font-semibold">Name</th>
                  <th className="py-2 pr-3 font-semibold">Attendance</th>
                  <th className="py-2 font-semibold">Standing</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-500/15">
                {SAMPLE_ROSTER.map((s) => (
                  <tr key={s.id}>
                    <td className="py-2 pr-3 font-mono text-[11px]">{s.id}</td>
                    <td className="py-2 pr-3 font-medium">{s.name}</td>
                    <td className="py-2 pr-3">{s.attendancePct}%</td>
                    <td className="py-2">
                      {s.attendancePct < 75 ? (
                        <span className="inline-flex items-center gap-1 text-amber-500 font-medium">
                          <AlertTriangle className="w-3 h-3" /> Shortage Alert
                        </span>
                      ) : (
                        <span className="text-emerald-500 font-medium">Eligible</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      );

    case "notices":
      return (
        <div className="space-y-3">
          <div>
            <h3 className="text-sm font-bold">Institutional Notices & Circulars</h3>
            <p className={`text-xs ${mutedCls}`}>
              Targeted announcements delivered via Module 12
            </p>
          </div>
          {SAMPLE_NOTICES.map((notice) => {
            const ack = acknowledgedNotices.includes(notice.id);
            return (
              <div key={notice.id} className={`p-3 rounded-xl border space-y-1.5 ${cardCls}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-[#8264E8]/15 text-[#8264E8]">
                    {notice.priority} · {notice.scope}
                  </span>
                  <span className={`text-[11px] ${mutedCls}`}>{notice.date}</span>
                </div>
                <h4 className="text-xs font-bold">{notice.title}</h4>
                <p className={`text-xs ${mutedCls}`}>{notice.body}</p>
                <button
                  type="button"
                  onClick={() =>
                    setAcknowledgedNotices((prev) =>
                      prev.includes(notice.id) ? prev : [...prev, notice.id]
                    )
                  }
                  className={`text-[11px] font-semibold cursor-pointer ${
                    ack ? "text-emerald-500" : "text-[#2864E8] hover:underline"
                  }`}
                >
                  {ack ? "Acknowledged" : "Acknowledge Circular"}
                </button>
              </div>
            );
          })}
        </div>
      );

    case "academics":
      return (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold">
                {personaId === "admin"
                  ? "Academic Management Console (Sample)"
                  : "Academic Information & Credit Progress"}
              </h3>
              <p className={`text-xs ${mutedCls}`}>
                CBCS / NEP 2020 Credit Structure · Term: Fall 2026 (Active)
              </p>
            </div>
            {onTriggerSplit && personaId === "admin" && (
              <button
                type="button"
                onClick={() => onTriggerSplit("academics", "admissions_sis")}
                className="px-2.5 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
              >
                Split w/ SIS
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className={`text-[11px] ${mutedCls}`}>
                {personaId === "admin" ? "Active Programs" : "Registered Credits"}
              </div>
              <div className="text-lg font-bold mt-0.5">
                {personaId === "admin" ? "18 Programs" : "22 Credits"}
              </div>
            </div>
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className={`text-[11px] ${mutedCls}`}>
                {personaId === "admin" ? "Timetable Clashes" : "Cumulative GPA"}
              </div>
              <div className="text-lg font-bold mt-0.5 text-emerald-500">
                {personaId === "admin" ? "0 Blocking" : "8.64 / 10"}
              </div>
            </div>
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className={`text-[11px] ${mutedCls}`}>
                {personaId === "admin" ? "Pending Approvals" : "ABC / APAAR Link"}
              </div>
              <div className="text-lg font-bold mt-0.5 text-[#2864E8]">
                {personaId === "admin" ? "4 Workflows" : "Ready (Optional)"}
              </div>
            </div>
          </div>

          <div className={`p-3 rounded-xl border space-y-2 ${cardCls}`}>
            <div className="text-xs font-bold">
              {personaId === "admin"
                ? "Department Timetable & Curriculum Governance"
                : "Enrolled Courses · Semester 5"}
            </div>
            <ul className="space-y-1.5 text-xs">
              <li className="flex justify-between">
                <span>CS301 · Design & Analysis of Algorithms (Core)</span>
                <span className={mutedCls}>4 Credits</span>
              </li>
              <li className="flex justify-between">
                <span>CS303 · Database Management Systems (Core)</span>
                <span className={mutedCls}>4 Credits</span>
              </li>
              <li className="flex justify-between">
                <span>HS302 · Engineering Economics & Ethics (Elective)</span>
                <span className={mutedCls}>3 Credits</span>
              </li>
              <li className="flex justify-between">
                <span>CS305L · DBMS & Systems Laboratory (Lab)</span>
                <span className={mutedCls}>2 Credits</span>
              </li>
            </ul>
          </div>
        </div>
      );

    case "admissions_sis":
      return (
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold">Admissions Intake & SIS Promotion Queue</h3>
              <p className={`text-xs ${mutedCls}`}>
                Single-entry handoff: Verified Applicant → Fee Paid → Canonical Student ID
              </p>
            </div>
            <span className="text-[11px] px-2 py-0.5 rounded bg-[#2864E8]/15 text-[#2864E8] font-semibold">
              Sample Queue
            </span>
          </div>
          <div className="space-y-2">
            {[
              { app: "APP-2026-1092", name: "Ishita Bose", prog: "B.Tech CSE", state: "Fee Paid · Ready for Student ID" },
              { app: "APP-2026-1095", name: "Devansh Patel", prog: "MBA", state: "Docs Verified · Offer Sent" },
              { app: "APP-2026-1101", name: "Neha Reddy", prog: "B.Sc Data Science", state: "Document Verification Pending" },
            ].map((row) => (
              <div key={row.app} className={`p-3 rounded-xl border flex flex-wrap justify-between gap-2 ${cardCls}`}>
                <div>
                  <div className="text-xs font-bold">{row.name} <span className={`font-mono font-normal ${mutedCls}`}>({row.app})</span></div>
                  <div className={`text-[11px] ${mutedCls}`}>{row.prog}</div>
                </div>
                <span className="text-[11px] font-semibold text-[#2864E8]">{row.state}</span>
              </div>
            ))}
          </div>
        </div>
      );

    case "examinations":
      return (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-sm font-bold">Examinations & Results (Sample)</h3>
              <p className={`text-xs ${mutedCls}`}>
                Strict state machine: Draft → Verified → Moderated → Approved → Published
              </p>
            </div>
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-500">
              <Lock className="w-3.5 h-3.5" /> Audit Protected
            </span>
          </div>
          <div className={`p-3 rounded-xl border space-y-2 ${cardCls}`}>
            <div className="text-xs font-semibold">Fall 2026 Mid-Semester Cycle</div>
            <div className={`text-xs ${mutedCls}`}>
              Attendance & Finance Eligibility: <strong className="text-emerald-500">Eligible</strong> · Hall Ticket QR Preview Ready
            </div>
            <div className={`text-[11px] ${mutedCls}`}>
              Note: AI tools have zero permissions to alter, moderate, or publish examination results.
            </div>
          </div>
        </div>
      );

    case "finance":
      return (
        <div className="space-y-3">
          <div>
            <h3 className="text-sm font-bold">Finance & Append-Only Fee Ledger (Sample)</h3>
            <p className={`text-xs ${mutedCls}`}>
              Student sub-ledger with TallyPrime/Zoho accounting export boundary
            </p>
          </div>
          <div className="grid grid-cols-2 gap-2.5">
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className={`text-[11px] ${mutedCls}`}>Semester 5 Billed</div>
              <div className="text-base font-bold">INR 68,500</div>
            </div>
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className={`text-[11px] ${mutedCls}`}>Outstanding Balance</div>
              <div className="text-base font-bold text-emerald-500">INR 0.00</div>
            </div>
          </div>
          <div className={`p-3 rounded-xl border text-xs ${cardCls}`}>
            Receipt <strong>#REC-2026-8841</strong> · UPI Verified · 22 Dec 2026
          </div>
        </div>
      );

    case "reports":
      return (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-sm font-bold">Institutional Reports & Security Audit Preview</h3>
              <p className={`text-xs ${mutedCls}`}>
                Tenant-isolated summaries & statutory export readiness (Sample)
              </p>
            </div>
            <ShieldCheck className="w-4 h-4 text-[#2864E8]" />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className="text-xs font-semibold">AISHE / NIRF / NAAC Data Pack</div>
              <div className={`text-[11px] mt-1 ${mutedCls}`}>
                Enrollment, Faculty PTR & Result summaries structured for institutional review (Phase 2).
              </div>
            </div>
            <div className={`p-3 rounded-xl border ${cardCls}`}>
              <div className="text-xs font-semibold">Immutable Audit Trail</div>
              <div className={`text-[11px] mt-1 ${mutedCls}`}>
                Role edits, marks transitions, fee reversals & bulk exports logged with correlation IDs.
              </div>
            </div>
          </div>
        </div>
      );

    case "explorer":
      return (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 h-full">
          <div className={`p-2.5 rounded-xl border space-y-1.5 ${cardCls}`}>
            <div className="text-[11px] font-bold uppercase tracking-wide text-slate-400">
              Authorized Folders
            </div>
            {SAMPLE_EXPLORER_TREE.map((node, idx) => (
              <button
                key={node.id}
                type="button"
                onClick={() => setSelectedFolderIdx(idx)}
                className={`w-full flex items-center gap-2 p-2 rounded-lg text-left text-xs cursor-pointer ${
                  selectedFolderIdx === idx
                    ? "bg-[#2864E8] text-white"
                    : "hover:bg-slate-500/15"
                }`}
              >
                <Folder className="w-3.5 h-3.5 shrink-0" />
                <span className="truncate">{node.folder.split("/").slice(-2).join(" / ")}</span>
              </button>
            ))}
          </div>
          <div className="sm:col-span-2 space-y-2">
            <div className={`text-xs font-semibold ${mutedCls}`}>
              {SAMPLE_EXPLORER_TREE[selectedFolderIdx].folder}
            </div>
            {SAMPLE_EXPLORER_TREE[selectedFolderIdx].items.map((item) => (
              <div
                key={item.name}
                className={`p-2.5 rounded-xl border flex items-center justify-between gap-2 ${cardCls}`}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <FileText className="w-4 h-4 text-[#2864E8] shrink-0" />
                  <div className="min-w-0">
                    <div className="text-xs font-semibold truncate">{item.name}</div>
                    <div className={`text-[10px] ${mutedCls}`}>
                      {item.kind} · {item.updated} · {item.size}
                    </div>
                  </div>
                </div>
                <span className="text-[10px] px-2 py-0.5 rounded bg-[#2864E8]/15 text-[#2864E8] font-medium shrink-0">
                  Sample
                </span>
              </div>
            ))}
          </div>
        </div>
      );
  }
}
