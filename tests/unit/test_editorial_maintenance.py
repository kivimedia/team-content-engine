"""Scheduled owner review is distinct from button requests and safe on retries."""
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest


def test_live_schedule_drives_review_and_docs():
    script = Path("scripts/tce-schedule-tick.sh").read_text(encoding="utf8")
    assert "tce.editorial.maintenance" in script
    assert script.index("/home/ziv/state/tce/disabled") < script.index("tce.editorial.maintenance")
    assert 'flock -n "$STATE/editorial-maintenance.lock"' in script


@pytest.fixture
def calls(monkeypatch):
    from tce.editorial import maintenance
    ws = uuid.uuid4()
    monkeypatch.setattr(maintenance.news_rules, "owner_policy", lambda key: key == ws)
    review = AsyncMock(return_value={"inspected": 42, "started": 2})
    sync = AsyncMock(return_value=[{"status": "synced"}, {"status": "conflict"}])
    monkeypatch.setattr(maintenance, "_review", review)
    monkeypatch.setattr(maintenance, "_sync", sync)
    return maintenance, ws, review, sync


async def test_review_once_per_hour_sync_every_tick(calls, tmp_path):
    mod, ws, review, sync = calls
    now = datetime(2026, 12, 13, 9, 5, tzinfo=UTC)
    for minutes in (0, 5, 5, 40, 60, 75, 215):
        result = await mod.tick(None, ws, tmp_path, now=now + timedelta(minutes=minutes))
        assert result["docs"] == {"synced": 1, "conflict": 1}
    assert review.await_count == 3
    assert sync.await_count == 7


async def test_read_only_preview_and_non_owner(calls, tmp_path):
    mod, ws, review, sync = calls
    await mod.tick(None, uuid.uuid4(), tmp_path)
    review.assert_not_called()
    sync.assert_not_called()
    await mod.tick(None, ws, tmp_path, preview=True)
    assert review.await_args.kwargs["preview"] and sync.await_args.kwargs["dry_run"]
    assert not list(tmp_path.iterdir())


async def test_recover_isolated_failures(calls, tmp_path):
    mod, ws, review, sync = calls
    at = datetime(2026, 12, 13, 9, tzinfo=UTC)
    review.side_effect = [RuntimeError("private"), {"inspected": 3, "started": 1}]
    sync.side_effect = [[], RuntimeError("private"), []]
    first = await mod.tick(None, ws, tmp_path, now=at)
    second = await mod.tick(None, ws, tmp_path, now=at + timedelta(minutes=5))
    await mod.tick(None, ws, tmp_path, now=at + timedelta(minutes=10))
    assert first["review_error"] == second["docs_error"] == "RuntimeError"
    assert "private" not in str(first) + str(second)
    assert review.await_count == 2 and sync.await_count == 3
