"""Regression checks for fair hook trials and measured business outcomes."""

import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from tests.unit.test_publishing import app_client  # noqa: F401

from tce.hooks import library, studio_research as research, studio_outcomes


def pair(metric="bookings", topic="same", **changes):
    common = dict(
        candidate_id=topic,
        platform="youtube",
        published_on="2026-10-01",
        observed_on="2026-10-08",
        metric=metric,
        organic=True,
        upload_id=topic,
        body_signature="kept",
        attribution="TCE publication receipt",
    )
    a = dict(
        common,
        render_ref=topic + "-a",
        hook_id="word-behind",
        post_url="a" + topic,
        value=3,
        exposures=1000,
    )
    b = dict(
        common,
        render_ref=topic + "-b",
        hook_id="proof-pop",
        post_url="b" + topic,
        value=4,
        exposures=2000,
    )
    return a, {**b, **changes}


def test_normalize_business_metrics_and_keep_creator_time_separate():
    for platform in research.PLATFORMS:
        assert {"qualified_inquiries", "bookings", "creator_minutes"} <= research.PLATFORMS[
            platform
        ]
    for metric in ("qualified_inquiries", "bookings", "saves"):
        result = research.compare(pair(metric))[0]
        assert result["unit"] == "per 1,000 views"
        assert result["difference"] == -1
        assert result["winner"] == "word-behind"
    mins = research.compare(pair("creator_minutes", value=1.5))[0]
    assert mins["unit"] == "minutes" and mins["winner"] == "proof-pop"
    assert not research.compare(pair("qualified_inquiries", exposures=0))
    assert research.compare(pair("skip_rate"))[0]["winner"] == "word-behind"


def test_learning_uses_replicated_same_take_results_only(tmp_path, monkeypatch):
    from tce.hooks import hook_learning as learn

    ws = uuid.uuid4()
    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(learn, "owner_workspace_ids", lambda: {ws})

    def scores(rows):
        library.write_store(
            ws, {"studio_research": {"outcomes": {str(i): row for i, row in enumerate(rows)}}}
        )
        return learn.ranking(ws)

    rows = [r for i in range(3) for r in pair(topic=str(i))]
    assert not scores(rows[:4])
    assert not scores(rows[:2] * 5)
    assert not scores([{**r, "attribution": "creator-linked post"} for r in rows])
    assert not scores([{**r, "body_signature": r["render_ref"]} for r in rows])
    assert not scores([{**r, "upload_id": r["render_ref"]} for r in rows])
    assert not scores([{**r, "metric": "creator_minutes"} for r in rows])
    assert scores(rows)["word-behind"] > scores(rows)["proof-pop"]
    assert not learn.ranking(uuid.uuid4())


def test_pilot_groups_takes_and_ignores_unattributed():
    from tce.hooks import hook_learning as learn

    openings = [r for i in range(16) for r in pair(topic=str(i))]
    pilot = learn.pilot(openings, [], [])
    assert pilot["target"] == 12
    assert len(pilot["videos"]) == 12
    assert pilot["paired"] == 12
    assert pilot["measured"] == 0
    assert learn.pilot([{**r, "body_signature": None} for r in openings], [], [])["paired"] == 0
    pilot = learn.pilot(openings, openings[:2], list(pair(topic="0")))
    assert pilot["measured"] == 1


