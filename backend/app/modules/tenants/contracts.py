from uuid import UUID

from pydantic import BaseModel, ConfigDict


class TenantSummary(BaseModel):
    """Public tenant contract exposed across modules."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    country_code: str
    status: str
