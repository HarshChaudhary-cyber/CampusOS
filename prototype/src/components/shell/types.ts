export type PersonaId = "student" | "faculty" | "admin";

export type WorkspaceId =
  | "General"
  | "Academics"
  | "Examinations"
  | "Finance"
  | "Reports";

export type AppId =
  | "timetable"
  | "attendance"
  | "roster"
  | "notices"
  | "academics"
  | "admissions_sis"
  | "examinations"
  | "finance"
  | "reports"
  | "explorer";

export type SnapMode = "none" | "left" | "right" | "maximized";

export type ThemeMode = "light" | "dark";

export interface AppDefinition {
  id: AppId;
  title: string;
  shortTitle: string;
  category: "Academic Core" | "Teaching & Assessment" | "Administration & Finance" | "Utilities";
  defaultWorkspace: WorkspaceId;
  description: string;
  roles: PersonaId[];
  defaultSize: { width: number; height: number };
}

export interface WindowInstance {
  id: string;
  appId: AppId;
  title: string;
  workspace: WorkspaceId;
  minimized: boolean;
  snap: SnapMode;
  zIndex: number;
  position: { x: number; y: number };
  size: { width: number; height: number };
}

export interface NotificationItem {
  id: string;
  title: string;
  detail: string;
  category: "Academic" | "Attendance" | "Finance" | "System";
  time: string;
  unread: boolean;
  targetApp: AppId;
  roles: PersonaId[];
}

export interface PersonaProfile {
  id: PersonaId;
  label: string;
  name: string;
  roleTitle: string;
  scopeBadge: string;
  defaultWorkspace: WorkspaceId;
  pinnedDockApps: AppId[];
  shortcutApps: AppId[];
}
