"""HTTP contract tests for Group 3 public and administrative package routes."""

from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.domains.identity.routers.dependencies import (
    get_authentication_service, get_current_identity,
)
from app.domains.offline.models.offline_package import OfflinePackageStatus
from app.domains.offline.routers.dependencies import get_offline_service
from app.domains.offline.schemas.offline_package import OfflinePackageAdminPage, OfflinePackagePublicPage, OfflinePackagePublicRead, OfflinePackageCategoryRead
from app.domains.offline.services.offline import (
    OfflinePackageNotFound, OfflinePackagePreparationError, OfflineRebuildPlan,
)
from app.domains.offline.utils.manifest_diff import ManifestChanges
from app.main import create_app


NOW = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)


def package(*, published=True):
    return SimpleNamespace(
        id="pack-1",
        category_id=None, region_id="region-1", language_id="lang-vi",
        package_key="region:HAN|lang:vi", package_name="Hà Nội (Tiếng Việt)",
        package_url="https://cdn.example.local/manifest/v1.json" if published else None,
        package_version=1, total_size=2048 if published else None, poi_count=3,
        package_checksum_sha256="a" * 64 if published else None,
        package_status=(
            OfflinePackageStatus.PUBLISHED if published else OfflinePackageStatus.BUILDING
        ),
        schema_version=1, created_at=NOW, last_updated_at=NOW,
        published_at=NOW if published else None,
    )


@pytest.fixture
def setup():
    app = create_app()
    service = MagicMock()
    service.list_published_packages.return_value = OfflinePackagePublicPage(
        items=[OfflinePackagePublicRead.model_validate(package()).model_copy(update={
            "region_name": "Hà Nội", "language_name": "Tiếng Việt",
            "included_categories": [OfflinePackageCategoryRead(id="cat-food", name="Food")],
        })], total=1, offset=0, limit=10,
    )
    service.get_published_package.return_value = package()
    service.list_admin_packages.return_value = OfflinePackageAdminPage(
        items=[package(published=False)], total=1, offset=0, limit=20,
    )
    service.get_admin_package.return_value = package(published=False)
    service.get_admin_package_items.return_value = []
    service.prepare_initial_package.return_value = (
        package(published=False),
        b'{"package_key":"region:HAN|lang:vi","items":[]}',
    )
    changes = ManifestChanges(
        added_poi_ids=(), removed_poi_ids=(), updated_poi_ids=(),
        assets_to_download=(), metadata_changed=False,
    )
    service.plan_rebuild.return_value = OfflineRebuildPlan(
        package_id="pack-1", expected_version=1, expected_checksum="a" * 64,
        manifest=None, changes=changes,
    )
    app.dependency_overrides[get_offline_service] = lambda: service
    identity = SimpleNamespace(manager_user=SimpleNamespace(id="admin-1"))
    auth = SimpleNamespace(has_permission=lambda *_args, **_kwargs: True)
    app.dependency_overrides[get_current_identity] = lambda: identity
    app.dependency_overrides[get_authentication_service] = lambda: auth
    with TestClient(app) as client:
        yield client, app, service, auth


def test_swagger_openapi_exposes_offline_paths(setup):
    client, _, _, _ = setup
    spec = client.get("/openapi.json").json()
    assert "/api/v1/offline/packages" in spec["paths"]
    assert "get" in spec["paths"]["/api/v1/offline/packages"]
    assert "/api/v1/offline/packages/{package_id}" in spec["paths"]
    assert "/api/v1/admin/offline/packages" in spec["paths"]
    assert "/api/v1/admin/offline/packages/{package_id}" in spec["paths"]
    assert "/api/v1/admin/offline/packages/{package_id}/items" in spec["paths"]
    assert "/api/v1/admin/offline/packages/prepare" not in spec["paths"]
    assert "/api/v1/offline/manifests/{package_id}/v{version}/{checksum}.json" in spec["paths"]
    preview = "/api/v1/admin/offline/packages/{package_id}/rebuild/preview"
    assert "post" in spec["paths"][preview]
    assert "/api/v1/admin/offline/packages/{package_id}/publish" not in spec


