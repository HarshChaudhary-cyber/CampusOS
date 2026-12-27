import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  AssetCategory,
  AssetOperationalStatus,
  BuildingType,
  CampusOperationalStatus,
  FacilitiesSummaryResponse,
  FacilityAssetItem,
  FacilityAuditEventItem,
  FacilityBuildingItem,
  FacilityCampusItem,
  FacilityFloorItem,
  FacilityRoomItem,
  FacilityRoomStatus,
  FacilityRoomType,
  MaintenanceAssigneeItem,
  MaintenanceCategory,
  MaintenanceHistoryItem,
  MaintenanceImpactResponse,
  MaintenancePriority,
  MaintenanceRequestDetailItem,
  MaintenanceRequestItem,
  MaintenanceStatus,
  PaginatedResponse,
  UnlinkedAcademicRoomItem,
} from "@/types/api";

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      sp.set(k, String(v));
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export function formatFacilitiesApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchFacilityCampuses(params?: {
  q?: string;
  operational_status?: CampusOperationalStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FacilityCampusItem>> {
  return apiRequest<PaginatedResponse<FacilityCampusItem>>(
    `/facilities/campuses${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFacilityCampus(payload: {
  code: string;
  name: string;
  address?: string;
  city?: string;
  state_region?: string;
  country_code?: string;
  postal_code?: string;
  location_description?: string;
  timezone?: string;
  operational_status?: CampusOperationalStatus;
  contact_name?: string;
  contact_email?: string;
  contact_phone?: string;
}): Promise<FacilityCampusItem> {
  return apiRequest<FacilityCampusItem>("/facilities/campuses", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateFacilityCampus(
  campusId: string,
  payload: Partial<{
    name: string;
    address: string | null;
    city: string | null;
    state_region: string | null;
    country_code: string | null;
    postal_code: string | null;
    location_description: string | null;
    timezone: string;
    operational_status: CampusOperationalStatus;
    contact_name: string | null;
    contact_email: string | null;
    contact_phone: string | null;
  }>
): Promise<FacilityCampusItem> {
  return apiRequest<FacilityCampusItem>(`/facilities/campuses/${campusId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchFacilityBuildings(params?: {
  campus_id?: string;
  building_type?: BuildingType | "";
  operational_status?: CampusOperationalStatus | "";
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FacilityBuildingItem>> {
  return apiRequest<PaginatedResponse<FacilityBuildingItem>>(
    `/facilities/buildings${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFacilityBuilding(payload: {
  campus_id: string;
  code: string;
  name: string;
  description?: string;
  total_floors: number;
  building_type: BuildingType;
  operational_status?: CampusOperationalStatus;
  contact_name?: string;
  contact_email?: string;
  contact_phone?: string;
}): Promise<FacilityBuildingItem> {
  return apiRequest<FacilityBuildingItem>("/facilities/buildings", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateFacilityBuilding(
  buildingId: string,
  payload: Partial<{
    name: string;
    description: string | null;
    total_floors: number;
    building_type: BuildingType;
    operational_status: CampusOperationalStatus;
    contact_name: string | null;
    contact_email: string | null;
    contact_phone: string | null;
  }>
): Promise<FacilityBuildingItem> {
  return apiRequest<FacilityBuildingItem>(`/facilities/buildings/${buildingId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchBuildingFloors(
  buildingId: string
): Promise<{ items: FacilityFloorItem[]; total: number }> {
  return apiRequest<{ items: FacilityFloorItem[]; total: number }>(
    `/facilities/buildings/${buildingId}/floors`,
    { method: "GET" }
  );
}

export async function createBuildingFloor(
  buildingId: string,
  payload: {
    floor_code: string;
    display_name: string;
    sort_order: number;
    description?: string;
    operational_status?: CampusOperationalStatus;
  }
): Promise<FacilityFloorItem> {
  return apiRequest<FacilityFloorItem>(`/facilities/buildings/${buildingId}/floors`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchFacilityRooms(params?: {
  campus_id?: string;
  building_id?: string;
  floor_id?: string;
  department_id?: string;
  room_type?: FacilityRoomType | "";
  operational_status?: FacilityRoomStatus | "";
  linked_only?: boolean;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FacilityRoomItem>> {
  return apiRequest<PaginatedResponse<FacilityRoomItem>>(
    `/facilities/rooms${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFacilityRoom(payload: {
  floor_id: string;
  department_id?: string | null;
  room_code: string;
  room_name: string;
  room_type: FacilityRoomType;
  capacity: number;
  operational_status?: FacilityRoomStatus;
  is_accessible?: boolean;
  accessibility_notes?: string;
  description?: string;
  notes?: string;
  link_academic_room_id?: string | null;
  register_for_academics?: boolean;
}): Promise<FacilityRoomItem> {
  return apiRequest<FacilityRoomItem>("/facilities/rooms", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateFacilityRoom(
  roomId: string,
  payload: Partial<{
    department_id: string | null;
    room_name: string;
    room_type: FacilityRoomType;
    capacity: number;
    is_accessible: boolean;
    accessibility_notes: string | null;
    description: string | null;
    notes: string | null;
  }>
): Promise<FacilityRoomItem> {
  return apiRequest<FacilityRoomItem>(`/facilities/rooms/${roomId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function transitionFacilityRoomStatus(
  roomId: string,
  payload: { operational_status: FacilityRoomStatus; reason?: string }
): Promise<FacilityRoomItem> {
  return apiRequest<FacilityRoomItem>(`/facilities/rooms/${roomId}/status`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function linkAcademicRoomToFacility(
  roomId: string,
  payload: { academic_room_id?: string | null; create_if_unlinked?: boolean }
): Promise<FacilityRoomItem> {
  return apiRequest<FacilityRoomItem>(`/facilities/rooms/${roomId}/link-academic-room`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchRoomMaintenanceImpact(
  roomId: string,
  params?: { window_start?: string; window_end?: string }
): Promise<MaintenanceImpactResponse> {
  return apiRequest<MaintenanceImpactResponse>(
    `/facilities/rooms/${roomId}/maintenance-impact${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchUnlinkedAcademicRooms(): Promise<{
  items: UnlinkedAcademicRoomItem[];
  total: number;
}> {
  return apiRequest<{ items: UnlinkedAcademicRoomItem[]; total: number }>(
    "/facilities/academic-rooms/unlinked",
    { method: "GET" }
  );
}

export async function fetchFacilityAssets(params?: {
  campus_id?: string;
  building_id?: string;
  room_id?: string;
  category?: AssetCategory | "";
  operational_status?: AssetOperationalStatus | "";
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FacilityAssetItem>> {
  return apiRequest<PaginatedResponse<FacilityAssetItem>>(
    `/facilities/assets${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFacilityAsset(payload: {
  campus_id: string;
  building_id?: string | null;
  room_id?: string | null;
  asset_code?: string;
  name: string;
  category: AssetCategory;
  manufacturer?: string;
  model_number?: string;
  serial_number?: string;
  installation_date?: string;
  operational_status?: AssetOperationalStatus;
  notes?: string;
}): Promise<FacilityAssetItem> {
  return apiRequest<FacilityAssetItem>("/facilities/assets", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateFacilityAsset(
  assetId: string,
  payload: Partial<{
    building_id: string | null;
    room_id: string | null;
    name: string;
    category: AssetCategory;
    manufacturer: string | null;
    model_number: string | null;
    serial_number: string | null;
    installation_date: string | null;
    operational_status: AssetOperationalStatus;
    notes: string | null;
  }>
): Promise<FacilityAssetItem> {
  return apiRequest<FacilityAssetItem>(`/facilities/assets/${assetId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchMaintenanceRequests(params?: {
  campus_id?: string;
  building_id?: string;
  room_id?: string;
  asset_id?: string;
  status?: MaintenanceStatus | "";
  priority?: MaintenancePriority | "";
  category?: MaintenanceCategory | "";
  blocks_scheduling?: boolean;
  assigned_to_me?: boolean;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<MaintenanceRequestItem>> {
  return apiRequest<PaginatedResponse<MaintenanceRequestItem>>(
    `/facilities/maintenance/requests${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createMaintenanceRequest(payload: {
  campus_id: string;
  building_id?: string | null;
  room_id?: string | null;
  asset_id?: string | null;
  category: MaintenanceCategory;
  priority: MaintenancePriority;
  title: string;
  description: string;
  blocks_scheduling?: boolean;
  maintenance_start_at?: string | null;
  maintenance_end_at?: string | null;
}): Promise<MaintenanceRequestDetailItem> {
  return apiRequest<MaintenanceRequestDetailItem>("/facilities/maintenance/requests", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchMaintenanceRequestDetail(
  requestId: string
): Promise<MaintenanceRequestDetailItem> {
  return apiRequest<MaintenanceRequestDetailItem>(
    `/facilities/maintenance/requests/${requestId}`,
    { method: "GET" }
  );
}

export async function transitionMaintenanceRequest(
  requestId: string,
  payload: {
    target_status: MaintenanceStatus;
    assigned_to_user_id?: string | null;
    resolution_notes?: string;
    reason: string;
    set_room_under_maintenance?: boolean;
  }
): Promise<MaintenanceRequestDetailItem> {
  return apiRequest<MaintenanceRequestDetailItem>(
    `/facilities/maintenance/requests/${requestId}/transition`,
    {
      method: "POST",
      requireCsrf: true,
      body: payload,
    }
  );
}

export async function fetchMaintenanceHistory(
  requestId: string
): Promise<MaintenanceHistoryItem[]> {
  return apiRequest<MaintenanceHistoryItem[]>(
    `/facilities/maintenance/requests/${requestId}/history`,
    { method: "GET" }
  );
}

export async function fetchMaintenanceAssignees(): Promise<{ items: MaintenanceAssigneeItem[] }> {
  return apiRequest<{ items: MaintenanceAssigneeItem[] }>(
    "/facilities/maintenance/assignees",
    { method: "GET" }
  );
}

export async function fetchFacilitiesSummary(): Promise<FacilitiesSummaryResponse> {
  return apiRequest<FacilitiesSummaryResponse>("/facilities/reports/summary", {
    method: "GET",
  });
}

export async function fetchFacilitiesAuditEvents(params?: {
  entity_type?: string;
  entity_id?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FacilityAuditEventItem>> {
  return apiRequest<PaginatedResponse<FacilityAuditEventItem>>(
    `/facilities/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}
