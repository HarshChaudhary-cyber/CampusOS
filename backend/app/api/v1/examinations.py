from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.examinations.marks_results_service import ExaminationMarksResultsService
from app.modules.examinations.schemas import (
    AssessmentComponentUpsertRequest,
    BulkMarksUpsertRequest,
    CandidateEligibilityDecisionRequest,
    CandidateEvaluateRequest,
    ExamConflictCheckResponse,
    ExamCycleCreateRequest,
    ExamCycleItem,
    ExamCycleListResponse,
    ExamCycleStatus,
    ExamCycleTransitionRequest,
    ExamCycleUpdateRequest,
    ExaminationAuditListResponse,
    ExaminationCandidateItem,
    ExaminationCandidateListResponse,
    ExaminationCreateRequest,
    ExaminationItem,
    ExaminationListResponse,
    ExaminationMarkListResponse,
    ExaminationResultItem,
    ExaminationResultListResponse,
    ExaminationSeatingItem,
    ExaminationSeatingListResponse,
    ExaminationSummaryReportResponse,
    ExaminationTransitionRequest,
    ExaminationUpdateRequest,
    ExamSessionCreateRequest,
    ExamSessionItem,
    ExamSessionListResponse,
    ExamSessionUpdateRequest,
    ExamStatus,
    MarksVerifyRequest,
    ResultApproveRequest,
    ResultCalculateRequest,
    ResultCorrectRequest,
    ResultPublishRequest,
    SeatCancelRequest,
    SessionSeatingAssignRequest,
    SessionSeatingAutoAssignRequest,
    StudentPublishedResultListResponse,
)
from app.modules.examinations.service import ExaminationManagementService

router = APIRouter(prefix="/examinations", tags=["Examination Management"])

_DEP_CYCLE_VIEW = Depends(require_institutional_permission("exams.cycle.view", allow_subscope=True))
_DEP_CYCLE_MANAGE = Depends(
    require_institutional_permission("exams.cycle.manage", require_csrf=True)
)
_DEP_EXAM_VIEW = Depends(require_institutional_permission("exams.exam.view", allow_subscope=True))
_DEP_EXAM_TRANSITION = Depends(
    require_institutional_permission("exams.exam.view", allow_subscope=True, require_csrf=True)
)
_DEP_EXAM_MANAGE = Depends(
    require_institutional_permission("exams.exam.manage", allow_subscope=True, require_csrf=True)
)
_DEP_SCHEDULE_MANAGE = Depends(
    require_institutional_permission(
        "exams.schedule.manage", allow_subscope=True, require_csrf=True
    )
)
_DEP_CANDIDATE_VIEW = Depends(
    require_institutional_permission("exams.candidate.view", allow_subscope=True)
)
_DEP_ELIGIBILITY_EVAL = Depends(
    require_institutional_permission(
        "exams.eligibility.evaluate", allow_subscope=True, require_csrf=True
    )
)
_DEP_SEATING_MANAGE = Depends(
    require_institutional_permission("exams.seating.manage", allow_subscope=True, require_csrf=True)
)
_DEP_MARKS_ENTER = Depends(
    require_institutional_permission("exams.marks.enter", allow_subscope=True, require_csrf=True)
)
_DEP_MARKS_VERIFY = Depends(
    require_institutional_permission("exams.marks.verify", allow_subscope=True, require_csrf=True)
)
_DEP_RESULTS_APPROVE = Depends(
    require_institutional_permission(
        "exams.results.approve", allow_subscope=True, require_csrf=True
    )
)
_DEP_RESULTS_PUBLISH = Depends(
    require_institutional_permission(
        "exams.results.publish", allow_subscope=True, require_csrf=True
    )
)
_DEP_RESULTS_CORRECT = Depends(
    require_institutional_permission(
        "exams.results.correct", allow_subscope=True, require_csrf=True
    )
)
_DEP_REPORTS_VIEW = Depends(
    require_institutional_permission("exams.reports.view", allow_subscope=True)
)
_DEP_SELF_VIEW = Depends(
    require_institutional_permission("exams.self.view", allow_subscope=True)
)


# ---------------------------------------------------------------------------
# Static-prefix Routes (defined before /{examination_id})
# ---------------------------------------------------------------------------


@router.get("/cycles", response_model=ExamCycleListResponse)
async def list_examination_cycles(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_CYCLE_VIEW],
    academic_term_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[ExamCycleStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExamCycleListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items, total = await service.list_cycles(
        tenant_ctx=authz.tenant_ctx,
        academic_term_id=academic_term_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return ExamCycleListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/cycles", response_model=ExamCycleItem, status_code=status.HTTP_201_CREATED)
async def create_examination_cycle(
    request: Request,
    payload: ExamCycleCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CYCLE_MANAGE],
) -> ExamCycleItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.create_cycle(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch("/cycles/{cycle_id}", response_model=ExamCycleItem)
async def update_examination_cycle(
    request: Request,
    cycle_id: UUID,
    payload: ExamCycleUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CYCLE_MANAGE],
) -> ExamCycleItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.update_cycle(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        payload=payload,
    )


@router.post("/cycles/{cycle_id}/transition", response_model=ExamCycleItem)
async def transition_examination_cycle(
    request: Request,
    cycle_id: UUID,
    payload: ExamCycleTransitionRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CYCLE_MANAGE],
) -> ExamCycleItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.transition_cycle(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        payload=payload,
    )


