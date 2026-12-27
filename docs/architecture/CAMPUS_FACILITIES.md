# CampusOS — Campus Facilities Management Foundation (`CAMPUSOS-018`)

## 1. Domain Model & Separation of Concerns

Campus Facilities Management models institutional physical infrastructure cleanly alongside existing Academic Scheduling (`academic_rooms`), Student Information, and Examination modules, with strict multi-tenant isolation (`tenant_id`, composite FKs, and forced PostgreSQL RLS).

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **Facility Counter** | `facility_counters` | Per-tenant, per-year sequence allocator (`AST-<YYYY>-<NNNNNN>` for assets, `MNT-<YYYY>-<NNNNNN>` for maintenance requests) via atomic `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Campus** | `facility_campuses` | Physical university campus/site (`code`, `name`, address, IANA `timezone`, `operational_status` in `active \| inactive \| maintenance \| closed`, contact metadata). Unique `(tenant_id, code)`. |
| **Building** | `facility_buildings` | Physical structure anchored to campus via composite FK `(tenant_id, campus_id)`. Enforces `building_type` (`academic \| laboratory \| administrative \| library \| auditorium_complex \| sports_complex \| mixed_use \| utility \| other`), `total_floors >= 1`, and immutable `(tenant_id, campus_id, code)`. |
| **Floor** | `facility_floors` | Level inside a building anchored via `(tenant_id, campus_id, building_id)`. Supports arbitrary floor codes (`B2`, `B1`, `G`, `M`, `01`, etc.) and integer `sort_order` (`-50..300`), verified via `trg_enforce_facility_floor_rules`. |
| **Facility Room** | `facility_rooms` | Canonical physical space anchored to `(tenant_id, campus_id, building_id, floor_id)` and optional `(tenant_id, department_id)`. Supports `operational_status` (`operational \| maintenance \| closed \| decommissioned`), accessibility attributes, capacity (`1..10000`, capped at `5000` when linked to academic scheduling), and DB trigger `trg_sync_facility_room_to_academic_room`. |
| **Facility Asset** | `facility_assets` | Tracked equipment/infrastructure item (`av_equipment \| it_hardware \| lab_instrument \| hvac \| electrical \| furniture \| safety_equipment \| sports_gear \| other`) anchored to campus and optional building/room. Hierarchy trigger `trg_enforce_facility_asset_rules` prevents cross-campus/cross-building mismatches. |
| **Maintenance Request** | `facility_maintenance_requests` | Controlled work-order lifecycle (`submitted -> acknowledged -> assigned -> in_progress -> resolved -> closed`, `resolved -> in_progress` reopen, or `cancelled`). Supports optional `blocks_scheduling` and `[maintenance_start_at, maintenance_end_at)` time window. Guarded by `trg_enforce_maintenance_request_rules` and deferred history check `trg_verify_maintenance_transition_history`. |
| **Maintenance History** | `facility_maintenance_history` | Append-only lifecycle log with forced `xid8` `created_txid := pg_current_xact_id()`, `SELECT, INSERT`-only privileges for `campusos_app`, and `trg_prevent_facility_mnt_history_mutation`. |
| **Facilities Audit Log** | `facility_audit_events` | Append-only governance audit trail with `xid8` `created_txid` and `trg_prevent_facility_audit_mutation`, redacting free-text request descriptions. |

---

## 2. Canonical Room Integration with Academic & Examination Scheduling

- **Nullable 1:1 Tenant-Safe Foreign Key**: `academic_rooms.facility_room_id` references `facility_rooms(tenant_id, id)` via composite FK `fk_academic_rooms_tenant_facility_room` and partial/unique `uq_academic_rooms_tenant_facility_room`. Pre-existing legacy `academic_rooms` keep functioning until optionally linked.
- **Single Source of Truth Synchronization**:
  - Updating `room_name`, `building`, `capacity`, `room_type`, `department_id`, or `operational_status` on a linked `facility_rooms` row automatically synchronizes `academic_rooms` via PostgreSQL trigger `campusos_sync_facility_room_to_academic_room()` (`operational -> active`, `maintenance -> maintenance`, `closed -> inactive`, `decommissioned -> archived`).
  - Attempting to directly mutate synced attributes or status via `/api/v1/academics/rooms/*` on a linked academic room fails closed with `409 ACADEMIC_ROOM_MANAGED_BY_FACILITIES`.
- **Canonical Concurrency & Scheduling Impact (`app/modules/facilities/availability.py`)**:
  - Lock DAG order across Facilities, Timetables, and Examinations prevents deadlocks:
    `[Academic/Exam parent locks] -> pg_advisory_xact_lock[_shared](0x46414352, academic_room_id) -> facility_rooms (FOR SHARE/UPDATE) -> academic_rooms (FOR SHARE/UPDATE) -> facility_maintenance_requests (FOR SHARE/UPDATE)`
  - `AcademicTimetableService._prepare_session_candidate` and `ExaminationManagementService.{create_session, update_session}` call `validate_academic_room_operational_and_lock(...)` so new session assignments check BOTH `facility_rooms.operational_status == 'operational'` AND active blocking maintenance windows (`409 ROOM_NOT_ACTIVE` or `409 ROOM_MAINTENANCE_BLOCKED`).
  - Marking a room under maintenance NEVER mutates or deletes already published timetables or existing scheduled/published examination sessions; instead, `/api/v1/facilities/rooms/{room_id}/maintenance-impact` surfaces impacted sessions cleanly for operational triage.

---

## 3. RBAC Permissions & Scope Enforcement (`20261227_0023_campus_facilities`)

| Role | Granted `facilities.*` Permissions | Restrictions & Scope |
| :--- | :--- | :--- |
| **University Admin (`UNIVERSITY_ADMIN`)** | All 12 (`campus`, `building`, `room`, `asset`, `maintenance`, `report`) | Full institution-wide governance. |
| **Lab Manager (`LAB_MANAGER`)** | `campus/building/room/asset/maintenance/report.view`, `room.manage`, `asset.manage`, `maintenance.create/manage` | Laboratory and room/asset/work-order operations without top-level campus/building creation. |
| **Maintenance Staff (`MAINTENANCE_STAFF`)** | `campus/building/room/asset/maintenance/report.view`, `asset.manage`, `maintenance.create/manage` | Institution-wide work-order execution, asset status updates, and scheduling impact coordination. |
| **Department Head (`DEPARTMENT_HEAD`)** | `campus/building/room/asset/maintenance/report.view`, `maintenance.create` | Strict `DEPARTMENT`-scoped visibility (`department_id` matches scope + campus-shared facilities where `department_id IS NULL`); denied cross-department room views (`403 FORBIDDEN_SCOPE`). |
| **Registrar & Exam Controller** | `campus/building/room/report.view` | Read-only facility status & scheduling readiness inspection. |
| **Faculty & Student** | `campus/building/room.view`, `maintenance.create` | Browse institutional campuses/buildings/rooms, submit non-blocking maintenance requests, and view **only** requests they personally submitted. Denied (`403`) from managing work orders, setting `blocks_scheduling=true`, or viewing other users' requests. |
| **HR Staff, Finance, Admissions, Parent, etc.** | None | Denied (`403`) across all `/api/v1/facilities/*` endpoints. |

---

## 4. API Endpoints (`/api/v1/facilities/*`)

- `GET / POST /facilities/campuses`, `PATCH /facilities/campuses/{campus_id}`
- `GET / POST /facilities/buildings`, `PATCH /facilities/buildings/{building_id}`
- `GET / POST /facilities/buildings/{building_id}/floors`, `PATCH /facilities/floors/{floor_id}`
- `GET / POST /facilities/rooms`, `GET / PATCH /facilities/rooms/{room_id}`, `POST /facilities/rooms/{room_id}/status`, `POST /facilities/rooms/{room_id}/link-academic-room`
- `GET /facilities/rooms/{room_id}/availability`, `GET /facilities/rooms/{room_id}/maintenance-impact`, `GET /facilities/academic-rooms/unlinked`
- `GET / POST /facilities/assets`, `PATCH /facilities/assets/{asset_id}`
- `GET / POST /facilities/maintenance/requests`, `GET /facilities/maintenance/requests/{request_id}`, `POST /facilities/maintenance/requests/{request_id}/transition`, `GET /facilities/maintenance/requests/{request_id}/history`, `GET /facilities/maintenance/assignees`
- `GET /facilities/reports/summary`, `GET /facilities/audit-events`

---
