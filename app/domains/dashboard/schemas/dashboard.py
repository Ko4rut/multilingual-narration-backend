
from pydantic import BaseModel


# 1. Tổng quan 4 chỉ số Dashboard
class DashboardSummary(BaseModel):
    total_listening_sessions: int
    total_active_pois: int
    completion_rate: float | None
    average_listening_duration_sec: float | None


# 2. Thời lượng nghe theo từng ngày
class ListeningDurationPoint(BaseModel):
    date: str
    duration_sec: int


# 2. Biểu đồ xu hướng thời lượng nghe
class ListeningDurationTrend(BaseModel):
    total_duration_sec: int
    points: list[ListeningDurationPoint]


# 3. Thống kê các POI phổ biến
class PopularPoi(BaseModel):
    poi_id: str
    poi_name: str
    total_plays: int


# 4. Thống kê lượt nghe theo thứ và giờ
class ListeningHeatmapCell(BaseModel):
    day_of_week: int
    hour: int
    total_plays: int


# 5. Thống kê lượt nghe theo giờ
class HourlyListeningActivity(BaseModel):
    hour: int
    total_plays: int


# Tổng hợp toàn bộ dữ liệu Dashboard
class DashboardResponse(BaseModel):
    summary: DashboardSummary
    listening_duration_trend: ListeningDurationTrend
    popular_pois: list[PopularPoi]
    listening_heatmap: list[ListeningHeatmapCell]
    hourly_listening_activity: list[HourlyListeningActivity]
