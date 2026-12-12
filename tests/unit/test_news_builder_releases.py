"""A stable coding release and two owner workflows missed in the December news queue."""
import json

import pytest

from tce.news.feeds import parse_feed
from tce.news.matcher import match_item


def test_latest_codex_release_has_a_citable_url_and_feature_notes():
    body = json.dumps({
        "id": 123, "name": "0.174.0", "tag_name": "rust-v0.174.0",
        "html_url": "https://github.com/openai/codex/releases/tag/rust-v0.174.0",
        "url": "https://api.github.com/repos/openai/codex/releases/123",
        "published_at": "2026-12-04T02:05:00Z",
        "body": "## New Features\n- Start a Cloud chat with Codex CLI.\n\n## Documentation\n- Updated benchmark example.",
    })
    rows = parse_feed("json", body, source_url="https://api.github.com/repos/openai/codex/releases/latest")
    assert len(rows) == 1
    assert rows[0].title == "Codex CLI 0.174.0"
    assert rows[0].url == "https://github.com/openai/codex/releases/tag/rust-v0.174.0"
    assert "Cloud chat" in rows[0].summary
    assert "benchmark" not in rows[0].summary
    assert match_item(title=rows[0].title, summary=rows[0].summary, anchors=[],
                      source_vendor="openai", business_relevance=True).matched
    assert rows[0].published_at.year == 2026


@pytest.mark.parametrize("title,summary", [
    ("Per-model token breakdown in the AI usage REST API", "You can now see which model spent the tokens."),
    ("Connect Azure DevOps, Trello, Cypress, and more to Copilot", "You can now connect Copilot to your project tools."),
])
def test_builder_workflows_enter_owner_appraisal_without_a_claim_of_personal_use(title, summary):
    args = dict(title=title, summary=summary, anchors=[])
    assert match_item(**args, business_relevance=True).matched
    assert not match_item(**args).matched


def test_generic_copilot_update_and_enterprise_bill_without_ai_task_do_not_qualify():
    for title in ("New GitHub Copilot version", "Billing contact email verification is now available"):
        assert not match_item(title=title, anchors=[], business_relevance=True).matched


def test_vs_code_intake_keeps_one_stable_release_and_skips_insiders_and_blog_articles():
    def entry(title, date):
        return f"<entry><title>{title}</title><updated>{date}T00:00:00Z</updated><link href='https://code.visualstudio.com/updates/'/></entry>"
    body = '<feed xmlns="http://www.w3.org/2005/Atom">' + "".join([
        entry("Visual Studio Code 1.150 (Insiders)", "2026-12-09"),
        entry("Visual Studio Code 1.148", "2026-11-25"),
        entry("A Copilot blog post", "2026-12-03"),
        entry("Visual Studio Code 1.149", "2026-12-02"),
    ]) + "</feed>"
    items = parse_feed("atom", body, source_url="https://code.visualstudio.com/feed.xml")
    assert [item.title for item in items] == ["Visual Studio Code 1.149"]


@pytest.mark.parametrize("title,vendor", [
    ("Visual Studio Code 1.149", "microsoft"), ("Codex CLI 0.174.0", "openai"),
])
def test_only_owner_official_release_receives_stable_tool_review(title, vendor):
    assert match_item(title=title, anchors=[], source_vendor=vendor, business_relevance=True).matched
    assert not match_item(title=title, anchors=[], source_vendor=vendor).matched
    assert not match_item(title=title, anchors=[], business_relevance=True).matched


@pytest.mark.asyncio
async def test_discovery_registers_only_missing_owner_release_feeds(editorial_session, monkeypatch):
    from datetime import datetime
    import uuid

    import httpx
    from sqlalchemy import select
    from tce.editorial import news_rules
    from tce.models.news import NewsFeed
    from tce.news import discovery
    from tce.news.feeds import CODEX_STABLE_FEED, VSCODE_STABLE_FEED
    from tce.settings import settings

    owner, other = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(settings, "news_lane", True)
    monkeypatch.setattr(news_rules, "owner_policy", lambda ws: ws == owner)
    existing = NewsFeed(id=uuid.uuid4(), workspace_id=owner, name="Custom name",
                        url=VSCODE_STABLE_FEED, kind="atom", tier="1a", vendor="changed",
                        enabled=False)
    editorial_session.add(existing)
    await editorial_session.flush()
    requested = []

    def receive(request):
        requested.append(str(request.url))
        return httpx.Response(304)

    async def no_pages(*args, **kwargs):
        pytest.fail("an empty release poll must not fetch documents")

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
        for ws in (owner, owner, other):
            await discovery.discover(editorial_session, ws, client=client, fetch_text=no_pages,
                                     now=datetime(2026, 12, 6))

    feeds = (await editorial_session.execute(select(NewsFeed))).scalars().all()
    assert {(f.workspace_id, f.url) for f in feeds} == {
        (owner, CODEX_STABLE_FEED), (owner, VSCODE_STABLE_FEED),
    }
    assert len(feeds) == 2
    assert (existing.name, existing.tier, existing.vendor, existing.enabled) == (
        "Custom name", "1a", "changed", False,
    )
    assert requested == [CODEX_STABLE_FEED, CODEX_STABLE_FEED]
