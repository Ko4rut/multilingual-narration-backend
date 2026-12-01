from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.domains.poi.routers import get_public_point_of_interest_service
from app.domains.poi.services import PublicPointOfInterestService
from app.main import create_app


class PoiRepositoryStub:
    def get_all(self, *, offset, limit, poi_status, sort_by):
        return [self.poi][offset:offset + limit]

    def get_by_id(self, poi_id, *, active_only=False, for_update=False):
        return self.poi if poi_id == self.poi.id else None

    def get_count(self, *, poi_status=None, **filters):
        return 1

    poi = SimpleNamespace(
        id="poi-010126-00000001", region_id="region-0001", poi_name="Museum", poi_image_url="https://assets.example/museum.webp",
        image_checksum_sha256=None, poi_qr_code="museum",
        latitude="10.000000", longitude="106.000000",
        trigger_radius_meter="50.00", poi_location="City", poi_status="ACTIVE",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        last_updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        created_by=123,
    )


class MappingRepositoryStub:
    def get_category_ids_by_poi_ids(self, poi_ids):
        return {poi_id: ["cat-museum", "cat-history"] for poi_id in poi_ids}


class CategoryRepositoryStub:
    categories = [
        SimpleNamespace(id="cat-history", category_name="Historical", category_code="historical"),
        SimpleNamespace(id="cat-museum", category_name="Museum", category_code="museum"),
    ]

    def get_by_ids(self, category_ids):
        return [category for category in self.categories if category.id in category_ids]


@pytest.fixture
def client():
    application = create_app()
    application.dependency_overrides[get_public_point_of_interest_service] = (
        lambda: PublicPointOfInterestService(
            PoiRepositoryStub(), MappingRepositoryStub(), CategoryRepositoryStub()
        )
    )
    with TestClient(application) as client:
        yield client


def test_health_without_database(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_poi_response_and_pagination(client):
    response = client.get("/api/v1/pois")
    assert response.status_code == 200
    body = response.json()
    assert body["items"][0]["poi_name"] == "Museum"
    assert body["total"] == 1
    assert body["offset"] == 0
    assert body["limit"] == 20
    assert "created_by" not in body["items"][0]
    assert [category["category_name"] for category in body["items"][0]["categories"]] == [
        "Museum", "Historical"
    ]
    assert client.get("/api/v1/pois?offset=1").json()["items"] == []
    assert client.get("/api/v1/pois/poi-010126-00000001").json() == body["items"][0]


def test_missing_poi_maps_domain_error_to_404(client):
    response = client.get("/api/v1/pois/poi-010126-00000002")
    assert response.status_code == 404
    assert response.json() == {"detail": "POI not found"}


@pytest.mark.parametrize("path", ["?offset=-1", "?limit=0", "?limit=101", "/" + "x" * 51])
def test_invalid_parameters(client, path):
    assert client.get("/api/v1/pois" + path).status_code == 422
