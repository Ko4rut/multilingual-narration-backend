from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.route.dependencies import get_session

from app.domains.dashboard.repositories.dashboard import (
    DashboardRepository,
)

from app.domains.dashboard.services.dashboard import (
    DashboardService,
)

from app.domains.dashboard.schemas.dashboard import (
    DashboardResponse,
)

from app.domains.identity.routers.dependencies import (
    require_listening_analytics_read,
)

from app.domains.identity.services.authentication import (
    AuthenticatedIdentity,
)

from app.domains.poi.repositories.point_of_interest import PoiRepository

dashboard_router = APIRouter(
    prefix="/admin/dashboard",
    tags=["Dashboard"],
)

def get_dashboard_service(
    session: Annotated[Session, Depends(get_session)],
) -> DashboardService:

    repository = DashboardRepository(session)
    poi_repository = PoiRepository(session)
    service = DashboardService(repository, poi_repository)

    return service

@dashboard_router.get(
    "",
    response_model=DashboardResponse,
    summary="Get dashboard statistics",
)
def get_dashboard(
    identity: Annotated[
        AuthenticatedIdentity,
        Depends(require_listening_analytics_read),
    ],
    service: Annotated[
        DashboardService,
        Depends(get_dashboard_service),
    ],
    period: Annotated[
        Literal["7", "30", "90"],
        Query(),
    ] = "30",
) -> DashboardResponse:

    period_days = int(period)

    response = service.get_dashboard(period_days)

    return response