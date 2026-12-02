from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import seed_dashboard


def test_demo_sessions_are_valid_and_repeatable():
    now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    references = [("poi-a", "content-a"), ("poi-b", "content-b")]
    events = seed_dashboard.build_demo_sessions(references, now)
    repeated = seed_dashboard.build_demo_sessions(references, now)

    assert len(events) == 10_000
    assert len({event.id for event in events}) == 10_000
    assert len({event.installation_id for event in events}) == 500
    assert {event.trigger_type for event in events} == {
        "AUTO_LOCATION", "QR_CODE", "MANUAL",
    }
    completed = 0
    for event, other in zip(events, repeated):
        assert event.id.startswith(seed_dashboard.SEED_PREFIX)
        assert (event.poi_id, event.poi_content_id) in references
        assert now - timedelta(days=90) <= event.started_at < now
        assert event.started_at <= event.created_at <= now
        assert 30 <= event.duration_sec <= 600
        assert event.started_at == other.started_at
        assert event.installation_id == other.installation_id
        if event.completed_at is not None:
            completed += 1
            assert event.completed_at == event.started_at + timedelta(
                seconds=event.duration_sec
            )
    assert 0.70 <= completed / len(events) <= 0.85


def test_content_references_prefer_published():
    session = Mock()
    session.execute.return_value.all.return_value = [
        ("poi-a", "draft-a", "DRAFT"),
        ("poi-a", "published-a", "PUBLISHED"),
        ("poi-b", "draft-b", "DRAFT"),
        ("poi-c", "archived-c", "ARCHIVED"),
    ]

    references = seed_dashboard.get_content_references(session)

    assert references == [("poi-a", "published-a"), ("poi-b", "draft-b")]


def test_missing_references_are_rejected():
    with pytest.raises(ValueError, match="Initialize baseline"):
        seed_dashboard.build_demo_sessions([], datetime.now(timezone.utc))


def test_seed_requires_explicit_opt_in(monkeypatch):
    settings = SimpleNamespace(dashboard_seed_enabled=False)
    monkeypatch.setattr(seed_dashboard, "get_settings", lambda: settings)

    with pytest.raises(SystemExit, match="disabled"):
        seed_dashboard.ensure_demo_database()


def test_seed_rejects_remote_hosts(monkeypatch):
    database_url = Mock()
    database_url.get_secret_value.return_value = "postgresql://user@remote.example/demo"
    settings = SimpleNamespace(
        dashboard_seed_enabled=True,
        database_url=database_url,
    )
    monkeypatch.setattr(seed_dashboard, "get_settings", lambda: settings)

    with pytest.raises(SystemExit, match="non-local"):
        seed_dashboard.ensure_demo_database()
