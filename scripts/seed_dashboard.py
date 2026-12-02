"""Opt-in synthetic listening history for local dashboard demonstrations."""

import argparse
from datetime import datetime, timedelta, timezone
from random import Random
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import session_scope
from app.models import ListeningHistory, PoiContent, PointOfInterest


SEED_PREFIX = "seed-dashboard-"
SESSION_COUNT = 10_000
INSTALLATION_COUNT = 500
DEMO_TIMEZONE = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")
HOUR_WEIGHTS = [1, 1, 1, 1, 1, 2, 4, 8, 16, 24, 30, 32,
                22, 20, 28, 34, 30, 24, 16, 10, 6, 4, 2, 1]


def ensure_demo_database() -> None:
    settings = get_settings()

    if not settings.dashboard_seed_enabled:
        raise SystemExit("Dashboard seed is disabled. Enable only for a local demo database.")

    database_url = make_url(settings.database_url.get_secret_value())

    if database_url.get_backend_name() != "postgresql":
        raise SystemExit("Dashboard seed requires a local PostgreSQL database.")

    if database_url.host not in ("localhost", "127.0.0.1", "::1", "postgres"):
        raise SystemExit("Dashboard seed refuses non-local database hosts.")


def get_installation_ids() -> list[UUID]:
    installation_ids: list[UUID] = []

    for index in range(INSTALLATION_COUNT):
        name = f"mnr/dashboard-demo/installation/{index}"
        installation_id = uuid5(NAMESPACE_URL, name)
        installation_ids.append(installation_id)

    return installation_ids


def get_content_references(session: Session) -> list[tuple[str, str]]:
    # Tái sử dụng POI và nội dung đã tồn tại, không sửa trạng thái nghiệp vụ.
    statement = select(
        PointOfInterest.id,
        PoiContent.id,
        PoiContent.content_status,
    )
    statement = statement.select_from(PointOfInterest)
    statement = statement.join(
        PoiContent,
        PoiContent.poi_id == PointOfInterest.id,
    )
    statement = statement.order_by(
        PointOfInterest.id.asc(),
        PoiContent.content_version.desc(),
        PoiContent.id.asc(),
    )

    result = session.execute(statement)
    rows = result.all()

    # Mỗi POI có một nội dung; ưu tiên PUBLISHED, chấp nhận DRAFT cho demo.
    references: dict[str, str] = {}
    published_pois: set[str] = set()

    for row in rows:
        poi_id = row[0]
        content_id = row[1]
        status = row[2].upper()

        if status == "PUBLISHED" and poi_id not in published_pois:
            references[poi_id] = content_id
            published_pois.add(poi_id)
        elif status == "DRAFT" and poi_id not in references:
            references[poi_id] = content_id

    return list(references.items())


def build_demo_sessions(
    references: list[tuple[str, str]],
    now: datetime,
) -> list[ListeningHistory]:
    if not references:
        raise ValueError("No POI/content references. Initialize baseline data first.")

    random = Random(20261202)
    installation_ids = get_installation_ids()
    local_now = now.astimezone(DEMO_TIMEZONE)

    # Dùng 89 ngày đã kết thúc để mọi phiên nằm trong 90 ngày gần nhất.
    days = []
    day_weights = []

    for offset in range(1, 90):
        day = local_now.date() - timedelta(days=offset)
        days.append(day)

        weight = 1
        if day.weekday() >= 5:
            weight = 2

        day_weights.append(weight)

    poi_weights = []
    for index in range(len(references)):
        weight = len(references) - index
        poi_weights.append(weight)

    events: list[ListeningHistory] = []

    for index in range(SESSION_COUNT):
        day = random.choices(days, weights=day_weights, k=1)[0]
        hour = random.choices(range(24), weights=HOUR_WEIGHTS, k=1)[0]

        # Giới hạn phút để phiên dài tối đa 600 giây không vượt sang hôm sau.
        minute = random.randint(0, 49)
        second = random.randint(0, 59)

        local_start = datetime(
            day.year, day.month, day.day,
            hour, minute, second,
            tzinfo=DEMO_TIMEZONE,
        )
        started_at = local_start.astimezone(timezone.utc)

        reference = random.choices(references, weights=poi_weights, k=1)[0]
        poi_id, content_id = reference

        duration_sec = random.randint(30, 600)

        completed_at = None
        if random.random() < 0.78:
            completed_at = started_at + timedelta(seconds=duration_sec)

        trigger_type = random.choices(
            ["AUTO_LOCATION", "QR_CODE", "MANUAL"],
            weights=[50, 30, 20],
            k=1,
        )[0]

        installation_index = index % INSTALLATION_COUNT
        installation_id = installation_ids[installation_index]

        event = ListeningHistory(
            id=f"{SEED_PREFIX}{index + 1:06d}",
            installation_id=installation_id,
            poi_id=poi_id,
            poi_content_id=content_id,
            trigger_type=trigger_type,
            started_at=started_at,
            completed_at=completed_at,
            duration_sec=duration_sec,
            created_at=started_at + timedelta(seconds=duration_sec),
        )

        events.append(event)

    return events


def count_demo_sessions(session: Session) -> int:
    statement = select(func.count())
    statement = statement.select_from(ListeningHistory)
    statement = statement.where(ListeningHistory.id.startswith(SEED_PREFIX))
    statement = statement.where(
        ListeningHistory.installation_id.in_(get_installation_ids())
    )

    result = session.scalar(statement)

    if result is None:
        return 0

    return result


def clean_demo_sessions(session: Session) -> int:
    # Chỉ xóa ID demo có installation UUID thuộc namespace demo.
    # ID prefix này không thể được tạo qua Listening API thông thường.
    statement = delete(ListeningHistory)
    statement = statement.where(ListeningHistory.id.startswith(SEED_PREFIX))
    statement = statement.where(
        ListeningHistory.installation_id.in_(get_installation_ids())
    )

    result = session.execute(statement)

    return result.rowcount


def run_seed(reset: bool = False, clean: bool = False) -> None:
    ensure_demo_database()

    with session_scope() as session:
        # Chặn hai tiến trình seed/clean chạy đồng thời trên cùng database.
        session.execute(select(func.pg_advisory_xact_lock(73620819)))

        if clean:
            removed = clean_demo_sessions(session)
            print(f"Removed {removed} dashboard demo sessions.")
            return

        existing_count = count_demo_sessions(session)

        if existing_count > 0 and not reset:
            print(f"Dashboard demo already contains {existing_count} sessions. Use --reset to refresh.")
            return

        references = get_content_references(session)
        now = datetime.now(timezone.utc)
        events = build_demo_sessions(references, now)

        if reset:
            removed = clean_demo_sessions(session)
            print(f"Replacing {removed} dashboard demo sessions.")

        session.add_all(events)

    print(f"Created {len(events)} synthetic dashboard sessions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed local dashboard demo history")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--reset", action="store_true", help="Replace demo sessions")
    modes.add_argument("--clean", action="store_true", help="Remove only demo sessions")
    args = parser.parse_args()

    run_seed(reset=args.reset, clean=args.clean)
