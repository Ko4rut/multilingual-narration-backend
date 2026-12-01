"""Persistence for logical offline packages; services own transactions."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.domains.offline.models.offline_package import OfflinePackage, OfflinePackageStatus
from app.domains.offline.models.offline_package_item import OfflinePackageItem
from app.domains.poi.models.poi_category_mapping import PoiCategoryMapping


class OfflinePackageRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, package_id: str, *, for_update: bool = False) -> OfflinePackage | None:
        statement = select(OfflinePackage).where(OfflinePackage.id == package_id)
        if for_update:
            statement = statement.with_for_update()
        return self.session.scalar(statement)

    def get_by_key(self, package_key: str, *, for_update: bool = False) -> OfflinePackage | None:
        statement = select(OfflinePackage).where(OfflinePackage.package_key == package_key)
        if for_update:
            statement = statement.with_for_update()
        return self.session.scalar(statement)

    def get_all(
        self, *, offset: int = 0, limit: int = 20,
        published_only: bool = False, region_id: str | None = None,
        language_id: str | None = None, category_id: str | None = None, included_category_id: str | None = None,
    ) -> list[OfflinePackage]:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid package pagination")
        filters = self._get_filters(
            published_only=published_only,
            region_id=region_id,
            language_id=language_id,
            category_id=category_id, included_category_id=included_category_id,
        )
        return list(self.session.scalars(
            select(OfflinePackage).where(*filters)
                .order_by(OfflinePackage.package_key, OfflinePackage.id)
                .offset(offset).limit(limit)
        ))

    def get_count(
        self, *, published_only: bool = False,
        region_id: str | None = None, language_id: str | None = None,
        category_id: str | None = None, included_category_id: str | None = None,
    ) -> int:
        """Đếm package theo cùng bộ lọc của ``get_all``."""
        filters = self._get_filters(
            published_only=published_only,
            region_id=region_id,
            language_id=language_id,
            category_id=category_id, included_category_id=included_category_id,
        )
        return self.session.scalar(
            select(func.count()).select_from(OfflinePackage).where(*filters)
        )

    @staticmethod
    def _get_filters(
        *, published_only: bool, region_id: str | None,
        language_id: str | None, category_id: str | None,
        included_category_id: str | None = None,
    ) -> list[ColumnElement[bool]]:
        """Tạo bộ lọc dùng chung cho danh sách và tổng số package."""
        filters: list[ColumnElement[bool]] = []
        if published_only:
            filters.extend((
                OfflinePackage.package_status == OfflinePackageStatus.PUBLISHED,
                OfflinePackage.package_url.is_not(None),
                OfflinePackage.package_checksum_sha256.is_not(None),
            ))
        if region_id is not None:
            filters.append(OfflinePackage.region_id == region_id)
        if language_id is not None:
            filters.append(OfflinePackage.language_id == language_id)
        if category_id is not None:
            filters.append(OfflinePackage.category_id == category_id)
        if included_category_id is not None:
            filters.append(
                select(OfflinePackageItem.id)
                .join(PoiCategoryMapping, PoiCategoryMapping.poi_id == OfflinePackageItem.poi_id)
                .where(
                    OfflinePackageItem.package_id == OfflinePackage.id,
                    PoiCategoryMapping.poi_category_id == included_category_id,
                ).exists()
            )
        return filters

    def get_included_category_ids(self, package_ids: list[str]) -> dict[str, list[str]]:
        """Current POI categories of actual membership, deduplicated in one query."""
        result: dict[str, list[str]] = {package_id: [] for package_id in package_ids}
        if not package_ids:
            return result
        statement = (
            select(OfflinePackageItem.package_id, PoiCategoryMapping.poi_category_id)
            .join(PoiCategoryMapping, PoiCategoryMapping.poi_id == OfflinePackageItem.poi_id)
            .where(OfflinePackageItem.package_id.in_(package_ids))
            .distinct()
            .order_by(OfflinePackageItem.package_id, PoiCategoryMapping.poi_category_id)
        )
        for package_id, category_id in self.session.execute(statement):
            result[package_id].append(category_id)
        return result

    def get_poi_counts(self, package_ids: list[str]) -> dict[str, int]:
        """Đếm POI riêng biệt của nhiều package trong một truy vấn."""
        result = {package_id: 0 for package_id in package_ids}
        if not package_ids:
            return result
        statement = (
            select(
                OfflinePackageItem.package_id,
                func.count(func.distinct(OfflinePackageItem.poi_id)),
            )
            .where(OfflinePackageItem.package_id.in_(package_ids))
            .group_by(OfflinePackageItem.package_id)
        )
        for package_id, poi_count in self.session.execute(statement):
            result[package_id] = poi_count
        return result

    def add(self, package: OfflinePackage) -> None:
        self.session.add(package)
