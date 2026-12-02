from datetime import datetime, timedelta, timezone

from app.domains.dashboard.repositories.dashboard import (
    DashboardRepository,
)

from app.domains.dashboard.schemas.dashboard import (
    DashboardSummary,
    DashboardResponse,
    ListeningDurationTrend,
)

from app.domains.poi.repositories.point_of_interest import PoiRepository

class DashboardService:
    def __init__(self, repository: DashboardRepository, poi_repository: PoiRepository):
        self.repository = repository
        self.poi_repository = poi_repository
    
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
        
        total_active_pois = self.poi_repository.get_count(poi_status= "ACTIVE")
         
        # Lấy số phiên nghe đã hoàn thành
        completed_session = self.repository.count_completed_session(
            start_time,
            end_time,
        )

        # Tính tỉ lệ phiên nghe được hoàn thành
        completion_rate = 0.0

        if total_listening_sessions > 0:
            completion_rate = completed_session / total_listening_sessions
            completion_rate = completion_rate * 100
            completion_rate = round(completion_rate, 2)
          
        # Tính thời gian trung bình
        average_listening_duration_sec = self.repository.get_average_listening_duration(
            start_time,
            end_time
        )
        summary = DashboardSummary(
            total_listening_sessions=total_listening_sessions,
            total_active_pois=total_active_pois,
            completion_rate=completion_rate,
            average_listening_duration_sec=average_listening_duration_sec,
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