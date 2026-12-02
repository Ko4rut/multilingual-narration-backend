from datetime import datetime, timedelta, timezone

from app.domains.dashboard.repositories.dashboard import (
    DashboardRepository,
)

from app.domains.dashboard.schemas.dashboard import (
    DashboardSummary,
    DashboardResponse,
    ListeningDurationPoint,
    ListeningDurationTrend,
    PopularPoi,
    ListeningHeatmapCell,
    HourlyListeningActivity,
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
        
        # Lấy dữ liệu thời lượng nghe theo từng ngày
        duration_rows = self.repository.get_listening_duration_trend(
            start_time,
            end_time,
        )
        
        # Khởi tạo danh sách các điểm trên biểu đồ
        points: list[ListeningDurationPoint] = []

        # Khởi tạo tổng thời lượng nghe
        total_duration_sec = 0
        
        # Duyệt từng dòng kết quả
        for row in duration_rows:

            listening_date = row[0]

            duration_sec = row[1]

            # Xử lý trường hợp SUM trả về None
            if duration_sec is None:
                duration_sec = 0

            # Cộng dồn tổng thời lượng nghe
            total_duration_sec = total_duration_sec + duration_sec

            # Tạo một điểm dữ liệu trên biểu đồ
            point = ListeningDurationPoint(
                date=listening_date.isoformat(),
                duration_sec=duration_sec,
            )

            # Thêm điểm dữ liệu vào danh sách
            points.append(point)

        # Tổng hợp dữ liệu biểu đồ
        listening_duration_trend = ListeningDurationTrend(
            total_duration_sec=total_duration_sec,
            points=points,
        )

        # Lấy danh sách POI có nhiều lượt nghe nhất
        popular_rows = self.repository.get_popular_pois(
            start_time,
            end_time,
        )

        popular_pois: list[PopularPoi] = []

        for row in popular_rows:
            poi_id = row[0]
            poi_name = row[1]
            total_plays = row[2]

            popular_poi = PopularPoi(
                poi_id=poi_id,
                poi_name=poi_name,
                total_plays=total_plays,
            )

            popular_pois.append(popular_poi)

        # Lấy số lượt nghe theo thứ và giờ
        heatmap_rows = self.repository.get_listening_heatmap(
            start_time,
            end_time,
        )

        # Lưu số lượt nghe theo từng cặp (thứ, giờ)
        heatmap_counts: dict[tuple[int, int], int] = {}

        for row in heatmap_rows:
            day_of_week = int(row[0])
            hour = int(row[1])
            total_plays = row[2]

            heatmap_counts[(day_of_week, hour)] = total_plays

        listening_heatmap: list[ListeningHeatmapCell] = []

        # Khởi tạo 24 giờ để cộng dồn lượt nghe từ Heatmap
        hourly_counts: list[int] = [0] * 24

        # Tạo đủ 7 thứ và 24 giờ, kể cả khi không có lượt nghe
        for day_of_week in range(1, 8):
            for hour in range(24):
                total_plays = heatmap_counts.get((day_of_week, hour), 0)

                cell = ListeningHeatmapCell(
                    day_of_week=day_of_week,
                    hour=hour,
                    total_plays=total_plays,
                )

                listening_heatmap.append(cell)

                # Cộng lượt nghe cùng giờ từ các thứ khác nhau
                hourly_counts[hour] = hourly_counts[hour] + total_plays

        # Tạo dữ liệu biểu đồ theo giờ từ kết quả Heatmap
        hourly_listening_activity: list[HourlyListeningActivity] = []

        for hour in range(24):
            activity = HourlyListeningActivity(
                hour=hour,
                total_plays=hourly_counts[hour],
            )

            hourly_listening_activity.append(activity)

        # Tổng hợp Response
        response = DashboardResponse(
            summary=summary,
            listening_duration_trend=listening_duration_trend,
            popular_pois=popular_pois,
            listening_heatmap=listening_heatmap,
            hourly_listening_activity=hourly_listening_activity,
        )

        return response
