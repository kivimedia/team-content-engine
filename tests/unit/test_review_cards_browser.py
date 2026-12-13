"""The creator asks once. Topics presents the rewrite without a research-review step."""
from __future__ import annotations

import asyncio
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.unit.test_workspace_press_in_place import DESKTOP, PHONE, WS, _page, browser, server  # noqa: F401


def _simulate_rewrite(page, initial="idle"):
    job = {"status": initial, "writes": []}
    original = {"candidate_id": "sample", "title": "My original pitch", "big_idea": "One <example> to improve",
                "video_length": "medium", "assigned_trend_name": "My trend",
                "assigned_visual_hook_name": "One <example>",
                "hook_idea": {"kind": "spoken", "selected": True, "text": "My first line"}}

    def topics(route):
        active = parse_qs(urlsplit(route.request.url).query)["filter"][0]
        status = job["status"]
        pending = status in ("running", "writing", "script")
        failed = status in ("missing", "failed", "script_failed")
        revised = status == "returned"
        row = dict(original, has_script=bool(job.get("packet_id")))
        if pending or failed:
            row.update(decision="improve", research={"status": status})
        if revised:
            row.update(title="A sharper pitch", big_idea="One clear step to take today",
                       pitch_revision={"title": original["title"], "lesson": original["big_idea"],
                                       "updated_at": "2026-12-13T10:00:00Z"})
            if job.get("packet_id"):
                row["pitch_revision"].update(script_updated=True, packet_id=job["packet_id"])
        rows = [row] if (active == "improve") == (pending or failed) else []
        if job.get("second_failed") and active == "improve":
            rows.append({"candidate_id": "other", "decision": "improve", "title": "Another pitch",
                         "research": {"status": "failed"}})
        filters = {"all": "All ideas", "builds": "From my builds", "best": "Needs review", "improve": "AI work"}
        route.fulfill(json={"filter": active, "filter_label": filters[active],
                            "filters": [{"key": k, "label": v} for k, v in filters.items()],
                            "research_counts": {"running": int(pending), "ready": int(revised),
                                                "attention": int(failed) + int(bool(job.get("second_failed")))},
                            "topics": rows, "total": len(rows), "has_more": False})

    def decide(route):
        job["writes"].append(route.request.post_data_json)
        job["status"] = "script" if job["status"] == "script_failed" else "running"
        route.fulfill(json={"candidate_id": "sample", "decision": "improve", "placed": None})

    page.route("**/api/v1/editorial/topics?*", topics)
    page.route("**/api/v1/editorial/topics/sample/decide", decide)
    page.route("**/api/v1/editorial/turned-down", lambda route: route.fulfill(json={"ideas": []}))
    return job


@pytest.mark.parametrize("size", [PHONE, DESKTOP])
def test_review_cards(server, browser, size, tmp_path):
    page = _page(browser, size)
    page.route("**/api/v1/news/workflow", lambda route: route.fulfill(json={"enabled": False}))
    # Check the actual API for an unset length first.
    page.goto(f"{server['base']}/topics")
    page.get_by_role("button", name="Needs review", exact=True).wait_for(timeout=9000)
    assert not page.locator("[data-filter=evergreen]").count()
    assert "Suggested" in page.locator(".video-facts").first.inner_text()

    job = _simulate_rewrite(page)
    page.reload()
    page.get_by_text("My original pitch", exact=True).wait_for(timeout=9000)
    progress = page.locator("[data-filter=improve]")
    review = page.locator("[data-filter=best]")
    assert review.is_visible() and not progress.count()
    page.get_by_role("button", name="Needs AI work").click()
    page.get_by_text("TCE will rewrite this pitch and return it to Needs review.").wait_for(timeout=4000)
    progress.get_by_text("1 in progress").wait_for(timeout=4000)
    progress.click()
    page.get_by_text("Checking sources").wait_for(timeout=4000)
    assert not page.get_by_text("Retry rewrite").count()
    job["status"] = "writing"
    page.get_by_text("Rewriting the pitch").wait_for(timeout=9000)
    job["status"] = "returned"
    page.get_by_text("Improved by AI", exact=True).wait_for(timeout=9000)
    assert review.get_attribute("aria-pressed") == "true"
    assert "1 improved" in review.inner_text() and not progress.count()
    assert page.locator("article h3").first.inner_text() == "A sharper pitch"
    assert page.get_by_text("One clear step to take today").is_visible()
    assert "Review sources" not in page.locator("#view").inner_text()
    assert not page.get_by_text("My original pitch").is_visible()
    page.get_by_text("Previous pitch").click()
    assert page.get_by_text("My original pitch").is_visible()
    assert page.get_by_text("One <example> to improve").is_visible()
    assert job["writes"] == [{"decision": "improve"}]
    facts = page.locator(".video-facts").first.inner_text()
    assert all(word in facts for word in ("Medium", "My trend", "One <example>"))
    assert "Suggested" not in facts
    page.get_by_text("Spoken hook", exact=True).click()
    assert page.get_by_text("My first line", exact=True).is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=str(tmp_path / "improved-pitch.png"))
    page.goto(f"{server['base']}/week")
    page.locator(".week-card .video-facts").first.wait_for(timeout=9000)
    assert page.locator(".week-card").count() == page.locator(".week-card .video-facts").count()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not page.errors
    page.context.close()


