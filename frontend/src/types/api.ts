export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
}

export interface DependencyCheck {
  status: string;
  detail: string;
}

export interface ReadinessResponse {
  status: string;
  checks: Record<string, DependencyCheck>;
}

export interface ApiProbeState {
  state: "loading" | "connected" | "degraded" | "unreachable";
  health: HealthResponse | null;
  readiness: ReadinessResponse | null;
  errorMessage: string | null;
}
