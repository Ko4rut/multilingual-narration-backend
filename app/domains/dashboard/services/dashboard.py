from datetime import datetime, timedelta, timezone

from app.domains.dashboard.repositories.dashboard import (
    DashboardRepository,
)

from app.domains.dashboard.schemas.dashboard import (
    DashboardSummary,
    DashboardResponse,
    ListeningDurationTrend,
)


class DashboardService:
    def __init__(self, repository: DashboardRepository):
        self.repository = repository
        
    def get_dashboard(self, period: int) -> DashboardResponse:
        
        # Xác định thời điểm kết thúc
        end_time = datetime.now(timezone.utc)

        # Tạo khoảng thời gian cần thống kê
        time_range = timedelta(days=period)

        # Xác định thời điểm bắt đầu
        start_time = end_time - time_range

        # Lấy tổng số phiên nghe từ Repository
        total_listening_sessions = (
            self.repository.count_listening_sessions(
                start_time,
                end_time,
            )
        )
        
        summary = DashboardSummary(
            total_listening_sessions=total_listening_sessions,
            total_active_pois=0,
            completion_rate=0,
            average_listening_duration_sec=0,
        )
        
        # Dữ liệu biểu đồ tạm thời
        listening_duration_trend = ListeningDurationTrend(
            total_duration_sec=0,
            points=[],
        )

        # Tổng hợp Response
        response = DashboardResponse(
            summary=summary,
            listening_duration_trend=listening_duration_trend,
            popular_pois=[],
            listening_heatmap=[],
            hourly_listening_activity=[],
        )

        return response