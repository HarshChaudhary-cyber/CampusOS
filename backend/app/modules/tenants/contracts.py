from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TenantSummary(BaseModel):
    """Public tenant contract exposed across internal modules."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    country_code: str
    status: str


class TenantProfileSummary(BaseModel):
    """Tenant-scoped institutional profile DTO."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    display_name: str
    default_timezone: str
    academic_year_start_month: int


class TenantSettingItem(BaseModel):
    """Tenant-scoped configuration setting DTO."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    profile_id: UUID
    setting_key: str
    setting_value: str
    is_sensitive: bool
    updated_at: datetime


class TenantSettingUpsert(BaseModel):
    """Validated write payload for a tenant setting (`extra='forbid'` blocks mass assignment)."""

    model_config = ConfigDict(extra="forbid")

    setting_value: str = Field(min_length=1, max_length=1000)
    is_sensitive: bool = False
