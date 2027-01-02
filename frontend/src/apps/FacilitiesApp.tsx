"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  Building,
  Building2,
  CheckCircle2,
  ClipboardList,
  DoorOpen,
  History,
  Link2,
  Package,
  RefreshCw,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import { fetchDepartments } from "@/lib/access-client";
import {
  createBuildingFloor,
  createFacilityAsset,
  createFacilityBuilding,
  createFacilityCampus,
  createFacilityRoom,
  createMaintenanceRequest,
  fetchBuildingFloors,
  fetchFacilitiesAuditEvents,
  fetchFacilitiesSummary,
  fetchFacilityAssets,
  fetchFacilityBuildings,
  fetchFacilityCampuses,
  fetchFacilityRooms,
  fetchMaintenanceAssignees,
  fetchMaintenanceRequestDetail,
  fetchMaintenanceRequests,
  fetchRoomMaintenanceImpact,
  fetchUnlinkedAcademicRooms,
  formatFacilitiesApiError,
  linkAcademicRoomToFacility,
  transitionFacilityRoomStatus,
  transitionMaintenanceRequest,
  updateFacilityAsset,
} from "@/lib/facilities-client";
import {
  AssetCategory,
  AssetOperationalStatus,
  BuildingType,
  DepartmentItem,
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
  MaintenanceImpactResponse,
  MaintenancePriority,
  MaintenanceRequestDetailItem,
  MaintenanceRequestItem,
  MaintenanceStatus,
  UnlinkedAcademicRoomItem,
} from "@/types/api";

type FacilitiesTab =
  | "overview"
  | "campuses"
  | "buildings"
  | "rooms"
  | "assets"
  | "maintenance"
  | "audit";

type ConfirmActionState = {
  title: string;
  description: string;
  action: () => Promise<void>;
};

const FACILITY_ENTRY_PERMS = [
  "facilities.campus.view",
  "facilities.building.view",
  "facilities.room.view",
  "facilities.asset.view",
  "facilities.maintenance.view",
  "facilities.maintenance.create",
  "facilities.report.view",
];

