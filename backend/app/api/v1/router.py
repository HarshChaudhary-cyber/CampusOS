from fastapi import APIRouter

from app.api.v1.academics import router as academics_router
from app.api.v1.access import router as access_router
from app.api.v1.admissions import router as admissions_router
from app.api.v1.attendance import router as attendance_router
from app.api.v1.auth import router as auth_router
from app.api.v1.comms_workflows import router as comms_workflows_router
from app.api.v1.examinations import router as examinations_router
from app.api.v1.facilities import router as facilities_router
from app.api.v1.finance import router as finance_router
from app.api.v1.health import router as health_router
from app.api.v1.hr import router as hr_router
from app.api.v1.placement import router as placement_router
from app.api.v1.research import router as research_router
from app.api.v1.sis import router as sis_router
from app.api.v1.student_services import router as student_services_router
from app.api.v1.tenants import router as tenants_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(academics_router)
api_v1_router.include_router(access_router)
api_v1_router.include_router(admissions_router)
api_v1_router.include_router(attendance_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(comms_workflows_router)
api_v1_router.include_router(examinations_router)
api_v1_router.include_router(facilities_router)
api_v1_router.include_router(finance_router)
api_v1_router.include_router(health_router)
api_v1_router.include_router(hr_router)
api_v1_router.include_router(placement_router)
api_v1_router.include_router(research_router)
api_v1_router.include_router(sis_router)
api_v1_router.include_router(student_services_router)
api_v1_router.include_router(tenants_router)
