import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import get_settings
from app.database.base import Base
from app.modules.academics.models import (  # noqa: F401 — register academic metadata
    AcademicRoom,
    AcademicTerm,
    AcademicYear,
    Course,
    CourseOffering,
    CourseRegistration,
    CourseSection,
    Program,
    ProgramCurriculum,
    Timetable,
    TimetableSession,
)
from app.modules.access.models import (  # noqa: F401 — register membership & RBAC metadata
    AuthzAuditEvent,
    Department,
    InstitutionalMembership,
    MembershipInvitation,
    MembershipRoleAssignment,
    Permission,
    PlatformRoleAssignment,
    Role,
    RolePermission,
)
from app.modules.admissions.models import (  # noqa: F401 — register admissions metadata
    AdmissionCycle,
    AdmissionCycleProgram,
    Applicant,
    Application,
    ApplicationStatusHistory,
)
from app.modules.attendance.models import (  # noqa: F401 — register attendance metadata
    AttendanceAuditEvent,
    AttendanceRecord,
    AttendanceSession,
)
from app.modules.auth.models import (  # noqa: F401 — register auth metadata
    AuthAuditEvent,
    User,
    UserCredential,
    UserSession,
)
from app.modules.comms_workflows.models import (  # noqa: F401 — register comms & workflows metadata
    CommsAnnouncement,
    CommsAnnouncementAudience,
    CommsAnnouncementRead,
    CommsNotification,
    CommsNotificationPreference,
    CommsWorkflowAuditEvent,
    CommsWorkflowCounter,
    WorkflowDefinition,
    WorkflowHistory,
    WorkflowInstance,
    WorkflowStep,
    WorkflowTask,
)
from app.modules.examinations.models import (  # noqa: F401 — register examination metadata
    Examination,
    ExaminationAssessmentComponent,
    ExaminationAuditEvent,
    ExaminationCandidate,
    ExaminationCycle,
    ExaminationMark,
    ExaminationResult,
    ExaminationSeating,
    ExaminationSession,
)
from app.modules.facilities.models import (  # noqa: F401 — register campus facilities metadata
    FacilityAsset,
    FacilityAuditEvent,
    FacilityBuilding,
    FacilityCampus,
    FacilityCounter,
    FacilityFloor,
    FacilityMaintenanceHistory,
    FacilityMaintenanceRequest,
    FacilityRoom,
)
from app.modules.finance.models import (  # noqa: F401 — register finance & fees metadata
    FeeCategory,
    FeeInvoice,
    FeeInvoiceAdjustment,
    FeeInvoiceItem,
    FeePayment,
    FeePaymentAllocation,
    FeeReceipt,
    FeeStructure,
    FinanceAuditEvent,
    FinanceCounter,
    FinancePolicy,
    StudentFeeAssignment,
)
from app.modules.hr.models import (  # noqa: F401 — register faculty & HR metadata
    Employee,
    EmployeeEmploymentHistory,
    FacultyProfile,
    HrAuditEvent,
    HrEmployeeNumberCounter,
)
from app.modules.research.models import (  # noqa: F401 — register research metadata
    ResearchAuditEvent,
    ResearchCounter,
    ResearchFundingAllocation,
    ResearchFundingAward,
    ResearchMilestone,
    ResearchProject,
    ResearchProjectStatusHistory,
    ResearchProposal,
    ResearchProposalReview,
    ResearchProposalVersion,
    ResearchPublication,
    ResearchPublicationAuthor,
    ResearchTeamMember,
)
from app.modules.sis.models import (  # noqa: F401 — register SIS metadata
    Student,
    StudentAcademicAssociation,
    StudentNumberCounter,
)
from app.modules.tenants.models import (  # noqa: F401 — register tenant metadata
    Tenant,
    TenantProfile,
    TenantSetting,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_migration_url() -> str:
    settings = get_settings()
    return settings.require_migration_url()


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode using configured migration URL."""
    url = _resolve_migration_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _resolve_migration_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
