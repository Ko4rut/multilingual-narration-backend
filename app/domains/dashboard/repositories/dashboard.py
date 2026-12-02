from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.domains.listening.models.listening_history import (
    ListeningHistory,
)

from datetime import datetime


class DashboardRepository:
    def __init__(self, session: Session):
        self.session = session

    def count_listening_sessions(
        self,
        start_time: datetime,
        end_time: datetime,
    ) -> int:
        # Tạo biểu thức đếm
        count_expression = func.count()
        # Select theo biểu thức đếm
        statement = select(count_expression)
        # Select từ bảng Listening History
        statement = statement.select_from(ListeningHistory)

        # Điều kiện bắt đầu khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at >= start_time
        )

        # Điều kiện kết thúc khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at < end_time
        )
        # Thực thi câu truy vấn
        result = self.session.scalar(statement)

        if result is None:
            return 0
        
        return result

    def count_completed_session(
        self,
        start_time: datetime,
        end_time: datetime
        ) -> int:
        count_expression = func.count()

        statement = select(count_expression)

        statement = statement.select_from(ListeningHistory)

        # Điều kiện bắt đầu khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at >= start_time
        )

        # Điều kiện kết thúc khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at < end_time
        )

        statement = statement.where(ListeningHistory.completed_at.is_not(None))

        result = self.session.scalar(statement)
        
        if result is None:
            return 0
        
        return result
    

    def get_average_listening_duration(
        self,
        start_time: datetime,
        end_time: datetime,
    ) -> float | None:

        #Tạo biểu thức tính trung bình
        avg_expression = func.avg(ListeningHistory.duration_sec)
        
        # Tạo câu lệnh SELECT
        statement = select(avg_expression)
        
        # Xác định bảng truy vấn
        statement = statement.select_from(ListeningHistory)
    
        # Điều kiện bắt đầu khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at >= start_time
        )

        # Điều kiện kết thúc khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at < end_time
        )

        # Thực thi truy vấn
        result = self.session.scalar(statement)

        if result is None:
            return None

        return float(result)
    
    def get_listening_duration_trend(
        self,
        start_time: datetime,
        end_time: datetime,
    ):

        # Chuyển thời gian sang múi giờ Việt Nam
        local_time_expression = func.timezone(
            "Asia/Ho_Chi_Minh",
            ListeningHistory.started_at,
        )

        # Lấy phần ngày từ thời gian
        date_expression = func.date(local_time_expression)

        # Tạo biểu thức tính tổng thời lượng nghe
        sum_expression = func.sum(ListeningHistory.duration_sec)

        # Tạo câu lệnh SELECT
        statement = select(
            date_expression,
            sum_expression,
        )

        # Xác định bảng truy vấn
        statement = statement.select_from(ListeningHistory)

        # Điều kiện bắt đầu khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at >= start_time
        )

        # Điều kiện kết thúc khoảng thời gian
        statement = statement.where(
            ListeningHistory.started_at < end_time
        )

        # Gom nhóm theo ngày
        statement = statement.group_by(date_expression)

        # Sắp xếp theo ngày tăng dần
        statement = statement.order_by(date_expression.asc())

        # Thực thi câu truy vấn
        result = self.session.execute(statement)

        # Lấy toàn bộ các dòng kết quả
        rows = result.all()

        return rows