"use client";

import React from "react";
import { ModuleKey } from "@/types/desktop";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import { AcademicsApp } from "@/apps/AcademicsApp";
import { AdmissionsApp } from "@/apps/AdmissionsApp";
import { AttendanceApp } from "@/apps/AttendanceApp";
import { CommsWorkflowsApp } from "@/apps/CommsWorkflowsApp";
import { ExaminationsApp } from "@/apps/ExaminationsApp";
import { FacilitiesApp } from "@/apps/FacilitiesApp";
import { FinanceApp } from "@/apps/FinanceApp";
import { HRApp } from "@/apps/HRApp";
import { PlacementApp } from "@/apps/PlacementApp";
import { ResearchApp } from "@/apps/ResearchApp";
import { SisApp } from "@/apps/SisApp";
import { StudentServicesApp } from "@/apps/StudentServicesApp";
import { EmptyState, LoadingState } from "@/components/ui/StatusStates";

interface InstitutionScopedModuleHostProps {
  moduleId: ModuleKey;
  fallbackTitle: string;
  fallbackDescription: string;
}

/**
 * Renders institution-scoped domain modules keyed by active user + tenant + membership
 * so switching institutions immediately discards prior-institution component state and
 * prevents stale records from remaining visible during transition.
 */
export function InstitutionScopedModuleHost({
  moduleId,
  fallbackTitle,
  fallbackDescription,
}: InstitutionScopedModuleHostProps) {
  const { user, isSwitchingInstitution } = useAuth();

  if (isSwitchingInstitution) {
    return <LoadingState label="Switching institutional workspace..." />;
  }

  const scopeKey = `${moduleId}:${getInstitutionScopeKey(user)}`;

  switch (moduleId) {
    case "academics":
      return <AcademicsApp key={scopeKey} />;
    case "admissions":
      return <AdmissionsApp key={scopeKey} />;
    case "sis":
      return <SisApp key={scopeKey} />;
    case "attendance":
      return <AttendanceApp key={scopeKey} />;
    case "examinations":
      return <ExaminationsApp key={scopeKey} />;
    case "finance":
      return <FinanceApp key={scopeKey} />;
    case "hr":
      return <HRApp key={scopeKey} />;
    case "facilities":
      return <FacilitiesApp key={scopeKey} />;
    case "placement":
      return <PlacementApp key={scopeKey} />;
    case "student_services":
      return <StudentServicesApp key={scopeKey} />;
    case "research":
      return <ResearchApp key={scopeKey} />;
    case "communications":
      return <CommsWorkflowsApp key={scopeKey} />;
    default:
      return <EmptyState title={fallbackTitle} description={fallbackDescription} />;
  }
}