function FacBadge({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "info" | "success" | "warn" | "danger";
}) {
  const toneCls = {
    neutral: "border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)]",
    info: "border-sky-700/35 bg-sky-500/15 text-sky-900 dark:text-sky-200",
    success: "border-emerald-700/35 bg-emerald-500/15 text-emerald-900 dark:text-emerald-200",
    warn: "border-amber-700/35 bg-amber-500/15 text-amber-900 dark:text-amber-200",
    danger: "border-rose-700/35 bg-rose-500/15 text-rose-900 dark:text-rose-200",
  }[tone];
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border ${toneCls}`}
    >
      {label}
    </span>
  );
}

function statusTone(statusVal: string) {
  if (statusVal === "active" || statusVal === "operational" || statusVal === "resolved" || statusVal === "closed") {
    return "success" as const;
  }
  if (
    statusVal === "maintenance" ||
    statusVal === "submitted" ||
    statusVal === "acknowledged" ||
    statusVal === "assigned" ||
    statusVal === "in_progress"
  ) {
    return "warn" as const;
  }
  if (statusVal === "closed" || statusVal === "decommissioned" || statusVal === "out_of_service") {
    return "danger" as const;
  }
  return "neutral" as const;
}

function priorityTone(priority: MaintenancePriority) {
  if (priority === "critical" || priority === "high") return "danger" as const;
  if (priority === "medium") return "warn" as const;
  return "info" as const;
}

export function FacilitiesApp() {
  const { user, memberships, hasPermission } = useAuth();
  const activeTenantId = user?.tenant_id ?? null;

  const canViewCampuses = hasPermission("facilities.campus.view");
  const canManageCampuses = hasPermission("facilities.campus.manage");
  const canViewBuildings = hasPermission("facilities.building.view");
  const canManageBuildings = hasPermission("facilities.building.manage");
  const canViewRooms = hasPermission("facilities.room.view");
  const canManageRooms = hasPermission("facilities.room.manage");
  const canViewAssets = hasPermission("facilities.asset.view");
  const canManageAssets = hasPermission("facilities.asset.manage");
  const canViewMaint = hasPermission("facilities.maintenance.view");
  const canCreateMaint = hasPermission("facilities.maintenance.create");
  const canManageMaint = hasPermission("facilities.maintenance.manage");
  const canViewReports = hasPermission("facilities.report.view");

  const hasAnyAccess = useMemo(
    () => FACILITY_ENTRY_PERMS.some((p) => hasPermission(p)),
    [hasPermission]
  );

  const [activeTab, setActiveTab] = useState<FacilitiesTab>("overview");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);
  const [confirmState, setConfirmState] = useState<ConfirmActionState | null>(null);

  // Domain datasets
  const [summary, setSummary] = useState<FacilitiesSummaryResponse | null>(null);
  const [campuses, setCampuses] = useState<FacilityCampusItem[]>([]);
  const [buildings, setBuildings] = useState<FacilityBuildingItem[]>([]);
  const [floors, setFloors] = useState<FacilityFloorItem[]>([]);
  const [rooms, setRooms] = useState<FacilityRoomItem[]>([]);
  const [unlinkedAcadRooms, setUnlinkedAcadRooms] = useState<UnlinkedAcademicRoomItem[]>([]);
  const [assets, setAssets] = useState<FacilityAssetItem[]>([]);
  const [maintRequests, setMaintRequests] = useState<MaintenanceRequestItem[]>([]);
  const [assignees, setAssignees] = useState<MaintenanceAssigneeItem[]>([]);
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<FacilityAuditEventItem[]>([]);

  // Selection & Filters
  const [selectedBuildingId, setSelectedBuildingId] = useState("");
  const [selectedRoom, setSelectedRoom] = useState<FacilityRoomItem | null>(null);
  const [roomImpact, setRoomImpact] = useState<MaintenanceImpactResponse | null>(null);
  const [selectedMaint, setSelectedMaint] = useState<MaintenanceRequestDetailItem | null>(null);

  const [roomSearch, setRoomSearch] = useState("");
  const [roomStatusFilter, setRoomStatusFilter] = useState<FacilityRoomStatus | "">("");
  const [assetSearch, setAssetSearch] = useState("");
  const [maintStatusFilter, setMaintStatusFilter] = useState<MaintenanceStatus | "">("");
  const [maintAssignedToMe, setMaintAssignedToMe] = useState(false);

  // Campus form
  const [campusCode, setCampusCode] = useState("");
  const [campusName, setCampusName] = useState("");
  const [campusCity, setCampusCity] = useState("");
  const [campusTimezone, setCampusTimezone] = useState("Asia/Kolkata");

  // Building & Floor forms
  const [bldgCampusId, setBldgCampusId] = useState("");
  const [bldgCode, setBldgCode] = useState("");
  const [bldgName, setBldgName] = useState("");
  const [bldgType, setBldgType] = useState<BuildingType>("academic");
  const [bldgTotalFloors, setBldgTotalFloors] = useState("4");

  const [floorCode, setFloorCode] = useState("");
  const [floorDisplayName, setFloorDisplayName] = useState("");
  const [floorSortOrder, setFloorSortOrder] = useState("0");

  // Room form
  const [roomFloorId, setRoomFloorId] = useState("");
  const [roomDeptId, setRoomDeptId] = useState("");
  const [roomCode, setRoomCode] = useState("");
  const [roomName, setRoomName] = useState("");
  const [roomType, setRoomType] = useState<FacilityRoomType>("classroom");
  const [roomCapacity, setRoomCapacity] = useState("60");
  const [roomAcademicMode, setRoomAcademicMode] = useState<"none" | "register" | "link">("register");
  const [roomLinkAcadId, setRoomLinkAcadId] = useState("");
  const [roomStatusReason, setRoomStatusReason] = useState("Scheduled maintenance window");
  const [linkTargetAcadId, setLinkTargetAcadId] = useState("");

  // Asset form
  const [assetCampusId, setAssetCampusId] = useState("");
  const [assetBuildingId, setAssetBuildingId] = useState("");
  const [assetRoomId, setAssetRoomId] = useState("");
  const [assetName, setAssetName] = useState("");
  const [assetCategory, setAssetCategory] = useState<AssetCategory>("av_equipment");
  const [assetManufacturer, setAssetManufacturer] = useState("");
  const [assetSerial, setAssetSerial] = useState("");

  // Maintenance creation form
  const [reqCampusId, setReqCampusId] = useState("");
  const [reqBuildingId, setReqBuildingId] = useState("");
  const [reqRoomId, setReqRoomId] = useState("");
  const [reqAssetId, setReqAssetId] = useState("");
  const [reqCategory, setReqCategory] = useState<MaintenanceCategory>("electrical");
  const [reqPriority, setReqPriority] = useState<MaintenancePriority>("medium");
  const [reqTitle, setReqTitle] = useState("");
  const [reqDescription, setReqDescription] = useState("");
  const [reqBlocksScheduling, setReqBlocksScheduling] = useState(false);

  // Maintenance transition controls
  const [trAssigneeId, setTrAssigneeId] = useState("");
  const [trReason, setTrReason] = useState("");
  const [trResolutionNotes, setTrResolutionNotes] = useState("");
  const [trSetRoomMaint, setTrSetRoomMaint] = useState(false);

  const activeInst = useMemo(
    () => (memberships ?? []).find((m) => m.tenant_id === activeTenantId) ?? null,
    [memberships, activeTenantId]
  );

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const loadSeqRef = useRef(0);
  const floorSeqRef = useRef(0);

  const resetAllState = useCallback(() => {
    loadSeqRef.current += 1;
    floorSeqRef.current += 1;
    setSummary(null);
    setCampuses([]);
    setBuildings([]);
    setFloors([]);
    setRooms([]);
    setUnlinkedAcadRooms([]);
    setAssets([]);
    setMaintRequests([]);
    setAssignees([]);
    setDepartments([]);
    setAuditEvents([]);
    setSelectedBuildingId("");
    setSelectedRoom(null);
    setRoomImpact(null);
    setSelectedMaint(null);
    setRoomSearch("");
    setRoomStatusFilter("");
    setAssetSearch("");
    setMaintStatusFilter("");
    setMaintAssignedToMe(false);
    setBldgCampusId("");
    setRoomFloorId("");
    setRoomDeptId("");
    setRoomLinkAcadId("");
    setLinkTargetAcadId("");
    setAssetCampusId("");
    setAssetBuildingId("");
    setAssetRoomId("");
    setReqCampusId("");
    setReqBuildingId("");
    setReqRoomId("");
    setReqAssetId("");
    setTrAssigneeId("");
    setErrorMsg(null);
    setFeedbackMsg(null);
    setConfirmState(null);
  }, []);

  const loadFloorsForBuilding = useCallback(async (buildingId: string) => {
    const seq = ++floorSeqRef.current;
    if (!activeTenantId || !buildingId) {
      setFloors([]);
      return;
    }
    try {
      const res = await fetchBuildingFloors(buildingId);
      if (seq !== floorSeqRef.current) return;
      setFloors(res.items);
      const firstFloor = res.items[0];
      if (firstFloor) {
        setRoomFloorId((prev) =>
          res.items.some((f) => f.id === prev) ? prev : firstFloor.id
        );
      } else {
        setRoomFloorId("");
      }
    } catch (err) {
      if (seq === floorSeqRef.current) {
        setErrorMsg(formatFacilitiesApiError(err, "Failed to load floors."));
      }
    }
  }, [activeTenantId]);

  const loadAll = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    const expectedScope = contextKey;
    if (!activeTenantId || !hasAnyAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const tasks: Promise<void>[] = [];
      if (canViewReports) {
        tasks.push(
          fetchFacilitiesSummary().then((res) => {
            if (seq === loadSeqRef.current && scopeKeyRef.current === expectedScope) setSummary(res);
          })
        );
        tasks.push(
          fetchFacilitiesAuditEvents({ limit: 40 }).then((r) => {
            if (seq === loadSeqRef.current) setAuditEvents(r.items);
          })
        );
      }
      if (canViewCampuses) {
        tasks.push(
          fetchFacilityCampuses({ limit: 100 }).then((r) => {
            if (seq !== loadSeqRef.current) return;
            setCampuses(r.items);
            const firstCampus = r.items[0];
            if (firstCampus) {
              const firstId = firstCampus.id;
              setBldgCampusId((prev) => prev || firstId);
              setAssetCampusId((prev) => prev || firstId);
              setReqCampusId((prev) => prev || firstId);
            }
          })
        );
      }
      if (canViewBuildings) {
        tasks.push(
          fetchFacilityBuildings({ limit: 100 }).then((r) => {
            if (seq !== loadSeqRef.current) return;
            setBuildings(r.items);
            const firstBldg = r.items[0];
            if (firstBldg) {
              setSelectedBuildingId((prev) =>
                r.items.some((b) => b.id === prev) ? prev : firstBldg.id
              );
            } else {
              setSelectedBuildingId("");
              setFloors([]);
            }
          })
        );
      }
      if (canViewRooms) {
        tasks.push(
          fetchFacilityRooms({
            operational_status: roomStatusFilter,
            q: roomSearch || undefined,
            limit: 100,
          }).then((r) => {
            if (seq === loadSeqRef.current) setRooms(r.items);
          })
        );
      }
      if (canManageRooms) {
        tasks.push(
          fetchUnlinkedAcademicRooms().then((r) => {
            if (seq !== loadSeqRef.current) return;
            setUnlinkedAcadRooms(r.items);
            const firstUnlinked = r.items[0];
            if (firstUnlinked) {
              setRoomLinkAcadId((prev) => prev || firstUnlinked.id);
              setLinkTargetAcadId((prev) => prev || firstUnlinked.id);
            }
          })
        );
      }
      if (canViewAssets) {
        tasks.push(
          fetchFacilityAssets({ q: assetSearch || undefined, limit: 100 }).then((r) => {
            if (seq === loadSeqRef.current) setAssets(r.items);
          })
        );
      }
      if (canViewMaint || canCreateMaint) {
        tasks.push(
          fetchMaintenanceRequests({
            status: maintStatusFilter,
            assigned_to_me: maintAssignedToMe || undefined,
            limit: 100,
          }).then((r) => {
            if (seq === loadSeqRef.current) setMaintRequests(r.items);
          })
        );
      }
      if (canManageMaint) {
        tasks.push(
          fetchMaintenanceAssignees().then((r) => {
            if (seq !== loadSeqRef.current) return;
            setAssignees(r.items);
            const firstAssignee = r.items[0];
            if (firstAssignee) {
              setTrAssigneeId((prev) => prev || firstAssignee.user_id);
            }
          })
        );
      }
      if (hasPermission("department.view")) {
        tasks.push(
          fetchDepartments().then((res) => {
            if (seq === loadSeqRef.current) setDepartments(res);
          })
        );
      }
      await Promise.all(tasks);
    } catch (err) {
      if (seq === loadSeqRef.current) {
        setErrorMsg(formatFacilitiesApiError(err, "Failed to load Campus Facilities."));
      }
    } finally {
      if (seq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    activeTenantId,
    assetSearch,
    canCreateMaint,
    canManageMaint,
    canManageRooms,
    canViewAssets,
    canViewBuildings,
    canViewCampuses,
    canViewMaint,
    canViewReports,
    canViewRooms,
    hasAnyAccess,
    hasPermission,
    maintAssignedToMe,
    maintStatusFilter,
    roomSearch,
    roomStatusFilter,
  ]);

  useEffect(() => {
    resetAllState();
  }, [contextKey, resetAllState]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (selectedBuildingId && canViewBuildings) {
      loadFloorsForBuilding(selectedBuildingId);
    }
  }, [selectedBuildingId, canViewBuildings, loadFloorsForBuilding]);

  const inspectRoomImpact = async (room: FacilityRoomItem) => {
    setSelectedRoom(room);
    setRoomImpact(null);
    setErrorMsg(null);
    try {
      const impact = await fetchRoomMaintenanceImpact(room.id);
      setRoomImpact(impact);
    } catch (err) {
      setErrorMsg(formatFacilitiesApiError(err, "Unable to load room scheduling impact."));
    }
  };

  const inspectMaintenanceDetail = async (requestId: string) => {
    setErrorMsg(null);
    try {
      const detail = await fetchMaintenanceRequestDetail(requestId);
      setSelectedMaint(detail);
      if (detail.assigned_to_user_id) {
        setTrAssigneeId(detail.assigned_to_user_id);
      }
    } catch (err) {
      setErrorMsg(formatFacilitiesApiError(err, "Unable to load maintenance request details."));
    }
  };

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setBusy(true);
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      await fn();
      await loadAll();
      if (selectedBuildingId && canViewBuildings) {
        await loadFloorsForBuilding(selectedBuildingId);
      }
    } catch (err) {
      setErrorMsg(formatFacilitiesApiError(err, `${label} failed.`));
    } finally {
      setBusy(false);
    }
  };

  if (!activeTenantId) {
    return (
      <EmptyState
        title="No Active University Selected"
        description="Select an institutional membership in the system bar to manage Campus Facilities."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        title="Campus Facilities Access Restricted"
        detail="Your institutional role does not hold permissions to view or report Campus Facilities."
      />
    );
  }

  const tabs: { id: FacilitiesTab; label: string; visible: boolean }[] = [
    { id: "overview", label: "Overview", visible: true },
    { id: "campuses", label: "Campuses", visible: canViewCampuses },
    { id: "buildings", label: "Buildings & Floors", visible: canViewBuildings },
    { id: "rooms", label: "Rooms & Scheduling", visible: canViewRooms },
    { id: "assets", label: "Assets & Equipment", visible: canViewAssets },
    { id: "maintenance", label: "Maintenance", visible: canViewMaint || canCreateMaint },
    { id: "audit", label: "Governance Audit", visible: canViewReports },
  ];

  const filteredRoomsForReq = reqBuildingId
    ? rooms.filter((r) => r.building_id === reqBuildingId)
    : rooms;
  const filteredAssetsForReq = reqRoomId
    ? assets.filter((a) => a.room_id === reqRoomId)
    : reqBuildingId
    ? assets.filter((a) => a.building_id === reqBuildingId)
    : assets;

  return (
    <div className="space-y-4">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--campus-border)] pb-3">
        <div>
          <h2 className="text-base font-bold text-[var(--campus-text)] flex items-center gap-2">
            <Building className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            Campus Facilities &amp; Maintenance
          </h2>
          <p className="text-xs text-[var(--campus-muted)] mt-0.5">
            {activeInst?.tenant_name ?? "Active Institution"} · Physical infrastructure,
            scheduling room links, assets, and work orders
          </p>
        </div>
        <button
          type="button"
          onClick={() => loadAll()}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:bg-[var(--campus-surface)] text-xs font-medium text-[var(--campus-text)] cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </button>
      </div>

      {errorMsg && <ErrorState title="Facilities Operation Notice" detail={errorMsg} />}
      {feedbackMsg && (
        <div
          role="status"
          className="rounded-xl border border-emerald-700/35 bg-emerald-500/10 px-3 py-2 text-xs font-medium text-emerald-900 dark:text-emerald-200 flex items-center gap-2"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{feedbackMsg}</span>
        </div>
      )}

      {/* Confirmation Modal / Panel */}
      {confirmState && (
        <div
          role="alertdialog"
          aria-labelledby="fac-confirm-title"
          className="rounded-xl border border-amber-700/40 bg-amber-500/10 p-4 space-y-3"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="w-5 h-5 text-amber-700 dark:text-amber-300 shrink-0 mt-0.5" aria-hidden="true" />
            <div>
              <h3 id="fac-confirm-title" className="text-sm font-bold text-[var(--campus-text)]">
                {confirmState.title}
              </h3>
              <p className="text-xs text-[var(--campus-muted)] mt-1">{confirmState.description}</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const act = confirmState.action;
                setConfirmState(null);
                await act();
              }}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              Confirm Action
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmState(null)}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs font-medium text-[var(--campus-text)] cursor-pointer"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Tab Navigation */}
      <nav aria-label="Facilities Sections" className="flex flex-wrap gap-1.5">
        {tabs
          .filter((t) => t.visible)
          .map((t) => {
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => setActiveTab(t.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                  active
                    ? "bg-[#2864E8] text-white shadow-sm"
                    : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)] hover:bg-[var(--campus-surface)]"
                }`}
              >
                {t.label}
              </button>
            );
          })}
      </nav>

      {loading && campuses.length === 0 && maintRequests.length === 0 ? (
        <LoadingState label="Loading Campus Facilities workspace..." />
      ) : null}

      {/* =================================================================== */}
      {/* TAB 1: OVERVIEW                                                     */}
      {/* =================================================================== */}
      {activeTab === "overview" && (
        <div className="space-y-4">
          {summary ? (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-3">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">Campuses</div>
                  <div className="text-xl font-bold text-[var(--campus-text)] mt-1">
                    {summary.total_campuses}
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {summary.active_campuses} active
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-3">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Buildings &amp; Rooms
                  </div>
                  <div className="text-xl font-bold text-[var(--campus-text)] mt-1">
                    {summary.total_buildings} / {summary.total_rooms}
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {summary.operational_rooms} operational · Cap {summary.total_room_capacity}
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-3">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Academic Scheduling Links
                  </div>
                  <div className="text-xl font-bold text-[var(--campus-text)] mt-1">
                    {summary.linked_academic_rooms} linked
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {summary.unlinked_academic_rooms} legacy unlinked
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-3">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Open Work Orders
                  </div>
                  <div className="text-xl font-bold text-[var(--campus-text)] mt-1">
                    {summary.open_maintenance_requests}
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {summary.critical_open_requests} critical · {summary.total_assets} assets
                  </div>
                </div>
              </div>

              <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4">
                <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5 mb-3">
                  <BarChart3 className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                  Campus Infrastructure Breakdown
                </h3>
                {summary.campus_breakdown.length === 0 ? (
                  <EmptyState
                    title="No Campuses Registered Yet"
                    description="Create the institution's first campus site to start organizing buildings, rooms, and assets."
                  />
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="border-b border-[var(--campus-border)] text-[var(--campus-muted)]">
                        <tr>
                          <th className="py-2 pr-3">Campus</th>
                          <th className="py-2 px-3">Buildings</th>
                          <th className="py-2 px-3">Rooms</th>
                          <th className="py-2 px-3">Operational</th>
                          <th className="py-2 pl-3">Open Maintenance</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--campus-border)]">
                        {summary.campus_breakdown.map((row) => (
                          <tr key={row.campus_id}>
                            <td className="py-2 pr-3 font-medium text-[var(--campus-text)]">
                              {row.campus_code} — {row.campus_name}
                            </td>
                            <td className="py-2 px-3">{row.buildings}</td>
                            <td className="py-2 px-3">{row.rooms}</td>
                            <td className="py-2 px-3">{row.operational_rooms}</td>
                            <td className="py-2 pl-3">{row.open_maintenance_requests}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-2">
              <h3 className="text-sm font-bold text-[var(--campus-text)]">
                Campus Facilities Directory &amp; Issue Reporting
              </h3>
              <p className="text-xs text-[var(--campus-muted)]">
                Browse campus locations, buildings, and rooms, or submit and track facility
                maintenance issues directly from the Maintenance tab.
              </p>
              <div className="flex flex-wrap gap-2 pt-1">
                {canViewRooms && (
                  <button
                    type="button"
                    onClick={() => setActiveTab("rooms")}
                    className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs font-semibold cursor-pointer"
                  >
                    Browse Rooms ({rooms.length})
                  </button>
                )}
                {canCreateMaint && (
                  <button
                    type="button"
                    onClick={() => setActiveTab("maintenance")}
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                  >
                    Report Maintenance Issue ({maintRequests.length} visible)
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 2: CAMPUSES                                                     */}
      {/* =================================================================== */}
      {activeTab === "campuses" && canViewCampuses && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
            <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5">
              <Building2 className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
              Institutional Campuses ({campuses.length})
            </h3>
            {campuses.length === 0 ? (
              <EmptyState
                title="No Campuses Found"
                description="Add a campus site to anchor buildings, rooms, assets, and maintenance workflows."
              />
            ) : (
              <div className="space-y-2">
                {campuses.map((c) => (
                  <div
                    key={c.id}
                    className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3 flex flex-wrap items-center justify-between gap-2"
                  >
                    <div>
                      <div className="text-sm font-bold text-[var(--campus-text)]">
                        {c.code} — {c.name}
                      </div>
                      <div className="text-xs text-[var(--campus-muted)]">
                        {[c.city, c.state_region, c.country_code].filter(Boolean).join(", ") ||
                          "Address optional"}{" "}
                        · {c.timezone}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-[var(--campus-muted)]">
                        {c.building_count} bldgs · {c.room_count} rooms
                      </span>
                      <FacBadge label={c.operational_status} tone={statusTone(c.operational_status)} />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {canManageCampuses && (
            <form
              className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Create campus", async () => {
                  await createFacilityCampus({
                    code: campusCode,
                    name: campusName,
                    city: campusCity || undefined,
                    timezone: campusTimezone,
                  });
                  setCampusCode("");
                  setCampusName("");
                  setCampusCity("");
                  setFeedbackMsg("Campus created successfully.");
                });
              }}
            >
              <h3 className="text-sm font-bold text-[var(--campus-text)]">Create Campus</h3>
              <div>
                <label htmlFor="fac-campus-code" className="block text-xs font-medium mb-1">
                  Campus Code
                </label>
                <input
                  id="fac-campus-code"
                  required
                  value={campusCode}
                  onChange={(e) => setCampusCode(e.target.value)}
                  placeholder="MAIN"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="fac-campus-name" className="block text-xs font-medium mb-1">
                  Campus Name
                </label>
                <input
                  id="fac-campus-name"
                  required
                  value={campusName}
                  onChange={(e) => setCampusName(e.target.value)}
                  placeholder="Main Academic Campus"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="fac-campus-city" className="block text-xs font-medium mb-1">
                  City
                </label>
                <input
                  id="fac-campus-city"
                  value={campusCity}
                  onChange={(e) => setCampusCity(e.target.value)}
                  placeholder="Bengaluru"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="fac-campus-tz" className="block text-xs font-medium mb-1">
                  Timezone
                </label>
                <input
                  id="fac-campus-tz"
                  required
                  value={campusTimezone}
                  onChange={(e) => setCampusTimezone(e.target.value)}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <button
                type="submit"
                disabled={busy}
                className="w-full py-2 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Create Campus
              </button>
            </form>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 3: BUILDINGS & FLOORS                                           */}
      {/* =================================================================== */}
      {activeTab === "buildings" && canViewBuildings && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 space-y-4">
            <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
              <h3 className="text-sm font-bold text-[var(--campus-text)]">
                Buildings ({buildings.length})
              </h3>
              {buildings.length === 0 ? (
                <EmptyState
                  title="No Buildings Configured"
                  description="Create a campus first, then add buildings and floor levels."
                />
              ) : (
                <div className="space-y-2">
                  {buildings.map((b) => {
                    const selected = b.id === selectedBuildingId;
                    return (
                      <button
                        key={b.id}
                        type="button"
                        onClick={() => setSelectedBuildingId(b.id)}
                        className={`w-full text-left rounded-xl border p-3 flex flex-wrap items-center justify-between gap-2 cursor-pointer ${
                          selected
                            ? "border-[#2864E8] bg-[#2864E8]/10"
                            : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                        }`}
                      >
                        <div>
                          <div className="text-sm font-bold text-[var(--campus-text)]">
                            {b.code} — {b.name}
                          </div>
                          <div className="text-xs text-[var(--campus-muted)]">
                            {b.campus_code} · {b.building_type} · {b.floor_count} floors ·{" "}
                            {b.room_count} rooms
                          </div>
                        </div>
                        <FacBadge label={b.operational_status} tone={statusTone(b.operational_status)} />
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            {selectedBuildingId && (
              <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
                <h3 className="text-sm font-bold text-[var(--campus-text)]">
                  Floors for Selected Building ({floors.length})
                </h3>
                {floors.length === 0 ? (
                  <p className="text-xs text-[var(--campus-muted)]">
                    No floor records added yet for this building.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {floors.map((f) => (
                      <div
                        key={f.id}
                        className="rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] px-3 py-2 text-xs"
                      >
                        <span className="font-bold">{f.floor_code}</span> · {f.display_name}{" "}
                        <span className="text-[var(--campus-muted)]">
                          (order {f.sort_order}, {f.room_count} rooms)
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {canManageBuildings && (
            <div className="space-y-4">
              <form
                className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!bldgCampusId) return;
                  runAction("Create building", async () => {
                    const created = await createFacilityBuilding({
                      campus_id: bldgCampusId,
                      code: bldgCode,
                      name: bldgName,
                      building_type: bldgType,
                      total_floors: Number(bldgTotalFloors) || 1,
                    });
                    setSelectedBuildingId(created.id);
                    setBldgCode("");
                    setBldgName("");
                    setFeedbackMsg(`Building ${created.code} created.`);
                  });
                }}
              >
                <h3 className="text-sm font-bold text-[var(--campus-text)]">Create Building</h3>
                <div>
                  <label htmlFor="fac-bldg-campus" className="block text-xs font-medium mb-1">
                    Campus
                  </label>
                  <select
                    id="fac-bldg-campus"
                    value={bldgCampusId}
                    onChange={(e) => setBldgCampusId(e.target.value)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">Select campus...</option>
                    {campuses.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label htmlFor="fac-bldg-code" className="block text-xs font-medium mb-1">
                      Building Code
                    </label>
                    <input
                      id="fac-bldg-code"
                      required
                      value={bldgCode}
                      onChange={(e) => setBldgCode(e.target.value)}
                      placeholder="CSB"
                      className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    />
                  </div>
                  <div>
                    <label htmlFor="fac-bldg-floors" className="block text-xs font-medium mb-1">
                      Planned Floors
                    </label>
                    <input
                      id="fac-bldg-floors"
                      type="number"
                      min={1}
                      max={200}
                      value={bldgTotalFloors}
                      onChange={(e) => setBldgTotalFloors(e.target.value)}
                      className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="fac-bldg-name" className="block text-xs font-medium mb-1">
                    Building Name
                  </label>
                  <input
                    id="fac-bldg-name"
                    required
                    value={bldgName}
                    onChange={(e) => setBldgName(e.target.value)}
                    placeholder="Computer Science Block"
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fac-bldg-type" className="block text-xs font-medium mb-1">
                    Building Type
                  </label>
                  <select
                    id="fac-bldg-type"
                    value={bldgType}
                    onChange={(e) => setBldgType(e.target.value as BuildingType)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="academic">Academic</option>
                    <option value="laboratory">Laboratory</option>
                    <option value="administrative">Administrative</option>
                    <option value="library">Library</option>
                    <option value="auditorium_complex">Auditorium Complex</option>
                    <option value="sports_complex">Sports Complex</option>
                    <option value="mixed_use">Mixed Use</option>
                  </select>
                </div>
                <button
                  type="submit"
                  disabled={busy || !bldgCampusId}
                  className="w-full py-2 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  Create Building
                </button>
              </form>

              {selectedBuildingId && (
                <form
                  className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    runAction("Add floor", async () => {
                      await createBuildingFloor(selectedBuildingId, {
                        floor_code: floorCode,
                        display_name: floorDisplayName,
                        sort_order: Number(floorSortOrder) || 0,
                      });
                      setFloorCode("");
                      setFloorDisplayName("");
                      setFeedbackMsg("Floor added to building.");
                    });
                  }}
                >
                  <h3 className="text-sm font-bold text-[var(--campus-text)]">Add Floor Level</h3>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="fac-floor-code" className="block text-xs font-medium mb-1">
                        Floor Code
                      </label>
                      <input
                        id="fac-floor-code"
                        required
                        value={floorCode}
                        onChange={(e) => setFloorCode(e.target.value)}
                        placeholder="G or B1"
                        className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="fac-floor-order" className="block text-xs font-medium mb-1">
                        Sort Order
                      </label>
                      <input
                        id="fac-floor-order"
                        type="number"
                        value={floorSortOrder}
                        onChange={(e) => setFloorSortOrder(e.target.value)}
                        className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                      />
                    </div>
                  </div>
                  <div>
                    <label htmlFor="fac-floor-name" className="block text-xs font-medium mb-1">
                      Display Name
                    </label>
                    <input
                      id="fac-floor-name"
                      required
                      value={floorDisplayName}
                      onChange={(e) => setFloorDisplayName(e.target.value)}
                      placeholder="Ground Floor"
                      className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={busy}
                    className="w-full py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:bg-[var(--campus-surface)] text-xs font-semibold cursor-pointer"
                  >
                    Add Floor
                  </button>
                </form>
              )}
            </div>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 4: ROOMS & ACADEMIC SCHEDULING                                */}
      {/* =================================================================== */}
      {activeTab === "rooms" && canViewRooms && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 space-y-4">
            <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5">
                  <DoorOpen className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                  Physical Rooms ({rooms.length})
                </h3>
                <div className="flex flex-wrap gap-2">
                  <label htmlFor="fac-room-search" className="sr-only">
                    Search rooms
                  </label>
                  <input
                    id="fac-room-search"
                    value={roomSearch}
                    onChange={(e) => setRoomSearch(e.target.value)}
                    placeholder="Search code/name..."
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                  <label htmlFor="fac-room-status-filter" className="sr-only">
                    Filter room status
                  </label>
                  <select
                    id="fac-room-status-filter"
                    value={roomStatusFilter}
                    onChange={(e) =>
                      setRoomStatusFilter(e.target.value as FacilityRoomStatus | "")
                    }
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">All Statuses</option>
                    <option value="operational">Operational</option>
                    <option value="maintenance">Maintenance</option>
                    <option value="closed">Closed</option>
                    <option value="decommissioned">Decommissioned</option>
                  </select>
                </div>
              </div>

              {rooms.length === 0 ? (
                <EmptyState
                  title="No Physical Rooms Found"
                  description="Add rooms under a building floor to track equipment, maintenance, and academic links."
                />
              ) : (
                <div className="space-y-2">
                  {rooms.map((rm) => (
                    <div
                      key={rm.id}
                      className={`rounded-xl border p-3 flex flex-wrap items-center justify-between gap-2 ${
                        selectedRoom?.id === rm.id
                          ? "border-[#2864E8] bg-[#2864E8]/10"
                          : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                      }`}
                    >
                      <div>
                        <div className="text-sm font-bold text-[var(--campus-text)]">
                          {rm.room_code} — {rm.room_name}
                        </div>
                        <div className="text-xs text-[var(--campus-muted)]">
                          {rm.campus_code} / {rm.building_code} / {rm.floor_code} ·{" "}
                          {rm.room_type} · Cap {rm.capacity}
                          {rm.department_code ? ` · Dept ${rm.department_code}` : " · Campus Shared"}
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {rm.linked_academic_room_id ? (
                          <FacBadge label="Academic Linked" tone="info" />
                        ) : null}
                        {rm.blocking_maintenance_count > 0 ? (
                          <FacBadge
                            label={`${rm.blocking_maintenance_count} Blocking Maint`}
                            tone="danger"
                          />
                        ) : null}
                        <FacBadge label={rm.operational_status} tone={statusTone(rm.operational_status)} />
                        <button
                          type="button"
                          onClick={() => inspectRoomImpact(rm)}
                          className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-medium cursor-pointer"
                        >
                          Inspect Impact
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {selectedRoom && (
              <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-bold text-[var(--campus-text)]">
                      Scheduling &amp; Maintenance Impact: {selectedRoom.room_code}
                    </h3>
                    <p className="text-xs text-[var(--campus-muted)]">
                      {selectedRoom.linked_academic_room_id
                        ? `Linked Academic Room (${selectedRoom.academic_room_status ?? "active"})`
                        : "Not linked to Academic Scheduling"}
                    </p>
                  </div>
                  {roomImpact && (
                    <FacBadge
                      label={
                        roomImpact.scheduling_available
                          ? "Scheduling Available"
                          : "Scheduling Blocked"
                      }
                      tone={roomImpact.scheduling_available ? "success" : "danger"}
                    />
                  )}
                </div>

                {roomImpact?.unavailable_reason && (
                  <p className="text-xs font-medium text-rose-700 dark:text-rose-300">
                    {roomImpact.unavailable_reason}
                  </p>
                )}

                {roomImpact && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                    <div className="rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3">
                      <div className="font-semibold mb-1">
                        Timetable Sessions ({roomImpact.impacted_timetable_sessions.length})
                      </div>
                      {roomImpact.impacted_timetable_sessions.length === 0 ? (
                        <div className="text-[var(--campus-muted)]">None scheduled</div>
                      ) : (
                        roomImpact.impacted_timetable_sessions.map((s) => (
                          <div key={s.schedule_id} className="py-1 border-t border-[var(--campus-border)]">
                            {s.course_code} · {s.day_or_date} {s.start_time}-{s.end_time} ({s.parent_status})
                          </div>
                        ))
                      )}
                    </div>
                    <div className="rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3">
                      <div className="font-semibold mb-1">
                        Examination Sessions ({roomImpact.impacted_examination_sessions.length})
                      </div>
                      {roomImpact.impacted_examination_sessions.length === 0 ? (
                        <div className="text-[var(--campus-muted)]">None scheduled</div>
                      ) : (
                        roomImpact.impacted_examination_sessions.map((s) => (
                          <div key={s.schedule_id} className="py-1 border-t border-[var(--campus-border)]">
                            {s.course_code} ({s.code_or_name}) · {s.day_or_date} {s.start_time}-{s.end_time}
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                )}

                {canManageRooms && (
                  <div className="border-t border-[var(--campus-border)] pt-3 space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <label htmlFor="fac-rm-status-reason" className="text-xs font-medium">
                        Status Change Reason:
                      </label>
                      <input
                        id="fac-rm-status-reason"
                        value={roomStatusReason}
                        onChange={(e) => setRoomStatusReason(e.target.value)}
                        className="flex-1 min-w-[180px] px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                      />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {selectedRoom.operational_status !== "operational" && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            runAction("Restore room", async () => {
                              const upd = await transitionFacilityRoomStatus(selectedRoom.id, {
                                operational_status: "operational",
                                reason: roomStatusReason || "Restored to operational",
                              });
                              setSelectedRoom(upd);
                              await inspectRoomImpact(upd);
                              setFeedbackMsg(`Room ${upd.room_code} restored to operational.`);
                            })
                          }
                          className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold cursor-pointer"
                        >
                          Restore Operational
                        </button>
                      )}
                      {selectedRoom.operational_status !== "maintenance" && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            setConfirmState({
                              title: `Put Room ${selectedRoom.room_code} Under Maintenance?`,
                              description:
                                "Existing published timetables and examination sessions remain intact, while new academic room assignments are blocked.",
                              action: () =>
                                runAction("Room maintenance", async () => {
                                  const upd = await transitionFacilityRoomStatus(
                                    selectedRoom.id,
                                    {
                                      operational_status: "maintenance",
                                      reason: roomStatusReason || "Scheduled maintenance",
                                    }
                                  );
                                  setSelectedRoom(upd);
                                  await inspectRoomImpact(upd);
                                  setFeedbackMsg(
                                    `Room ${upd.room_code} marked under maintenance.`
                                  );
                                }),
                            })
                          }
                          className="px-3 py-1.5 rounded-lg bg-amber-600 text-white text-xs font-semibold cursor-pointer"
                        >
                          Set Under Maintenance
                        </button>
                      )}
                      {!selectedRoom.linked_academic_room_id && (
                        <div className="flex items-center gap-2">
                          {unlinkedAcadRooms.length > 0 && (
                            <>
                              <label htmlFor="fac-link-acad" className="sr-only">
                                Unlinked Academic Room
                              </label>
                              <select
                                id="fac-link-acad"
                                value={linkTargetAcadId}
                                onChange={(e) => setLinkTargetAcadId(e.target.value)}
                                className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                              >
                                {unlinkedAcadRooms.map((u) => (
                                  <option key={u.id} value={u.id}>
                                    Link {u.room_code} ({u.room_name})
                                  </option>
                                ))}
                              </select>
                              <button
                                type="button"
                                disabled={busy || !linkTargetAcadId}
                                onClick={() =>
                                  runAction("Link academic room", async () => {
                                    const upd = await linkAcademicRoomToFacility(selectedRoom.id, {
                                      academic_room_id: linkTargetAcadId,
                                    });
                                    setSelectedRoom(upd);
                                    await inspectRoomImpact(upd);
                                    setFeedbackMsg("Linked to existing Academic Room.");
                                  })
                                }
                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                              >
                                <Link2 className="w-3.5 h-3.5" aria-hidden="true" />
                                Link Existing
                              </button>
                            </>
                          )}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              runAction("Register academic room", async () => {
                                const upd = await linkAcademicRoomToFacility(selectedRoom.id, {
                                  create_if_unlinked: true,
                                });
                                setSelectedRoom(upd);
                                await inspectRoomImpact(upd);
                                setFeedbackMsg("Registered in Academic Scheduling.");
                              })
                            }
                            className="px-2.5 py-1 rounded-lg border border-[#2864E8] text-[#2864E8] text-xs font-semibold cursor-pointer"
                          >
                            Register for Academics
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {canManageRooms && (
            <form
              className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!roomFloorId) return;
                runAction("Create facility room", async () => {
                  const created = await createFacilityRoom({
                    floor_id: roomFloorId,
                    department_id: roomDeptId || null,
                    room_code: roomCode,
                    room_name: roomName,
                    room_type: roomType,
                    capacity: Number(roomCapacity) || 30,
                    register_for_academics: roomAcademicMode === "register",
                    link_academic_room_id:
                      roomAcademicMode === "link" ? roomLinkAcadId || null : null,
                  });
                  setRoomCode("");
                  setRoomName("");
                  await inspectRoomImpact(created);
                  setFeedbackMsg(`Room ${created.room_code} created.`);
                });
              }}
            >
              <h3 className="text-sm font-bold text-[var(--campus-text)]">Create Physical Room</h3>
              <div>
                <label htmlFor="fac-rm-bldg" className="block text-xs font-medium mb-1">
                  Building
                </label>
                <select
                  id="fac-rm-bldg"
                  value={selectedBuildingId}
                  onChange={(e) => setSelectedBuildingId(e.target.value)}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">Select building...</option>
                  {buildings.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.code} — {b.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="fac-rm-floor" className="block text-xs font-medium mb-1">
                  Floor
                </label>
                <select
                  id="fac-rm-floor"
                  value={roomFloorId}
                  onChange={(e) => setRoomFloorId(e.target.value)}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">Select floor...</option>
                  {floors.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.floor_code} — {f.display_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label htmlFor="fac-rm-code" className="block text-xs font-medium mb-1">
                    Room Code
                  </label>
                  <input
                    id="fac-rm-code"
                    required
                    value={roomCode}
                    onChange={(e) => setRoomCode(e.target.value)}
                    placeholder="CS-201"
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fac-rm-cap" className="block text-xs font-medium mb-1">
                    Capacity
                  </label>
                  <input
                    id="fac-rm-cap"
                    type="number"
                    min={1}
                    max={10000}
                    value={roomCapacity}
                    onChange={(e) => setRoomCapacity(e.target.value)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                </div>
              </div>
              <div>
                <label htmlFor="fac-rm-name" className="block text-xs font-medium mb-1">
                  Room Name
                </label>
                <input
                  id="fac-rm-name"
                  required
                  value={roomName}
                  onChange={(e) => setRoomName(e.target.value)}
                  placeholder="Distributed Systems Hall"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label htmlFor="fac-rm-type" className="block text-xs font-medium mb-1">
                    Room Type
                  </label>
                  <select
                    id="fac-rm-type"
                    value={roomType}
                    onChange={(e) => setRoomType(e.target.value as FacilityRoomType)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="classroom">Classroom</option>
                    <option value="lecture_hall">Lecture Hall</option>
                    <option value="laboratory">Laboratory</option>
                    <option value="computer_lab">Computer Lab</option>
                    <option value="seminar_room">Seminar Room</option>
                    <option value="auditorium">Auditorium</option>
                    <option value="meeting_room">Meeting Room</option>
                    <option value="library_space">Library Space</option>
                    <option value="office">Office</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="fac-rm-dept" className="block text-xs font-medium mb-1">
                    Department
                  </label>
                  <select
                    id="fac-rm-dept"
                    value={roomDeptId}
                    onChange={(e) => setRoomDeptId(e.target.value)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">Campus Shared</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.code} — {d.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div>
                <label htmlFor="fac-rm-acad-mode" className="block text-xs font-medium mb-1">
                  Academic Scheduling Integration
                </label>
                <select
                  id="fac-rm-acad-mode"
                  value={roomAcademicMode}
                  onChange={(e) =>
                    setRoomAcademicMode(e.target.value as "none" | "register" | "link")
                  }
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="register">Auto-register for Timetables &amp; Exams</option>
                  <option value="link" disabled={unlinkedAcadRooms.length === 0}>
                    Link to Unlinked Legacy Academic Room ({unlinkedAcadRooms.length})
                  </option>
                  <option value="none">Physical Facility Only (Unlinked)</option>
                </select>
              </div>
              {roomAcademicMode === "link" && unlinkedAcadRooms.length > 0 && (
                <div>
                  <label htmlFor="fac-rm-legacy-pick" className="block text-xs font-medium mb-1">
                    Select Unlinked Academic Room
                  </label>
                  <select
                    id="fac-rm-legacy-pick"
                    value={roomLinkAcadId}
                    onChange={(e) => setRoomLinkAcadId(e.target.value)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    {unlinkedAcadRooms.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.room_code} — {u.room_name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <button
                type="submit"
                disabled={busy || !roomFloorId}
                className="w-full py-2 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Create Facility Room
              </button>
            </form>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 5: ASSETS & EQUIPMENT                                           */}
      {/* =================================================================== */}
      {activeTab === "assets" && canViewAssets && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5">
                <Package className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                Facility Assets ({assets.length})
              </h3>
              <label htmlFor="fac-asset-search" className="sr-only">
                Search assets
              </label>
              <input
                id="fac-asset-search"
                value={assetSearch}
                onChange={(e) => setAssetSearch(e.target.value)}
                placeholder="Search code/name/serial..."
                className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
            </div>

            {assets.length === 0 ? (
              <EmptyState
                title="No Facility Assets Registered"
                description="Register projectors, HVAC units, lab instruments, or IT gear under a campus/room."
              />
            ) : (
              <div className="space-y-2">
                {assets.map((a) => (
                  <div
                    key={a.id}
                    className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3 flex flex-wrap items-center justify-between gap-2"
                  >
                    <div>
                      <div className="text-sm font-bold text-[var(--campus-text)]">
                        {a.asset_code} — {a.name}
                      </div>
                      <div className="text-xs text-[var(--campus-muted)]">
                        {a.category} · {a.campus_code}
                        {a.room_code ? ` / ${a.room_code}` : ""}
                        {a.manufacturer ? ` · ${a.manufacturer}` : ""}
                        {a.serial_number ? ` · SN: ${a.serial_number}` : ""}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <FacBadge label={a.operational_status} tone={statusTone(a.operational_status)} />
                      {canManageAssets && a.operational_status !== "retired" && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            const nextStatus: AssetOperationalStatus =
                              a.operational_status === "operational" ? "maintenance" : "operational";
                            runAction("Toggle asset status", async () => {
                              await updateFacilityAsset(a.id, { operational_status: nextStatus });
                              setFeedbackMsg(`Asset ${a.asset_code} marked ${nextStatus}.`);
                            });
                          }}
                          className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-xs font-medium cursor-pointer"
                        >
                          {a.operational_status === "operational" ? "Mark Maintenance" : "Restore"}
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {canManageAssets && (
            <form
              className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!assetCampusId) return;
                runAction("Register asset", async () => {
                  const created = await createFacilityAsset({
                    campus_id: assetCampusId,
                    building_id: assetBuildingId || null,
                    room_id: assetRoomId || null,
                    name: assetName,
                    category: assetCategory,
                    manufacturer: assetManufacturer || undefined,
                    serial_number: assetSerial || undefined,
                  });
                  setAssetName("");
                  setAssetManufacturer("");
                  setAssetSerial("");
                  setFeedbackMsg(`Asset ${created.asset_code} registered.`);
                });
              }}
            >
              <h3 className="text-sm font-bold text-[var(--campus-text)]">Register Asset</h3>
              <div>
                <label htmlFor="fac-ast-campus" className="block text-xs font-medium mb-1">
                  Campus
                </label>
                <select
                  id="fac-ast-campus"
                  value={assetCampusId}
                  onChange={(e) => setAssetCampusId(e.target.value)}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">Select campus...</option>
                  {campuses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.code} — {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="fac-ast-bldg" className="block text-xs font-medium mb-1">
                  Building (Optional)
                </label>
                <select
                  id="fac-ast-bldg"
                  value={assetBuildingId}
                  onChange={(e) => {
                    setAssetBuildingId(e.target.value);
                    setAssetRoomId("");
                  }}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">Campus-wide asset</option>
                  {buildings
                    .filter((b) => !assetCampusId || b.campus_id === assetCampusId)
                    .map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.code} — {b.name}
                      </option>
                    ))}
                </select>
              </div>
              {assetBuildingId && (
                <div>
                  <label htmlFor="fac-ast-room" className="block text-xs font-medium mb-1">
                    Room (Optional)
                  </label>
                  <select
                    id="fac-ast-room"
                    value={assetRoomId}
                    onChange={(e) => setAssetRoomId(e.target.value)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">Building common asset</option>
                    {rooms
                      .filter((r) => r.building_id === assetBuildingId)
                      .map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.room_code} — {r.room_name}
                        </option>
                      ))}
                  </select>
                </div>
              )}
              <div>
                <label htmlFor="fac-ast-name" className="block text-xs font-medium mb-1">
                  Asset Name
                </label>
                <input
                  id="fac-ast-name"
                  required
                  value={assetName}
                  onChange={(e) => setAssetName(e.target.value)}
                  placeholder="4K Laser Projector"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="fac-ast-cat" className="block text-xs font-medium mb-1">
                  Category
                </label>
                <select
                  id="fac-ast-cat"
                  value={assetCategory}
                  onChange={(e) => setAssetCategory(e.target.value as AssetCategory)}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="av_equipment">AV Equipment</option>
                  <option value="it_hardware">IT Hardware</option>
                  <option value="lab_instrument">Lab Instrument</option>
                  <option value="hvac">HVAC</option>
                  <option value="electrical">Electrical</option>
                  <option value="furniture">Furniture</option>
                  <option value="safety_equipment">Safety Equipment</option>
                  <option value="other">Other</option>
                </select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label htmlFor="fac-ast-mfg" className="block text-xs font-medium mb-1">
                    Manufacturer
                  </label>
                  <input
                    id="fac-ast-mfg"
                    value={assetManufacturer}
                    onChange={(e) => setAssetManufacturer(e.target.value)}
                    placeholder="Epson"
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fac-ast-sn" className="block text-xs font-medium mb-1">
                    Serial Number
                  </label>
                  <input
                    id="fac-ast-sn"
                    value={assetSerial}
                    onChange={(e) => setAssetSerial(e.target.value)}
                    placeholder="SN-1001"
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  />
                </div>
              </div>
              <button
                type="submit"
                disabled={busy || !assetCampusId}
                className="w-full py-2 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Register Asset
              </button>
            </form>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 6: MAINTENANCE REQUESTS & WORK ORDERS                           */}
      {/* =================================================================== */}
      {activeTab === "maintenance" && (canViewMaint || canCreateMaint) && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 space-y-4">
            <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5">
                  <Wrench className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                  Maintenance Work Orders ({maintRequests.length})
                </h3>
                <div className="flex flex-wrap items-center gap-2">
                  {canManageMaint && (
                    <label className="inline-flex items-center gap-1.5 text-xs cursor-pointer">
                      <input
                        type="checkbox"
                        checked={maintAssignedToMe}
                        onChange={(e) => setMaintAssignedToMe(e.target.checked)}
                      />
                      Assigned to me
                    </label>
                  )}
                  <label htmlFor="fac-mnt-status-filter" className="sr-only">
                    Filter maintenance status
                  </label>
                  <select
                    id="fac-mnt-status-filter"
                    value={maintStatusFilter}
                    onChange={(e) =>
                      setMaintStatusFilter(e.target.value as MaintenanceStatus | "")
                    }
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">All Statuses</option>
                    <option value="submitted">Submitted</option>
                    <option value="acknowledged">Acknowledged</option>
                    <option value="assigned">Assigned</option>
                    <option value="in_progress">In Progress</option>
                    <option value="resolved">Resolved</option>
                    <option value="closed">Closed</option>
                    <option value="cancelled">Cancelled</option>
                  </select>
                </div>
              </div>

              {maintRequests.length === 0 ? (
                <EmptyState
                  title="No Maintenance Requests Found"
                  description="Submit a new facility issue using the form, or clear status filters."
                />
              ) : (
                <div className="space-y-2">
                  {maintRequests.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => inspectMaintenanceDetail(m.id)}
                      className={`w-full text-left rounded-xl border p-3 flex flex-wrap items-center justify-between gap-2 cursor-pointer ${
                        selectedMaint?.id === m.id
                          ? "border-[#2864E8] bg-[#2864E8]/10"
                          : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                      }`}
                    >
                      <div>
                        <div className="text-sm font-bold text-[var(--campus-text)]">
                          {m.request_number} — {m.title}
                        </div>
                        <div className="text-xs text-[var(--campus-muted)]">
                          {m.campus_code}
                          {m.room_code ? ` / ${m.room_code}` : ""} · {m.category} · Reported by{" "}
                          {m.reported_by_name ?? "User"}
                          {m.assigned_to_name ? ` · Assigned to ${m.assigned_to_name}` : ""}
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {m.blocks_scheduling ? (
                          <FacBadge label="Blocks Scheduling" tone="danger" />
                        ) : null}
                        <FacBadge label={m.priority} tone={priorityTone(m.priority)} />
                        <FacBadge label={m.status} tone={statusTone(m.status)} />
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {selectedMaint && (
              <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-bold text-[var(--campus-text)]">
                      {selectedMaint.request_number}: {selectedMaint.title}
                    </h3>
                    <p className="text-xs text-[var(--campus-muted)] mt-0.5">
                      {selectedMaint.description}
                    </p>
                  </div>
                  <FacBadge label={selectedMaint.status} tone={statusTone(selectedMaint.status)} />
                </div>

                {canManageMaint &&
                  selectedMaint.status !== "closed" &&
                  selectedMaint.status !== "cancelled" && (
                    <div className="border-t border-[var(--campus-border)] pt-3 space-y-3">
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        <div>
                          <label htmlFor="fac-tr-assignee" className="block text-xs font-medium mb-1">
                            Assign Technician / Manager
                          </label>
                          <select
                            id="fac-tr-assignee"
                            value={trAssigneeId}
                            onChange={(e) => setTrAssigneeId(e.target.value)}
                            className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                          >
                            <option value="">Keep current / Unassigned</option>
                            {assignees.map((a) => (
                              <option key={a.user_id} value={a.user_id}>
                                {a.full_name} ({a.email})
                              </option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label htmlFor="fac-tr-reason" className="block text-xs font-medium mb-1">
                            Transition Reason (Min 5 chars)
                          </label>
                          <input
                            id="fac-tr-reason"
                            value={trReason}
                            onChange={(e) => setTrReason(e.target.value)}
                            placeholder="Dispatched technician / repair verification"
                            className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                          />
                        </div>
                      </div>

                      <div>
                        <label htmlFor="fac-tr-notes" className="block text-xs font-medium mb-1">
                          Resolution Notes (Optional)
                        </label>
                        <input
                          id="fac-tr-notes"
                          value={trResolutionNotes}
                          onChange={(e) => setTrResolutionNotes(e.target.value)}
                          placeholder="Replaced hardware component and tested output"
                          className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                        />
                      </div>

                      {selectedMaint.room_id && (
                        <label className="inline-flex items-center gap-1.5 text-xs cursor-pointer">
                          <input
                            type="checkbox"
                            checked={trSetRoomMaint}
                            onChange={(e) => setTrSetRoomMaint(e.target.checked)}
                          />
                          Put linked room into Maintenance status on Start / Restore on Resolve
                        </label>
                      )}

                      <div className="flex flex-wrap gap-2">
                        {selectedMaint.status === "submitted" && (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                runAction("Acknowledge work order", async () => {
                                  const upd = await transitionMaintenanceRequest(selectedMaint.id, {
                                    target_status: "acknowledged",
                                    reason: trReason || "Acknowledged by facilities desk",
                                  });
                                  setSelectedMaint(upd);
                                  setTrReason("");
                                  setFeedbackMsg("Request acknowledged.");
                                })
                              }
                              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                            >
                              Acknowledge
                            </button>
                            <button
                              type="button"
                              disabled={busy || !trAssigneeId}
                              onClick={() =>
                                runAction("Assign work order", async () => {
                                  const upd = await transitionMaintenanceRequest(selectedMaint.id, {
                                    target_status: "assigned",
                                    assigned_to_user_id: trAssigneeId,
                                    reason: trReason || "Assigned to maintenance technician",
                                  });
                                  setSelectedMaint(upd);
                                  setTrReason("");
                                  setFeedbackMsg("Work order assigned.");
                                })
                              }
                              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                            >
                              Assign Technician
                            </button>
                          </>
                        )}
                        {(selectedMaint.status === "acknowledged" ||
                          selectedMaint.status === "assigned") && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              runAction("Start repair work", async () => {
                                const upd = await transitionMaintenanceRequest(selectedMaint.id, {
                                  target_status: "in_progress",
                                  reason: trReason || "Technician started repair work",
                                  set_room_under_maintenance: trSetRoomMaint,
                                });
                                setSelectedMaint(upd);
                                setTrReason("");
                                setFeedbackMsg("Work order started.");
                              })
                            }
                            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                          >
                            Start Work
                          </button>
                        )}
                        {selectedMaint.status === "in_progress" && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              runAction("Resolve work order", async () => {
                                const upd = await transitionMaintenanceRequest(selectedMaint.id, {
                                  target_status: "resolved",
                                  resolution_notes: trResolutionNotes || undefined,
                                  reason: trReason || "Repair completed and verified",
                                  set_room_under_maintenance: trSetRoomMaint,
                                });
                                setSelectedMaint(upd);
                                setTrReason("");
                                setFeedbackMsg("Work order resolved.");
                              })
                            }
                            className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold cursor-pointer"
                          >
                            Resolve Work Order
                          </button>
                        )}
                        {selectedMaint.status === "resolved" && (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                setConfirmState({
                                  title: `Close Work Order ${selectedMaint.request_number}?`,
                                  description:
                                    "Closing marks this ticket terminal. You cannot reopen it once closed.",
                                  action: () =>
                                    runAction("Close work order", async () => {
                                      const upd = await transitionMaintenanceRequest(
                                        selectedMaint.id,
                                        {
                                          target_status: "closed",
                                          reason: trReason || "Confirmed resolved and closed",
                                        }
                                      );
                                      setSelectedMaint(upd);
                                      setTrReason("");
                                      setFeedbackMsg("Work order closed.");
                                    }),
                                })
                              }
                              className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white text-xs font-semibold cursor-pointer"
                            >
                              Close Ticket
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                runAction("Reopen work order", async () => {
                                  const upd = await transitionMaintenanceRequest(selectedMaint.id, {
                                    target_status: "in_progress",
                                    reason: trReason || "Issue recurred; reopened for inspection",
                                  });
                                  setSelectedMaint(upd);
                                  setTrReason("");
                                  setFeedbackMsg("Work order reopened.");
                                })
                              }
                              className="px-3 py-1.5 rounded-lg border border-amber-600 text-amber-700 dark:text-amber-300 text-xs font-semibold cursor-pointer"
                            >
                              Reopen
                            </button>
                          </>
                        )}
                        {selectedMaint.status !== "resolved" && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              setConfirmState({
                                title: `Cancel Work Order ${selectedMaint.request_number}?`,
                                description:
                                  "Cancelling permanently ends this request and lifts its scheduling block if active.",
                                action: () =>
                                  runAction("Cancel work order", async () => {
                                    const upd = await transitionMaintenanceRequest(
                                      selectedMaint.id,
                                      {
                                        target_status: "cancelled",
                                        reason: trReason || "Cancelled by facilities operations",
                                      }
                                    );
                                    setSelectedMaint(upd);
                                    setTrReason("");
                                    setFeedbackMsg("Work order cancelled.");
                                  }),
                              })
                            }
                            className="px-3 py-1.5 rounded-lg border border-rose-600 text-rose-700 dark:text-rose-300 text-xs font-semibold cursor-pointer"
                          >
                            Cancel Request
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                <div className="border-t border-[var(--campus-border)] pt-3">
                  <h4 className="text-xs font-bold text-[var(--campus-text)] flex items-center gap-1.5 mb-2">
                    <History className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    Work Order Timeline ({selectedMaint.history.length})
                  </h4>
                  <div className="space-y-1.5">
                    {selectedMaint.history.map((h) => (
                      <div
                        key={h.id}
                        className="text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] px-2.5 py-1.5 flex flex-wrap justify-between gap-2"
                      >
                        <div>
                          <span className="font-semibold">{h.event_type}</span>
                          {h.to_status ? ` → ${h.to_status}` : ""}
                          {h.reason ? ` · ${h.reason}` : ""}
                        </div>
                        <span className="text-[var(--campus-muted)]">
                          {h.actor_name ?? "System"}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>

          {canCreateMaint && (
            <form
              className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!reqCampusId) return;
                runAction("Submit maintenance request", async () => {
                  const created = await createMaintenanceRequest({
                    campus_id: reqCampusId,
                    building_id: reqBuildingId || null,
                    room_id: reqRoomId || null,
                    asset_id: reqAssetId || null,
                    category: reqCategory,
                    priority: reqPriority,
                    title: reqTitle,
                    description: reqDescription,
                    blocks_scheduling: canManageMaint ? reqBlocksScheduling : false,
                  });
                  setReqTitle("");
                  setReqDescription("");
                  setReqBlocksScheduling(false);
                  setSelectedMaint(created);
                  setFeedbackMsg(`Maintenance request ${created.request_number} submitted.`);
                });
              }}
            >
              <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5">
                <ClipboardList className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                Submit Maintenance Request
              </h3>
              <div>
                <label htmlFor="fac-req-campus" className="block text-xs font-medium mb-1">
                  Campus
                </label>
                <select
                  id="fac-req-campus"
                  value={reqCampusId}
                  onChange={(e) => {
                    setReqCampusId(e.target.value);
                    setReqBuildingId("");
                    setReqRoomId("");
                    setReqAssetId("");
                  }}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">Select campus...</option>
                  {campuses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.code} — {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="fac-req-bldg" className="block text-xs font-medium mb-1">
                  Building (Optional)
                </label>
                <select
                  id="fac-req-bldg"
                  value={reqBuildingId}
                  onChange={(e) => {
                    setReqBuildingId(e.target.value);
                    setReqRoomId("");
                    setReqAssetId("");
                  }}
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">Campus exterior / shared</option>
                  {buildings
                    .filter((b) => !reqCampusId || b.campus_id === reqCampusId)
                    .map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.code} — {b.name}
                      </option>
                    ))}
                </select>
              </div>
              {reqBuildingId && (
                <div>
                  <label htmlFor="fac-req-room" className="block text-xs font-medium mb-1">
                    Room (Optional)
                  </label>
                  <select
                    id="fac-req-room"
                    value={reqRoomId}
                    onChange={(e) => {
                      setReqRoomId(e.target.value);
                      setReqAssetId("");
                    }}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">Whole building / corridor</option>
                    {filteredRoomsForReq.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.room_code} — {r.room_name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {filteredAssetsForReq.length > 0 && (
                <div>
                  <label htmlFor="fac-req-asset" className="block text-xs font-medium mb-1">
                    Related Asset (Optional)
                  </label>
                  <select
                    id="fac-req-asset"
                    value={reqAssetId}
                    onChange={(e) => setReqAssetId(e.target.value)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="">No specific asset</option>
                    {filteredAssetsForReq.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.asset_code} — {a.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label htmlFor="fac-req-cat" className="block text-xs font-medium mb-1">
                    Category
                  </label>
                  <select
                    id="fac-req-cat"
                    value={reqCategory}
                    onChange={(e) => setReqCategory(e.target.value as MaintenanceCategory)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="electrical">Electrical</option>
                    <option value="hvac">HVAC</option>
                    <option value="it_av">IT / AV</option>
                    <option value="plumbing">Plumbing</option>
                    <option value="civil_structural">Civil / Structural</option>
                    <option value="lab_equipment">Lab Equipment</option>
                    <option value="furniture">Furniture</option>
                    <option value="safety_security">Safety / Security</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="fac-req-pri" className="block text-xs font-medium mb-1">
                    Priority
                  </label>
                  <select
                    id="fac-req-pri"
                    value={reqPriority}
                    onChange={(e) => setReqPriority(e.target.value as MaintenancePriority)}
                    className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                  >
                    <option value="low">Low</option>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                    <option value="critical">Critical</option>
                  </select>
                </div>
              </div>
              <div>
                <label htmlFor="fac-req-title" className="block text-xs font-medium mb-1">
                  Issue Summary
                </label>
                <input
                  id="fac-req-title"
                  required
                  minLength={3}
                  value={reqTitle}
                  onChange={(e) => setReqTitle(e.target.value)}
                  placeholder="Projector not powering on"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="fac-req-desc" className="block text-xs font-medium mb-1">
                  Detailed Description
                </label>
                <textarea
                  id="fac-req-desc"
                  required
                  minLength={5}
                  rows={3}
                  value={reqDescription}
                  onChange={(e) => setReqDescription(e.target.value)}
                  placeholder="Describe the issue and impact..."
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>
              {canManageMaint && reqRoomId && (
                <label className="inline-flex items-center gap-1.5 text-xs cursor-pointer">
                  <input
                    type="checkbox"
                    checked={reqBlocksScheduling}
                    onChange={(e) => setReqBlocksScheduling(e.target.checked)}
                  />
                  Block new Timetable &amp; Exam room scheduling
                </label>
              )}
              <button
                type="submit"
                disabled={busy || !reqCampusId}
                className="w-full py-2 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                Submit Maintenance Request
              </button>
            </form>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 7: GOVERNANCE AUDIT LOG                                         */}
      {/* =================================================================== */}
      {activeTab === "audit" && canViewReports && (
        <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-4 space-y-3">
          <h3 className="text-sm font-bold text-[var(--campus-text)] flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            Facilities Governance Audit Trail ({auditEvents.length})
          </h3>
          {auditEvents.length === 0 ? (
            <EmptyState
              title="No Audit Events Recorded Yet"
              description="Campus, building, room, asset, and maintenance changes are logged immutably here."
            />
          ) : (
            <div className="space-y-2">
              {auditEvents.map((ev) => (
                <div
                  key={ev.id}
                  className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3 text-xs flex flex-wrap items-center justify-between gap-2"
                >
                  <div>
                    <span className="font-bold">{ev.action}</span> · {ev.entity_type}{" "}
                    <span className="text-[var(--campus-muted)]">{ev.entity_id.slice(0, 8)}</span>
                    {ev.reason ? ` · ${ev.reason}` : ""}
                  </div>
                  <div className="text-[var(--campus-muted)]">
                    {ev.actor_name ?? "System"} · {ev.created_at.slice(0, 19).replace("T", " ")}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