def test_published_snapshot_does_not_follow_a_later_render():
    upload = SimpleNamespace(
        id=uuid.uuid4(),
        candidate_id=uuid.uuid4(),
        packet_id=uuid.uuid4(),
        render_ref="later",
        edit_plan={
            "studio_revisions": {
                "old": {"state": "applied", "hook_id": "proof-pop", "body_signature": "same"},
                "later": {"state": "applied", "hook_id": "word-behind"},
            }
        },
    )
    pub = SimpleNamespace(
        id=uuid.uuid4(),
        status="scheduled",
        upload_id=upload.id,
        platform="youtube",
        url=None,
        posted_at=None,
        external_id="abcdefghijk",
    )
    studio_outcomes.pin(upload, pub, "old")
    assert studio_outcomes.published(upload, pub) is None
    pub.status = "posted"
    pub.posted_at = datetime(2026, 12, 1)
    pub.url = "https://youtube.com/shorts/abcdefghijk?tracking=1"
    post = studio_outcomes.published(upload, pub)
    assert post["hook_id"] == "proof-pop" and post["render_ref"] == "old"
    assert post["post_url"] == "https://youtu.be/abcdefghijk"
    pub.external_id = "changed"
    assert studio_outcomes.published(upload, pub) is None
    pub.external_id = "abcdefghijk"
    pub.id = uuid.uuid4()
    assert studio_outcomes.published(upload, pub) is None


async def test_scheduler_handoff_credits_the_original_only_when_permalink_arrives(
    app_client, monkeypatch, tmp_path
):
    from sqlalchemy import select
    from tce.api.routers import production as prod
    from tce.models.editorial import RecordingUpload, VideoPublication
    from tests.unit.test_publishing import seed

    _, sm, _, _ = app_client
    ws, uid = await seed(sm)
    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(research, "owner_workspace_ids", lambda: {ws})
    await prod.draft_posts(uid, ws)
    async with sm() as db:
        row = await db.get(RecordingUpload, uid)
        row.render_ref = "submitted"
        row.edited_path = "owner.mp4"
        opening = {"state": "applied", "hook_id": "proof-pop", "body_signature": "hash"}
        row.edit_plan = {**(row.edit_plan or {}), "studio_revisions": {"submitted": opening}}
        pub = (
            await db.scalars(
                select(VideoPublication).where(
                    VideoPublication.upload_id == uid, VideoPublication.platform == "youtube"
                )
            )
        ).one()
        pub.status = "posting"
        pid = pub.id
        await db.commit()

    async def fake_run(platform, argv):
        assert platform == "youtube"
        return 0, "Scheduled: db_id=11111111-2222 at=later"

    monkeypatch.setattr(prod, "run_platform", fake_run)
    await prod.publish_video(uid, ws, ["youtube"], datetime(2026, 10, 1))
    async with sm() as db:
        pub = await db.get(VideoPublication, pid)
        assert pub.status == "scheduled"
        row = await db.get(RecordingUpload, uid)
        assert studio_outcomes.published(row, pub) is None
        row.render_ref = "latest"
        row.edit_plan = {
            **row.edit_plan,
            "studio_revisions": {
                **row.edit_plan["studio_revisions"],
                "latest": {**opening, "hook_id": "word-behind"},
            },
        }
        pub.status = "posted"
        pub.posted_at = datetime(2026, 10, 1)
        assert studio_outcomes.published(row, pub) is None
        pub.url = "https://youtube.com/shorts/abcdefghijk"
        await db.commit()
    page = await studio_outcomes.page(sm, ws)
    post = page["posts"][0]
    assert post["render_ref"] == "submitted" and post["hook_id"] == "proof-pop"
    body = dict(
        upload_id=uid,
        render_ref="submitted",
        platform="youtube",
        post_url=post["post_url"],
        published_on="2026-10-01",
        observed_on="2026-10-08",
        metric="qualified_inquiries",
        value=2,
        exposures=1000,
        organic=True,
    )
    result = await studio_outcomes.add(sm, ws, body)
    assert result["attribution"] == "TCE publication receipt"
    for bad in (
        {"render_ref": "latest"},
        {"exposures": None},
        {"value": 1.2},
        {"published_on": "2026-10-02"},
    ):
        with pytest.raises(library.HookError):
            await studio_outcomes.add(sm, ws, {**body, **bad})
    assert not (await studio_outcomes.page(sm, uuid.uuid4()))["posts"]
