from datetime import date
from unittest.mock import Mock

from app.domains.dashboard.services.dashboard import DashboardService


def make_service():
    repository = Mock()
    repository.count_listening_sessions.return_value = 0
    repository.count_completed_session.return_value = 0
    repository.get_average_listening_duration.return_value = None
    repository.get_listening_duration_trend.return_value = []
    repository.get_popular_pois.return_value = []
    repository.get_listening_heatmap.return_value = []

    poi_repository = Mock()
    poi_repository.get_count.return_value = 0

    service = DashboardService(repository, poi_repository)

    return service, repository


def test_dashboard_popular_pois_and_hourly_totals():
    service, repository = make_service()
    repository.count_listening_sessions.return_value = 6
    repository.get_listening_duration_trend.return_value = [(date(2026, 12, 1), 120)]
    repository.get_popular_pois.return_value = [
        ("poi-1", "Museum", 4),
        ("poi-2", "Park", 2),
    ]
    repository.get_listening_heatmap.return_value = [
        (1, 8, 2),
        (2, 8, 3),
        (7, 23, 1),
    ]

    response = service.get_dashboard(30)

    assert [poi.poi_id for poi in response.popular_pois] == ["poi-1", "poi-2"]
    assert [poi.total_plays for poi in response.popular_pois] == [4, 2]
    assert response.listening_duration_trend.total_duration_sec == 120
    assert len(response.listening_heatmap) == 168
    assert len(response.hourly_listening_activity) == 24

    cells = {}
    for cell in response.listening_heatmap:
        cells[(cell.day_of_week, cell.hour)] = cell.total_plays

    assert cells[(1, 8)] == 2
    assert cells[(2, 8)] == 3
    assert cells[(7, 23)] == 1
    assert cells[(1, 0)] == 0
    assert response.hourly_listening_activity[8].total_plays == 5
    assert response.hourly_listening_activity[23].total_plays == 1
    assert response.hourly_listening_activity[0].total_plays == 0

    repository.get_listening_heatmap.assert_called_once()
    bounds = repository.count_listening_sessions.call_args.args
    repository.get_popular_pois.assert_called_once_with(*bounds)
    repository.get_listening_heatmap.assert_called_once_with(*bounds)


def test_dashboard_empty_period_has_zero_filled_charts():
    service, repository = make_service()

    response = service.get_dashboard(7)

    assert response.popular_pois == []
    assert len(response.listening_heatmap) == 168
    assert len(response.hourly_listening_activity) == 24
    assert all(cell.total_plays == 0 for cell in response.listening_heatmap)
    assert all(hour.total_plays == 0 for hour in response.hourly_listening_activity)
    assert response.listening_heatmap[0].day_of_week == 1
    assert response.listening_heatmap[-1].day_of_week == 7
    assert response.hourly_listening_activity[-1].hour == 23
