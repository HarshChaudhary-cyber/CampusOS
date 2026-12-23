import uuid

from sqlalchemy import String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class Tenant(Base, TimestampMixin):
    """
    Minimal foundational university tenant registry (`tenants` table).

    Note: Business modules, RLS policies, and `campusos_app` role enforcement will
    attach to this foundational tenant table in dedicated subsequent milestones.
    """

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="IN")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="provisioning")
