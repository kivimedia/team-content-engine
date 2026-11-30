from datetime import date, timedelta
import uuid

import pytest

from tce.hooks import library, studio_research as research
from tce.settings import settings


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return uuid.uuid4()


@pytest.mark.asyncio
async def test_sources_survive_other_hook_saves_and_expire(ws):
    today = date.today()
    item = {
        "kind": "trend",
        "platform": "instagram",
        "title": "A real question",
        "url": "https://www.instagram.com/reel/abc123/?tracking=private",
        "region": "US",
        "observation": "A viewer asked for a demo.",
        "observed_on": str(today),
        "expires_on": str(today + timedelta(days=7)),
    }
    first = await research.import_signal(ws, item)
    again = await research.import_signal(ws, item)
    assert first["id"] == again["id"] and "tracking" not in first["url"]
    await library.toggle_favorite(ws, "big-number", True)
    assert research.selected_signals(ws, [first["id"]])[0]["title"] == item["title"]
    assert first["id"] not in {s["id"] for s in research.signals(uuid.uuid4())}
    expired = await research.import_signal(
        ws,
        {
            **item,
            "url": "https://www.instagram.com/reel/old123/",
            "observed_on": str(today - timedelta(days=8)),
            "expires_on": str(today - timedelta(days=1)),
        },
    )
    with pytest.raises(library.HookError):
        research.selected_signals(ws, [expired["id"]])


@pytest.mark.parametrize(
    ("platform", "url", "canonical"),
    [
        ("facebook", "https://www.facebook.com/11223_44556", "https://facebook.com/11223_44556"),
        (
            "linkedin",
            "https://www.linkedin.com/feed/update/urn:li:ugcPost:112233/",
            "https://linkedin.com/feed/update/urn:li:ugcPost:112233",
        ),
        ("youtube", "https://www.youtube.com/shorts/abcdefghijk", "https://youtu.be/abcdefghijk"),
        (
            "youtube",
            "https://www.youtube.com/watch?v=abcdefghijk&si=secret",
            "https://youtu.be/abcdefghijk",
        ),
        ("instagram", "https://www.instagram.com/reels/bAbC/", "https://instagram.com/reel/bAbC"),
        (
            "tiktok",
            "https://www.tiktok.com/@a.b/video/112233",
            "https://tiktok.com/@a.b/video/112233",
        ),
    ],
)
def test_native_and_tce_published_links_share_one_receipt_key(platform, url, canonical):
    assert research.clean_url(url, platform) == canonical


def test_comparison_requires_same_platform_window_topic_and_distribution():
    base = dict(
        candidate_id="c",
        hook_id="proof-pop",
        render_ref="old",
        post_url="one",
        platform="youtube",
        metric="stayed_to_watch",
        value=55,
        exposures=500,
        organic=True,
        published_on="2026-11-01",
        observed_on="2026-11-03",
    )
    other = dict(base, hook_id="big-number", render_ref="new", post_url="two", value=60)
    contrasts = research.compare([base, other])
    assert len(contrasts) == 1 and contrasts[0]["difference"] == 5
    for changes in (
        {"platform": "instagram"},
        {"candidate_id": "other"},
        {"observed_on": "2026-11-04"},
        {"organic": False},
        {"exposures": None},
        {"post_url": "one"},
    ):
        assert not research.compare([base, {**other, **changes}])


@pytest.mark.asyncio
async def test_result_binds_workspace_and_exact_published_revision(ws, editorial_sessionmaker):
    from tce.models.editorial import RecordingUpload, PublicationReceipt
    from tce.hooks import studio_outcomes

    cid = uuid.uuid4()
    uid = uuid.uuid4()
    revision = {"state": "applied", "hook_id": "big-number", "candidate_id": str(cid)}
    # The receipt's newer sibling cannot be credited for an older post.
    pub_url = "https://www.instagram.com/reel/abc123"
    async with editorial_sessionmaker() as db:
        db.add(
            RecordingUpload(
                id=uid,
                workspace_id=ws,
                candidate_id=cid,
                original_filename="a.mp4",
                storage_path="a.mp4",
                sha256="a" * 64,
                edited_path="a.mp4",
                status="edited",
                render_ref="v2",
                edit_plan={
                    "studio_revisions": {"v1": revision, "v2": {**revision, "hook_id": "whip-in"}}
                },
            )
        )
        db.add(
            PublicationReceipt(
                workspace_id=ws,
                candidate_id=cid,
                platform="instagram",
                external_post_id="abc123",
                url=pub_url,
                outcome={"studio_opening": {"upload_id": str(uid), "render_ref": "v1"}},
            )
        )
        await db.commit()
    today = date.today()
    body = dict(
        upload_id=uid,
        render_ref="v1",
        platform="instagram",
        post_url="https://instagram.com/reels/abc123/?ref=share",
        published_on=today,
        observed_on=today,
        metric="skip_rate",
        value=19.2,
        exposures=60,
        organic=True,
    )
    saved = await studio_outcomes.add(editorial_sessionmaker, ws, body)
    assert saved["hook_id"] == "big-number" and saved["attribution"] == "TCE publication receipt"
    await studio_outcomes.add(editorial_sessionmaker, ws, body)
    assert len((await studio_outcomes.page(editorial_sessionmaker, ws))["outcomes"]) == 1
    for bad_ws, bad in [
        (ws, {"render_ref": "v2"}),
        (uuid.uuid4(), {}),
        (ws, {"metric": "stayed_to_watch"}),
    ]:
        with pytest.raises(library.HookError):
            await studio_outcomes.add(editorial_sessionmaker, bad_ws, {**body, **bad})


@pytest.mark.asyncio
async def test_retry_uses_new_generation_and_latest_source(ws):
    from tce.hooks import format_library, trend_idea

    await format_library.decide(ws, "good-better-best", "want")
    old, run = await trend_idea.begin(ws, "good-better-best", [])
    assert run
    same, run = await trend_idea.begin(ws, "good-better-best", [])
    assert same == old and not run
    await trend_idea.save(
        ws, "good-better-best", {"state": "failed", "source_ids": []}, generation=old
    )
    fresh, run = await trend_idea.begin(ws, "good-better-best", [])
    assert run and fresh != old
    assert not await trend_idea.save(ws, "good-better-best", {"state": "ready"}, generation=old)


def test_personalized_language_and_source_expiry():
    from tce.hooks import trending

    context = {"language": "he", "profile": "performer", "queries": ["קסמים לילדים"]}
    assert trending._matches_workspace({"title": "קסמים לילדים", "language": "he"}, context)
    assert not trending._matches_workspace({"title": "קסמים לילדים", "language": "en"}, context)
    assert not trending._matches_workspace({"title": "football", "language": "he"}, context)
