from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domains.offline.models.offline_package import OfflinePackageStatus


class OfflinePackageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    category_id: str | None
    region_id: str
    language_id: str
    package_key: str
    package_name: str
    package_url: str | None
    package_version: int
    total_size: int | None
    package_checksum_sha256: str | None
    package_status: OfflinePackageStatus
    schema_version: int
    created_at: datetime
    last_updated_at: datetime
    published_at: datetime | None


class OfflinePackagePage(BaseModel):
    items: list[OfflinePackageRead]
    total: int
    offset: int
    limit: int


class OfflinePackageAdminRead(OfflinePackageRead):
    included_category_ids: list[str] = Field(default_factory=list)


class OfflinePackageAdminPage(OfflinePackagePage):
    items: list[OfflinePackageAdminRead]


class OfflinePackageCategoryRead(BaseModel):
    id: str
    name: str


class OfflinePackagePublicRead(OfflinePackageRead):
    poi_count: int = Field(default=0, ge=0)
    region_name: str | None = None
    language_name: str | None = None
    included_categories: list[OfflinePackageCategoryRead] = Field(default_factory=list)


class OfflinePackagePublicPage(OfflinePackagePage):
    items: list[OfflinePackagePublicRead]