@router.get("/sessions", response_model=ExamSessionListResponse)
async def list_examination_sessions(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_VIEW],
    examination_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExamSessionListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items, total = await service.list_sessions(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        limit=limit,
        offset=offset,
    )
    return ExamSessionListResponse(items=items, total=total, limit=limit, offset=offset)


@router.patch("/sessions/{session_id}", response_model=ExamSessionItem)
async def update_examination_session(
    request: Request,
    session_id: UUID,
    payload: ExamSessionUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_SCHEDULE_MANAGE],
) -> ExamSessionItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.update_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
    )


@router.get("/sessions/{session_id}/seating", response_model=ExaminationSeatingListResponse)
async def list_session_seating(
    request: Request,
    session_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_CANDIDATE_VIEW],
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationSeatingListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items, total = await service.list_session_seating(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        limit=limit,
        offset=offset,
    )
    return ExaminationSeatingListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/sessions/{session_id}/seating", response_model=ExaminationSeatingListResponse)
async def assign_session_seating(
    request: Request,
    session_id: UUID,
    payload: SessionSeatingAssignRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_SEATING_MANAGE],
) -> ExaminationSeatingListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items = await service.assign_session_seating(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
    )
    return ExaminationSeatingListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )


@router.post(
    "/sessions/{session_id}/seating/auto-assign",
    response_model=ExaminationSeatingListResponse,
)
async def auto_assign_session_seating(
    request: Request,
    session_id: UUID,
    payload: SessionSeatingAutoAssignRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_SEATING_MANAGE],
) -> ExaminationSeatingListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items = await service.auto_assign_session_seating(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
    )
    return ExaminationSeatingListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )


@router.post("/seating/{seating_id}/cancel", response_model=ExaminationSeatingItem)
async def cancel_seating_assignment(
    request: Request,
    seating_id: UUID,
    payload: SeatCancelRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_SEATING_MANAGE],
) -> ExaminationSeatingItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.cancel_seating_assignment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        seating_id=seating_id,
        payload=payload,
    )


@router.post("/candidates/{candidate_id}/eligibility", response_model=ExaminationCandidateItem)
async def decide_candidate_eligibility(
    request: Request,
    candidate_id: UUID,
    payload: CandidateEligibilityDecisionRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ELIGIBILITY_EVAL],
) -> ExaminationCandidateItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.decide_candidate_eligibility(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        candidate_id=candidate_id,
        payload=payload,
    )


@router.post("/results/{result_id}/correct", response_model=ExaminationResultItem)
async def correct_published_result(
    request: Request,
    result_id: UUID,
    payload: ResultCorrectRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_RESULTS_CORRECT],
) -> ExaminationResultItem:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    return await service.correct_published_result(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        result_id=result_id,
        payload=payload,
    )


@router.get("/my/results", response_model=StudentPublishedResultListResponse)
async def list_my_published_results(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> StudentPublishedResultListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    return await service.list_student_published_results(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        limit=limit,
        offset=offset,
    )


@router.get("/reports/summary", response_model=ExaminationSummaryReportResponse)
async def get_examination_summary_reports(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORTS_VIEW],
    cycle_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationSummaryReportResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items, total = await service.get_examination_summaries(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        limit=limit,
        offset=offset,
    )
    return ExaminationSummaryReportResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/audit-events", response_model=ExaminationAuditListResponse)
async def list_examination_audit_events(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORTS_VIEW],
    cycle_id: Annotated[UUID | None, Query()] = None,
    examination_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationAuditListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items, total = await service.list_audit_events(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        examination_id=examination_id,
        limit=limit,
        offset=offset,
    )
    return ExaminationAuditListResponse(items=items, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# Examination Root & Sub-resource Routes
# ---------------------------------------------------------------------------


@router.get("", response_model=ExaminationListResponse)
async def list_examinations(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_VIEW],
    cycle_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    course_section_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[ExamStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items, total = await service.list_examinations(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        department_id=department_id,
        course_section_id=course_section_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return ExaminationListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("", response_model=ExaminationItem, status_code=status.HTTP_201_CREATED)
async def create_examination(
    request: Request,
    payload: ExaminationCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_MANAGE],
) -> ExaminationItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.create_examination(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get("/{examination_id}", response_model=ExaminationItem)
async def get_examination(
    request: Request,
    examination_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_VIEW],
) -> ExaminationItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.get_examination(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
    )


@router.patch("/{examination_id}", response_model=ExaminationItem)
async def update_examination(
    request: Request,
    examination_id: UUID,
    payload: ExaminationUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_MANAGE],
) -> ExaminationItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.update_examination(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )


@router.put("/{examination_id}/components", response_model=ExaminationItem)
async def replace_examination_components(
    request: Request,
    examination_id: UUID,
    payload: AssessmentComponentUpsertRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_MANAGE],
) -> ExaminationItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.replace_components(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )


@router.post("/{examination_id}/transition", response_model=ExaminationItem)
async def transition_examination(
    request: Request,
    examination_id: UUID,
    payload: ExaminationTransitionRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_TRANSITION],
) -> ExaminationItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.transition_examination(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )


