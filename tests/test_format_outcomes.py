"""Weekly outcomes count published originals, native posts and dated observations separately."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from tce.editorial.format_outcomes import format_outcomes
from tce.hooks import studio_research
from tce.models.editorial import (
    PublicationReceipt,
    RecordingUpload,
    TopicCandidate,
    VideoPublication,
)
from tce.settings import settings

WEEK = date(2026, 12, 7)
START = datetime(2026, 12, 6, 22)  # Midnight on Monday in Israel.
END = START + timedelta(days=7)


@pytest.fixture
def owner(monkeypatch):
    ws = uuid4()
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(ws))
    monkeypatch.setattr(settings, "owner_workspace_ids", "")
    monkeypatch.setattr(studio_research, "stored", lambda ws: {})
    return ws


def topic(db, ws, **fields):
    cid = uuid4()
    db.add(
        TopicCandidate(
            id=cid,
            workspace_id=ws,
            week_start=START,
            moment_ids=[],
            title="One lesson",
            lesson="A useful lesson",
            audience="both",
            gates={},
            public_angle="Teach it",
            **fields,
        )
    )
    return cid


def video(db, ws, cid, platform, when, external, *, state="posted", **fields):
    upload = RecordingUpload(
        id=uuid4(),
        workspace_id=ws,
        candidate_id=cid,
        original_filename="clip.mp4",
        storage_path="clip.mp4",
        sha256=uuid4().hex * 2,
    )
    db.add(upload)
    db.add(
        VideoPublication(
            workspace_id=ws,
            upload_id=upload.id,
            platform=platform,
            posted_at=when,
            external_id=external,
            status=state,
            **fields,
        )
    )
    return upload.id


def receipt(db, ws, cid, platform, when, external, **fields):
    db.add(
        PublicationReceipt(
            workspace_id=ws,
            candidate_id=cid,
            platform=platform,
            published_at=when,
            external_post_id=external,
            **fields,
        )
    )


async def test_first_post_ever_dedups_uploads_receipts_and_platforms(editorial_session, owner):
    db = editorial_session
    first, older, unknown = (topic(db, owner) for _ in range(3))
    video(db, owner, first, "youtube", START, "one")
    receipt(
        db,
        owner,
        first,
        "youtube",
        START + timedelta(seconds=1),
        "one",
        outcome={"qualified_conversations": 0},
    )
    video(db, owner, first, "linkedin", START + timedelta(days=2), "two")
    receipt(db, owner, older, "facebook", START - timedelta(seconds=1), "old")
    video(db, owner, older, "instagram", START + timedelta(days=1), "cross")
    receipt(db, owner, unknown, "youtube", END - timedelta(seconds=1), "last")
    receipt(db, owner, topic(db, owner), "youtube", END, "next")
    await db.flush()
    result = await format_outcomes(
        db,
        owner,
        WEEK,
        {str(first): "short", str(older): "medium"},
        now=END,
    )
    assert (result["week_start"], result["week_end"]) == ("2026-12-07", "2026-12-14")
    assert (result["published_originals"], result["platform_posts"]) == (2, 4)
    formats = result["formats"]
    assert formats["short"]["published_originals"] == 1
    assert formats["short"]["platform_posts"] == 2
    assert formats["medium"]["published_originals"] == 0
    assert formats["medium"]["platform_posts"] == 1
    assert formats["unassigned"]["published_originals"] == 1
    assert formats["regular"]["platform_posts"] == 0
    linkedin, youtube = formats["short"]["platforms"]
    assert linkedin["metrics"] == []
    assert youtube["metrics"] == [
        {
            "metric": "qualified_conversations",
            "mean": 0,
            "samples": 1,
            "age_days": None,
            "organic": None,
        }
    ]


async def test_skip_unverified_schedules_future_tests_and_other_workspaces(
    editorial_session, owner
):
    db = editorial_session
    foreign = uuid4()
    cid = topic(db, owner, status="published")
    receipt(db, owner, cid, "youtube", None, "undated")
    receipt(db, owner, cid, "youtube", START + timedelta(days=2), "future")
    receipt(db, foreign, topic(db, foreign), "youtube", START, "other")
    video(db, owner, topic(db, owner, origin="technical_validation"), "youtube", START, "test")
    for state in ("posting", "failed", "scheduled"):
        video(db, owner, cid, "facebook", START, state, state=state)
    video(db, owner, cid, "instagram", START, "guessed", scheduled_for=START)
    video(db, owner, topic(db, owner), "linkedin", START, "unlinked")
    await db.flush()
    result = await format_outcomes(db, owner, WEEK, {str(cid): "short"}, now=START)
    assert result["platform_posts"] == result["published_originals"] == 1
    assert result["formats"]["unassigned"]["published_originals"] == 1
    assert await format_outcomes(db, foreign, WEEK, {}, now=START) == {"enabled": False}


async def test_studio_measurements_keep_age_platform_and_paid_status_separate(
    editorial_session,
    owner,
    monkeypatch,
):
    db = editorial_session
    numbers = (0, 100, None)
    assignments = {}
    observations = {}
    for i, views in enumerate(numbers):
        cid = topic(db, owner)
        assignments[str(cid)] = "medium"
        url = f"https://www.instagram.com/reel/abc12{i}"
        receipt(db, owner, cid, "instagram", START, str(i), url=url)
        if views is None:
            continue
        row = dict(
            platform="instagram",
            metric="views",
            value=views,
            candidate_id=str(cid),
            post_url=url,
            published_on="2026-12-06",
            observed_on="2026-12-07",
            organic=True,
        )
        observations[str(i)] = row
    observations["paid"] = {**row, "organic": False, "value": 900}
    observations["later"] = {**row, "observed_on": "2026-12-13", "value": 130}
    observations["wrong"] = {**row, "candidate_id": str(uuid4()), "value": 900}
    observations["future"] = {**row, "observed_on": "2027-01-03", "value": 700}
    monkeypatch.setattr(studio_research, "stored", lambda ws: {"outcomes": observations})
    await db.flush()
    result = await format_outcomes(db, owner, WEEK, assignments, now=END)
    [instagram] = result["formats"]["medium"]["platforms"]
    assert instagram["posts"] == 3
    assert {
        (m["age_days"], m["organic"], m["samples"], m["mean"]) for m in instagram["metrics"]
    } == {
        (1, True, 2, 50),
        (1, False, 1, 900),
        (7, True, 1, 130),
    }


async def test_summer_week_uses_israel_dst(editorial_session, owner):
    db = editorial_session
    start = datetime(2026, 6, 7, 21)
    cid = topic(db, owner)
    receipt(db, owner, cid, "facebook", start, "summer")
    await db.flush()
    result = await format_outcomes(
        db,
        owner,
        date(2026, 6, 8),
        {str(cid): "regular"},
        now=start.replace(tzinfo=UTC),
    )
    assert result["formats"]["regular"]["published_originals"] == 1
