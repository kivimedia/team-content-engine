"""Saved news refers to the primary publisher receipt and honors an explicit story-level park."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from tce.api.routers.studio_research import _recent_primary_sources
from tce.editorial import inbox, voice_agent
from tce.models.editorial import EvidenceSource, TopicCandidate
from tce.models.editorial_workspace import TopicDecision
from tce.models.news import NewsAppraisal, NewsItem
from tce.settings import settings
from tests.unit.test_editorial_workspace_router import add_candidate
from tests.unit.test_topic_source_tags import STANDING


async def article(sm, ws, title, url, *, tier="1a"):
    now = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
    async with sm() as db:
        source = EvidenceSource(workspace_id=ws, source_kind="news_item", external_id=str(uuid4()),
                                payload_private={}, version_hash="a" * 64, url_private=url)
        db.add(source)
        await db.flush()
        item = NewsItem(workspace_id=ws, external_id=str(uuid4()), title=title, url=url,
                        primary_url=url, publisher="Google Workspace release notes",
                        published_at=now, source_tier=tier, content_sha256="a" * 64,
                        evidence_source_id=source.id, matched=True, editorial_meta={"news_category": "ai"})
        db.add(item)
        await db.commit()
        return item, {"source_kind": "news_item", "source_id": str(source.id),
                      "moment_id": str(uuid4()), "source_title": title}


async def test_saved_news_uses_its_cited_original_and_keeps_parked_story_accessible(editorial_sessionmaker, monkeypatch):
    sm, ws = editorial_sessionmaker, uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    article_url = "http://workspaceupdates.googleblog.com/2026/12/meet-video-recaps.html"
    original, original_cite = await article(sm, ws, "AI meeting recaps", article_url)
    _, roundup_cite = await article(sm, ws, "Weekly digest", "https://workspaceupdates.googleblog.com/2026/12/weekly-recap.html")
    parked = await add_candidate(sm, ws, "Previous pitch", news_item_id=original.id, citations_private=[original_cite, STANDING])
    new = await add_candidate(sm, ws, "New angle", news_item_id=original.id, citations_private=[roundup_cite, original_cite, STANDING])
    await article(sm, ws, "Mirror of parked story", article_url.replace("http:", "https:"))
    followup, _ = await article(sm, ws, "Different AI release", "https://workspaceupdates.googleblog.com/2026/12/new-meet-capability.html")
    async with sm() as db:
        db.add(TopicDecision(workspace_id=ws, candidate_id=parked, decision="away"))
        await db.commit()
        page = await inbox.list_topics(db, ws, filter_key="news")
        row, = page["topics"]
        expected = {"url": article_url.replace("http:", "https:"), "date": original.published_at.date().isoformat(),
                    "publisher": "Google Workspace release notes"}
        assert row["news_source"] == expected
        assert row["news_story_parked"] is True
        explicit = await voice_agent.topic_detail(db, ws, await db.get(TopicCandidate, new))
        assert explicit["news_source"] == expected and explicit["decision"] is None
        suggested = {item["title"] for item in await _recent_primary_sources(db, ws)}
        assert suggested == {followup.title, "Weekly digest"}
        decision = await inbox.get_decision(db, ws, parked)
        decision.decision = None
        await db.commit()
        assert not any(row.get("news_story_parked") for row in (await inbox.list_topics(db, ws, filter_key="news"))["topics"])


async def test_saved_news_never_uses_foreign_private_or_unverified_links(editorial_sessionmaker, monkeypatch):
    sm, ws, other = editorial_sessionmaker, uuid4(), uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    foreign, foreign_cite = await article(sm, other, "Foreign", "https://example.org/announcement")
    private, private_cite = await article(sm, ws, "Private", "https://127.0.0.1/news")
    secret, secret_cite = await article(sm, ws, "Secret", "https://example.org/news?token=private")
    secondary, secondary_cite = await article(sm, ws, "Secondary", "https://example.org/report", tier="2")
    public, _ = await article(sm, ws, "Public", "https://example.org/public")
    for item, cite in ((foreign, foreign_cite), (private, private_cite), (secret, secret_cite),
                       (secondary, secondary_cite), (public, foreign_cite)):
        await add_candidate(sm, ws, item.title, news_item_id=item.id, citations_private=[cite, STANDING])
    await add_candidate(sm, other, "client", news_item_id=foreign.id, citations_private=[foreign_cite, STANDING])
    async with sm() as db:
        own_rows = (await inbox.list_topics(db, ws, filter_key="news"))["topics"]
        assert len(own_rows) == 5
        assert all("news_source" not in row for row in own_rows)
        assert all("news_source" not in row for row in (await inbox.list_topics(db, other, filter_key="news"))["topics"])


async def test_workshop_prefers_publish_on_same_day_after_a_newer_watch(editorial_sessionmaker):
    sm, ws = editorial_sessionmaker, uuid4()
    dates = datetime.now(UTC).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    async with sm() as db:
        for label, age, hour, verdict in (
            ("Newer watch", 1, 10, "watch"), ("Later hour watch", 2, 21, "watch"),
            ("Earlier hour publish", 2, 9, "publish"),
        ):
            item, _ = await article(sm, ws, label, "https://example.org/new/" + str(uuid4()))
            row = await db.get(NewsItem, item.id)
            row.published_at = dates - timedelta(days=age) + timedelta(hours=hour)
            db.add(NewsAppraisal(workspace_id=ws, news_item_id=row.id, verdict=verdict))
        await db.commit()
        rows = await _recent_primary_sources(db, ws)
        assert [r["title"] for r in rows] == ["Newer watch", "Earlier hour publish"]
