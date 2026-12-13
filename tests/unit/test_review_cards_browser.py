"""Exercise the owner cards with read-only saved data and a completing research request."""
from __future__ import annotations

import pytest

from tests.unit.test_workspace_press_in_place import DESKTOP, PHONE, _page, browser, server  # noqa: F401


@pytest.mark.parametrize("size", [PHONE, DESKTOP])
def test_review_cards(server, browser, size):
    page = _page(browser, size)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/api/v1/news/workflow", lambda route: route.fulfill(json={"enabled": False}))
    reads = 0

    def topics(route):
        nonlocal reads
        response = route.fetch()
        data = response.json()
        if data["filter"] == "improve":
            reads += 1
            done = reads > 1
            data["research_counts"] = {"running": int(not done), "ready": int(done)}
            row = {"candidate_id": "sample", "title": "My research", "big_idea": "Check sources",
                   "decision": "improve", "video_length": "medium", "assigned_trend_name": "My trend",
                   "assigned_visual_hook_name": "One <example>", "research": {"status": "running"},
                   "hook_idea": {"kind": "spoken", "selected": True, "text": "My first line"}}
            if done:
                row["research"] = {"status": "ready", "web_available": True,
                                   "web": [{"title": "One example", "url": "https://example.org/"}],
                                   "evidence": [{"title": "My call", "excerpt": "<b>private</b>"}]}
            data.update(topics=[row], total=1, has_more=False)
        route.fulfill(json=data)

    page.route("**/api/v1/editorial/topics?*", topics)
    page.goto(f"{server['base']}/topics")
    page.get_by_role("button", name="Needs review", exact=True).wait_for(timeout=9000)
    assert not page.locator("[data-filter=evergreen]").count()
    assert "Suggested" in page.locator(".video-facts").first.inner_text()
    page.locator("[data-filter=improve]").click()
    page.get_by_text("Searching your sources and the web").wait_for(timeout=4000)
    page.get_by_text("Research ready for your review").wait_for(timeout=9000)
    facts = page.locator(".video-facts").first.inner_text()
    assert all(word in facts for word in ("Medium", "My trend", "One <example>"))
    assert "Suggested" not in facts
    page.get_by_text("Spoken hook", exact=True).click()
    assert page.get_by_text("My first line", exact=True).is_visible()
    page.get_by_text("Review sources").click()
    assert "<b>private</b>" in page.locator(".topic-research").inner_text()
    assert page.get_by_role("link", name="One example").get_attribute("href") == "https://example.org/"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(f"{server['base']}/week")
    page.locator(".week-card .video-facts").first.wait_for(timeout=9000)
    assert page.locator(".week-card").count() == page.locator(".week-card .video-facts").count()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors
    page.context.close()
