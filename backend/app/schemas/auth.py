from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from .common import ApiModel, ISODate, LocalTime


class AuthConfig(ApiModel):
    mode: Literal["oidc", "dev"]
    issuer: str | None = None
    client_id: str | None = None
    audience: str | None = None


class DevLoginIn(ApiModel):
    email: str = Field(min_length=3, max_length=320)


class TokenOut(ApiModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserOut(ApiModel):
    id: uuid.UUID
    email: str
    name: str
    locale: Literal["id", "en"]
    is_active: bool
    created_at: ISODate
    last_login_at: ISODate | None = None


class RoleAssignmentOut(ApiModel):
    id: uuid.UUID
    role: Literal["owner", "area_manager", "store_manager", "hr_viewer", "analyst", "admin"]
    scope_type: Literal["org", "region", "store"]
    scope_id: uuid.UUID
    scope_name: str


class StoreSummary(ApiModel):
    id: uuid.UUID
    name: str
    code: str
    region_id: uuid.UUID | None = None
    timezone: str


class OrgSettingsOut(ApiModel):
    hr_individual_reports: bool
    default_timezone: str
    staff_roles: list[str]
    gemini_enabled: bool
    gemini_paid_tier: bool
    summary_local_time: LocalTime
    weekly_summary_day: int


class OrganizationOut(ApiModel):
    id: uuid.UUID
    name: str
    default_locale: Literal["id", "en"]
    settings: OrgSettingsOut


class MeOut(ApiModel):
    user: UserOut
    org: OrganizationOut | None
    assignments: list[RoleAssignmentOut]
    org_permissions: list[str]
    store_permissions: dict[uuid.UUID, list[str]]
    stores: list[StoreSummary]


class MePatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    locale: Literal["id", "en"] | None = None