@router.post(
    "/{examination_id}/sessions",
    response_model=ExamSessionItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_examination_session(
    request: Request,
    examination_id: UUID,
    payload: ExamSessionCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_SCHEDULE_MANAGE],
) -> ExamSessionItem:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.create_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )


@router.get("/{examination_id}/conflicts", response_model=ExamConflictCheckResponse)
async def check_examination_conflicts(
    request: Request,
    examination_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_VIEW],
) -> ExamConflictCheckResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    return await service.check_examination_conflicts(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
    )


@router.post(
    "/{examination_id}/candidates/evaluate",
    response_model=ExaminationCandidateListResponse,
)
async def evaluate_examination_candidates(
    request: Request,
    examination_id: UUID,
    payload: CandidateEvaluateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ELIGIBILITY_EVAL],
) -> ExaminationCandidateListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items = await service.evaluate_candidates(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )
    return ExaminationCandidateListResponse(
        items=items, total=len(items), limit=len(items) or 100, offset=0
    )


@router.get("/{examination_id}/candidates", response_model=ExaminationCandidateListResponse)
async def list_examination_candidates(
    request: Request,
    examination_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_CANDIDATE_VIEW],
    eligibility_status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationCandidateListResponse:
    service = ExaminationManagementService(get_db_manager_required(request))
    items, total = await service.list_candidates(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        eligibility_status=eligibility_status,
        limit=limit,
        offset=offset,
    )
    return ExaminationCandidateListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{examination_id}/marks", response_model=ExaminationMarkListResponse)
async def list_examination_marks(
    request: Request,
    examination_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_VIEW],
    candidate_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationMarkListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items, total = await service.list_marks(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        candidate_id=candidate_id,
        limit=limit,
        offset=offset,
    )
    return ExaminationMarkListResponse(items=items, total=total, limit=limit, offset=offset)


@router.put("/{examination_id}/marks", response_model=ExaminationMarkListResponse)
async def upsert_examination_marks(
    request: Request,
    examination_id: UUID,
    payload: BulkMarksUpsertRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_MARKS_ENTER],
) -> ExaminationMarkListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items = await service.upsert_marks(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )
    return ExaminationMarkListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )


@router.post("/{examination_id}/marks/verify", response_model=ExaminationMarkListResponse)
async def verify_examination_marks(
    request: Request,
    examination_id: UUID,
    payload: MarksVerifyRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_MARKS_VERIFY],
) -> ExaminationMarkListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items = await service.verify_marks(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )
    return ExaminationMarkListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )


@router.get("/{examination_id}/results", response_model=ExaminationResultListResponse)
async def list_examination_results(
    request: Request,
    examination_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_EXAM_VIEW],
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ExaminationResultListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items, total = await service.list_examination_results(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        limit=limit,
        offset=offset,
    )
    return ExaminationResultListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/{examination_id}/results/calculate", response_model=ExaminationResultListResponse)
async def calculate_examination_results(
    request: Request,
    examination_id: UUID,
    payload: ResultCalculateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_MARKS_VERIFY],
) -> ExaminationResultListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items = await service.calculate_results(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )
    return ExaminationResultListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )


@router.post("/{examination_id}/results/approve", response_model=ExaminationResultListResponse)
async def approve_examination_results(
    request: Request,
    examination_id: UUID,
    payload: ResultApproveRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_RESULTS_APPROVE],
) -> ExaminationResultListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items = await service.approve_results(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )
    return ExaminationResultListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )


@router.post("/{examination_id}/results/publish", response_model=ExaminationResultListResponse)
async def publish_examination_results(
    request: Request,
    examination_id: UUID,
    payload: ResultPublishRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_RESULTS_PUBLISH],
) -> ExaminationResultListResponse:
    service = ExaminationMarksResultsService(get_db_manager_required(request))
    items = await service.publish_results(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        examination_id=examination_id,
        payload=payload,
    )
    return ExaminationResultListResponse(
        items=items, total=len(items), limit=len(items) or 200, offset=0
    )
