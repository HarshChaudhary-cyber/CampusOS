from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.tenancy import TenantContext
from app.modules.tenants.contracts import (
    TenantProfileSummary,
    TenantSettingItem,
    TenantSettingUpsert,
)
from app.modules.tenants.models import TenantProfile, TenantSetting


class TenantSettingsService:
    """
    Tenant-scoped persistence service operating inside a transaction-local RLS session.

    Every query explicitly filters by `tenant_ctx.tenant_id` in SQLAlchemy as application-layer
    defense-in-depth alongside PostgreSQL Row-Level Security.
    """

    def __init__(self, session: AsyncSession, tenant_ctx: TenantContext) -> None:
        self._session = session
        self._tenant_ctx = tenant_ctx

    async def get_or_create_profile(
        self,
        *,
        display_name: str = "Institutional Profile",
        default_timezone: str = "Asia/Kolkata",
        academic_year_start_month: int = 7,
    ) -> TenantProfileSummary:
        stmt = select(TenantProfile).where(TenantProfile.tenant_id == self._tenant_ctx.tenant_id)
        result = await self._session.execute(stmt)
        profile = result.scalar_one_or_none()
        if profile is None:
            profile = TenantProfile(
                tenant_id=self._tenant_ctx.tenant_id,
                display_name=display_name,
                default_timezone=default_timezone,
                academic_year_start_month=academic_year_start_month,
            )
            self._session.add(profile)
            await self._session.flush()
        return TenantProfileSummary.model_validate(profile)

    async def list_settings(self) -> list[TenantSettingItem]:
        stmt = (
            select(TenantSetting)
            .where(TenantSetting.tenant_id == self._tenant_ctx.tenant_id)
            .order_by(TenantSetting.setting_key.asc())
        )
        result = await self._session.execute(stmt)
        return [TenantSettingItem.model_validate(row) for row in result.scalars().all()]

    async def upsert_setting(
        self, setting_key: str, payload: TenantSettingUpsert
    ) -> TenantSettingItem:
        profile = await self.get_or_create_profile()
        stmt = select(TenantSetting).where(
            TenantSetting.tenant_id == self._tenant_ctx.tenant_id,
            TenantSetting.setting_key == setting_key,
        )
        result = await self._session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing is None:
            setting = TenantSetting(
                tenant_id=self._tenant_ctx.tenant_id,
                profile_id=profile.id,
                setting_key=setting_key,
                setting_value=payload.setting_value,
                is_sensitive=payload.is_sensitive,
            )
            self._session.add(setting)
            await self._session.flush()
            await self._session.refresh(setting)
            return TenantSettingItem.model_validate(setting)

        existing.setting_value = payload.setting_value
        existing.is_sensitive = payload.is_sensitive
        await self._session.flush()
        await self._session.refresh(existing)
        return TenantSettingItem.model_validate(existing)

    async def delete_setting(self, setting_key: str) -> None:
        stmt = (
            delete(TenantSetting)
            .where(
                TenantSetting.tenant_id == self._tenant_ctx.tenant_id,
                TenantSetting.setting_key == setting_key,
            )
            .returning(TenantSetting.id)
        )
        deleted_id = (await self._session.execute(stmt)).scalar_one_or_none()
        if deleted_id is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="SETTING_NOT_FOUND",
                title="Tenant Setting Not Found",
                detail="No setting with the requested key exists for the current tenant.",
            )
