"""Exercise real topic, decision, weekly lineup and format state together."""

import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from tce.editorial import lineup, video_formats as vf
from tce.models.editorial_workspace import TopicDecision
from tce.settings import settings
from tests.unit.test_editorial_lineup import add_candidate


def test_exact_target_and_partial_totals():
    assert vf.split_targets(50) == {"short": 30, "medium": 10, "regular": 10}
    for total in range(1, 51):
        assert sum(vf.split_targets(total).values()) == total


async def test_review_then_save_is_owner_only_atomic_and_preserves_source(editorial_session, monkeypatch):
    db, ws = editorial_session, uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    week = await lineup.current_lineup(db, ws)
    a = await add_candidate(db, ws, "Save the exact reply", lesson="Quote the sentence that proves a yes.")
    b = await add_candidate(db, ws, "Compare two different proposals", lesson="Test the price against the first scope.")
    await add_candidate(db, ws, "Archive this idea", status="withdrawn")
    await add_candidate(db, ws, "Past announcement", expires_at=datetime(2020, 1, 1))
    await add_candidate(db, uuid.uuid4(), "Foreign")
    await lineup.add_topic(db, ws, week, a)
    await db.commit()
    plan = await vf.draft(db, ws, week, 50)
    assert {r["title"]: r["format"] for r in plan["suggestions"]} == {a.title: "short", b.title: "medium"}
    assert vf.assignment(a) is None
    assert len(await lineup.list_items(db, ws, week.id)) == 1
    choices = {a.id: "regular", b.id: "medium"}
    with pytest.raises(lineup.LineupError, match="changed"):
        await vf.apply(db, ws, week, plan["revision"], 50, {**choices, uuid.uuid4(): "short"})
    assert vf.assignment(a) is None
    await vf.apply(db, ws, week, plan["revision"], 50, choices)
    await db.commit()
    assert vf.assignment(a) == "regular" and vf.assignment(b) == "medium"
    assert lineup.source_category(b) == "calls" and vf.assignment(b) == "medium"
    assert len(await lineup.list_items(db, ws, week.id)) == 2
    assert await lineup.videos_per_week(db, ws) == 50
    assert (await db.scalar(select(TopicDecision).where(TopicDecision.candidate_id == b.id))).decision == "this_week"
    reviewed = await vf.draft(db, ws, week, 50)
    assert all(r["saved"] for r in reviewed["suggestions"])
    await vf.apply(db, ws, week, reviewed["revision"], 50, {a.id: "short"})
    assert vf.assignment(a) == "short" and len(await lineup.list_items(db, ws, week.id)) == 2
    with pytest.raises(lineup.LineupError):
        await vf.apply(db, ws, week, plan["revision"], 50, choices)
    with pytest.raises(lineup.LineupError):
        await vf.draft(db, uuid.uuid4(), week, 50)
    with pytest.raises(lineup.LineupError):
        await lineup.set_videos_per_week(db, uuid.uuid4(), 50)
