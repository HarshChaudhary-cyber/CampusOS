export type DemoPersonaId = "student" | "faculty" | "admin";

export type WorkspaceId =
  | "General"
  | "Academics"
  | "Examinations"
  | "Finance"
  | "Reports";

export type ModuleKey =
  | "overview"
  | "access"
  | "account"
  | "admissions"
  | "sis"
  | "academics"
  | "attendance"
  | "examinations"
  | "finance"
  | "hr"
  | "facilities"
  | "placement"
  | "student_services"
  | "research"
  | "communications";

export type WindowSnap = "none" | "left" | "right" | "maximized";

export type ThemeAppearance = "light" | "dark" | "auto";

export interface ModuleManifest {
  id: ModuleKey;
  title: string;
  shortTitle: string;
  routeSlug: string;
  workspace: WorkspaceId;
  category: "Workspace" | "Academic Core" | "Operations & Finance";
  description: string;
  implementedInFoundation: boolean;
  demoVisibleTo: DemoPersonaId[];
  requiredPermissions?: string[];
}

export interface DesktopWindow {
  id: string;
  moduleId: ModuleKey;
  title: string;
  workspace: WorkspaceId;
  minimized: boolean;
  snap: WindowSnap;
  zIndex: number;
}

export interface AuthBoundaryNotice {
  authenticated: false;
  note: string;
}

export interface DemoPersonaConfig {
  id: DemoPersonaId;
  label: string;
  displayName: string;
  subtitle: string;
  defaultWorkspace: WorkspaceId;
  pinnedModules: ModuleKey[];
  summaryCards: {
    label: string;
    value: string;
    hint: string;
    targetModule: ModuleKey;
  }[];
  quickTasks: {
    title: string;
    detail: string;
    targetModule: ModuleKey;
  }[];
}