@pytest.mark.parametrize("status", ["failed", "missing"])
def test_interrupted_rewrite_can_be_retried_without_another_sort(server, browser, status):
    page = _page(browser)
    job = _simulate_rewrite(page, status)
    page.goto(f"{server['base']}/topics?filter=improve")
    page.get_by_text("1 needs attention").wait_for(timeout=9000)
    assert page.locator("[data-filter=improve]").get_attribute("aria-pressed") == "true"
    expected = "No rewrite saved" if status == "missing" else "Rewrite stopped"
    assert expected in page.locator(".topic-research").inner_text()
    page.get_by_role("button", name="Retry rewrite").click()
    page.get_by_text("Checking sources").wait_for(timeout=4000)
    assert job["writes"] == [{"decision": "improve"}]
    assert not page.get_by_text("Retry rewrite").count()
    assert not page.errors
    page.context.close()


def test_completed_rewrite_keeps_other_failures_visible(server, browser):
    page = _page(browser)
    job = _simulate_rewrite(page, "writing")
    job["second_failed"] = True
    page.goto(f"{server['base']}/topics?filter=improve")
    page.get_by_text("Rewriting the pitch").wait_for(timeout=9000)
    job["status"] = "returned"
    review = page.locator("[data-filter=best]")
    review.get_by_text("1 improved").wait_for(timeout=9000)
    assert page.locator("[data-filter=improve]").get_attribute("aria-pressed") == "true"
    assert page.get_by_role("button", name="Retry rewrite").is_visible()
    assert page.get_by_text("Another pitch").is_visible()
    review.click()
    page.get_by_text("Improved by AI").wait_for(timeout=9000)
    assert page.get_by_text("1 needs attention").is_visible()
    assert not job["writes"]
    assert not page.errors
    page.context.close()


@pytest.fixture
def revised_packet(server):
    """Use the real workshop endpoint on the fixture database for the direct link."""
    from tce.models.editorial import RecordingPacket

    packet_id = uuid.uuid4()

    async def seed():
        async with server["sm"]() as db:
            db.add(RecordingPacket(id=packet_id, workspace_id=WS, candidate_id=uuid.UUID(server["ideas"]["Idea 1"]),
                                   version=2, bullets=["Updated outline"], script_phrases=["Read this revised line."],
                                   status="ready", public_safety={"checked": True, "status": "clean"}))
            await db.commit()

    asyncio.run(seed())
    return str(packet_id)


@pytest.mark.parametrize("size", [PHONE, DESKTOP])
def test_updated_script_returns_and_opens_the_new_wording(server, revised_packet, browser, size, tmp_path):
    page = _page(browser, size)
    job = _simulate_rewrite(page, "script_failed")
    job["packet_id"] = revised_packet
    page.goto(f"{server['base']}/topics?filter=improve")
    page.get_by_text("1 needs attention").wait_for(timeout=9000)
    assert "Script rewrite stopped" in page.locator(".topic-research").inner_text()
    assert "Script written" not in page.locator("article").inner_text()
    page.get_by_role("button", name="Retry script rewrite").click()
    page.get_by_text("TCE will return the updated pitch and script to Needs review.").wait_for(timeout=4000)
    page.get_by_text("Rewriting the script", exact=True).wait_for(timeout=4000)
    assert not page.locator(".topic-research button").count()
    assert "Script updated" not in page.locator("article").inner_text()
    assert "Script written" not in page.locator("article").inner_text()
    job["status"] = "returned"
    page.get_by_text("Improved by AI").wait_for(timeout=9000)
    assert page.get_by_text("Script updated", exact=True).count() == 1
    assert "Script written" not in page.locator("article").inner_text()
    assert not page.locator("[data-filter=improve]").count()
    assert job["writes"] == [{"decision": "improve"}]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator(".toast").wait_for(state="hidden", timeout=10000)
    direct = page.get_by_role("button", name="Open the script", exact=True)
    direct.evaluate("button => button.scrollIntoView({block: 'center'})")
    assert direct.evaluate("""button => {
        const box = button.getBoundingClientRect();
        return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === button;
    }""")
    page.screenshot(path=str(tmp_path / "updated-script.png"))
    direct.click()
    page.wait_for_url(f"{server['base']}/scripts/{revised_packet}")
    page.get_by_text("Read this revised line.", exact=True).wait_for(timeout=9000)
    assert page.locator("[data-wtab=script]").get_attribute("aria-pressed") == "true"
    assert not page.errors
    page.context.close()
