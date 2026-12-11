"""Weekly owner selection rotates older builds into the existing bounded reserve."""

import uuid
from datetime import datetime, timedelta

from tce.editorial import selector
from tce.settings import settings
from tests.unit.test_editorial_coverage_status import WEEK, add_moments, add_source


async def test_weekly_owner_reserve_rotates_older_projects_without_displacing_this_weeks_calls(
    editorial_session, monkeypatch
):
    db, ws = editorial_session, uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    current = await add_source(db, ws, occurred_at=datetime(2026, 9, 8, 12))
    current_moments = await add_moments(db, ws, current, 2)
    for day in range(34):
        call = await add_source(db, ws, occurred_at=datetime(2026, 9, 1) - timedelta(hours=day))
        await add_moments(db, ws, call, 1)
    for i in range(16):
        source = await add_source(db, ws, occurred_at=datetime(2026, 7, 1) + timedelta(days=i),
                                  kind="github_commit_group")
        source.meta = {"repo": f"test/project{i}"}
        await add_moments(db, ws, source, 1)

    def build_projects(plan):
        return {p.source.meta["repo"] for p in plan.moments
                if p.source.source_kind == "github_commit_group"}

    week = await selector.collect_pool(db, ws, WEEK)
    assert {p.id for p in week.moments if p.in_week} == {str(m.id) for m in current_moments}
    assert week.reserve_included == selector.RESERVE_POOL_LIMIT
    assert len(build_projects(week)) == 8
    again = await selector.collect_pool(db, ws, WEEK)
    assert [p.id for p in week.moments] == [p.id for p in again.moments]
    following = await selector.collect_pool(db, ws, WEEK + timedelta(days=7))
    assert build_projects(week).isdisjoint(build_projects(following))
    scoped = await selector.collect_pool(db, ws, WEEK, [current.id])
    assert scoped.reserve_included == 0
    monkeypatch.setattr(settings, "owner_workspace_ids", str(uuid.uuid4()))
    ordinary = await selector.collect_pool(db, ws, WEEK)
    assert not build_projects(ordinary)
