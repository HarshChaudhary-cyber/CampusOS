import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { getModuleBySlug } from "@/apps/registry";
import { AUTH_BOUNDARY_NOTICE } from "@/lib/demo-workspaces";
import { DemoBoundaryBanner, EmptyState } from "@/components/ui/StatusStates";
import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { AccountSecurityApp } from "@/apps/AccountSecurityApp";
import { AccessControlApp } from "@/apps/AccessControlApp";
import { AcademicsApp } from "@/apps/AcademicsApp";
import { AdmissionsApp } from "@/apps/AdmissionsApp";
import { CommsWorkflowsApp } from "@/apps/CommsWorkflowsApp";
import { AttendanceApp } from "@/apps/AttendanceApp";
import { ExaminationsApp } from "@/apps/ExaminationsApp";
import { FinanceApp } from "@/apps/FinanceApp";
import { HRApp } from "@/apps/HRApp";
import { FacilitiesApp } from "@/apps/FacilitiesApp";
import { PlacementApp } from "@/apps/PlacementApp";
import { ResearchApp } from "@/apps/ResearchApp";
import { SisApp } from "@/apps/SisApp";
import { StudentServicesApp } from "@/apps/StudentServicesApp";

export default async function ModuleRoutePage({
  params,
}: {
  params: Promise<{ module: string }>;
}) {
  const { module: moduleSlug } = await params;
  const mod = getModuleBySlug(moduleSlug);

  if (!mod) {
    notFound();
  }

  return (
    <ProtectedRoute>
      <main className="min-h-screen p-6 bg-[var(--campus-canvas)] text-[var(--campus-text)]">
        <div className="max-w-3xl mx-auto space-y-4">
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#2864E8] hover:underline"
          >
            <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
            Back to CampusOS Desktop Shell
          </Link>

          <DemoBoundaryBanner message={AUTH_BOUNDARY_NOTICE.note} />

          <div className="p-6 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-4">
            <div>
              <span className="text-[11px] font-bold uppercase tracking-wider text-[#6040C8] dark:text-[#A892F8]">
                {mod.workspace} Workspace · {mod.category}
              </span>
              <h1 className="text-lg font-bold mt-1">{mod.title}</h1>
              <p className="text-xs text-[var(--campus-muted)] mt-1">{mod.description}</p>
            </div>

            {mod.id === "access" ? (
              <AccessControlApp />
            ) : mod.id === "account" ? (
              <AccountSecurityApp />
            ) : mod.id === "academics" ? (
              <AcademicsApp />
            ) : mod.id === "admissions" ? (
              <AdmissionsApp />
            ) : mod.id === "sis" ? (
              <SisApp />
            ) : mod.id === "attendance" ? (
              <AttendanceApp />
            ) : mod.id === "examinations" ? (
              <ExaminationsApp />
            ) : mod.id === "finance" ? (
              <FinanceApp />
            ) : mod.id === "hr" ? (
              <HRApp />
            ) : mod.id === "facilities" ? (
              <FacilitiesApp />
            ) : mod.id === "placement" ? (
              <PlacementApp />
            ) : mod.id === "student_services" ? (
              <StudentServicesApp />
            ) : mod.id === "research" ? (
              <ResearchApp />
            ) : mod.id === "communications" ? (
              <CommsWorkflowsApp />
            ) : (
              <EmptyState
                title="Module Route Reserved (Foundation Milestone)"
                description="This standalone route validates Next.js App Router organization for future domain modules. Full workflows and backend authorization are scheduled for upcoming releases."
              />
            )}
          </div>
        </div>
      </main>
    </ProtectedRoute>
  );
}