def test_public_package_listing_and_detail(setup):
    client, _, service, _ = setup
    response = client.get(
        "/api/v1/offline/packages?region_id=region-1&offset=0&limit=10"
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1
    assert response.json()["items"][0]["package_status"] == "PUBLISHED"
    assert response.json()["items"][0]["poi_count"] == 3
    assert response.json()["total"] == 1
    assert client.get("/api/v1/offline/packages/pack-1").status_code == 200
    service.list_published_packages.assert_called_once_with(
        region_id="region-1", language_id=None, category_id=None,
        offset=0, limit=10,
    )


@pytest.mark.parametrize("query", ("?offset=-1", "?limit=0", "?limit=101", "?region_id="))
def test_public_package_validation(setup, query):
    client, _, _, _ = setup
    assert client.get("/api/v1/offline/packages" + query).status_code == 422


def test_public_detail_hides_unpublished_or_missing_package(setup):
    client, _, service, _ = setup
    service.get_published_package.side_effect = OfflinePackageNotFound(
        "Offline package not found"
    )
    response = client.get("/api/v1/offline/packages/pack-1")
    assert response.status_code == 404
    assert response.json() == {"detail": "Offline package not found"}


def test_admin_package_list_and_items(setup):
    client, _, _, _ = setup
    listed = client.get("/api/v1/admin/offline/packages")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["package_status"] == "BUILDING"
    assert listed.json()["total"] == 1
    assert client.get("/api/v1/admin/offline/packages/pack-1").status_code == 200
    assert client.get("/api/v1/admin/offline/packages/pack-1/items").json() == []


def test_no_manual_prepare_endpoint(setup):
    client, _, _, _ = setup
    assert client.post(
        "/api/v1/admin/offline/packages/prepare",
        json={"region_id": "region-1", "language_id": "lang-vi"},
    ).status_code == 405  # GET /{package_id} exists, but POST is not permitted.


def test_download_published_manifest_is_guarded_by_release_index(setup, tmp_path):
    import json

    from app.domains.offline.storage.manifest import FileSystemManifestStorage

    client, _, service, _ = setup
    data = (
        json.dumps({
            "schema_version": 1, "package_key": "region:HAN|lang:vi",
            "package_version": 1, "region_code": "HAN", "language_code": "vi",
            "category_code": None, "items": [], "generated_at": "2026-11-06T12:00:00Z",
        }) + "\n"
    ).encode()
    storage = FileSystemManifestStorage(tmp_path)
    released = storage.save_published("pack-1", 1, data)
    service.manifest_storage = storage
    service.packages.get_by_id.return_value = package()
    service.session.get.return_value = SimpleNamespace(manifest_sha256=released.sha256)
    url = f"/api/v1/offline/manifests/pack-1/v1/{released.sha256}.json"
    response = client.get(url)
    assert response.status_code == 200
    assert response.content == data
    service.session.get.return_value = None
    assert client.get(url).status_code == 404


def test_rebuild_preview_does_not_publish(setup):
    client, _, service, _ = setup
    response = client.post(
        "/api/v1/admin/offline/packages/pack-1/rebuild/preview",
        json={"published_manifest": '{"sample":"data"}'},
    )
    assert response.status_code == 200, response.text
    assert response.json()["needs_rebuild"] is False
    assert response.json()["proposed_manifest"] is None
    assert service.publish_verified_rebuild.call_count == 0
    service.plan_rebuild.assert_called_once_with(
        package_id="pack-1", published_manifest=b'{"sample":"data"}',
    )


def test_admin_permission_denied(setup):
    client, app, _, _ = setup
    app.dependency_overrides[get_authentication_service] = lambda: SimpleNamespace(
        has_permission=lambda *_args, **_kwargs: False,
    )
    denied = client.get("/api/v1/admin/offline/packages")
    assert denied.status_code == 403
    # Public endpoints remain accessible regardless of admin permission.
    assert client.get("/api/v1/offline/packages").status_code == 200


def test_admin_category_filter_is_forwarded(setup):
    client, _, service, _ = setup
    response = client.get("/api/v1/admin/offline/packages?category_id=cat-food&offset=0&limit=10")
    assert response.status_code == 200
    assert response.json()["items"][0]["included_category_ids"] == []
    service.list_admin_packages.assert_called_once_with(offset=0, limit=10, category_id="cat-food")
    assert client.get("/api/v1/admin/offline/packages?category_id=").status_code == 422


def test_public_membership_filter_and_metadata(setup):
    client, _, service, _ = setup
    response = client.get("/api/v1/offline/packages?category_id=cat-food")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["region_name"] == "Hà Nội"
    assert item["language_name"] == "Tiếng Việt"
    assert item["included_categories"] == [{"id": "cat-food", "name": "Food"}]
    service.list_published_packages.assert_called_once_with(
        region_id=None, language_id=None, category_id="cat-food", offset=0, limit=20,
    )
