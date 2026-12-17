"""Offline Week integration with a delayed owner read and no network access."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest


def test_campaign_is_optional_and_separate_from_the_week():
    playwright = pytest.importorskip("playwright.sync_api")
    assets = Path(__file__).resolve().parents[2] / "src/tce/api"
    week = {
        "week_start": "2026-12-14", "primary_slots": 10, "ready_count": 1,
        "primary": [{"candidate_id": "a", "title": "First", "script_state": "ready", "packet_id": "p"}],
        "reserve": [{"candidate_id": "b", "title": "Second", "script_state": "none"}],
    }
    growth = {
        "state": {"assignments": {"w1-1": {"candidate_id": "b"}, "w2-1": {"candidate_id": "a"},
                                  "w2-2": {"candidate_id": "c"}}},
        "report": {"schedule": {"slots": [
            {"slot_id": "w1-1", "week": 1, "date": "2027-01-01", "arm": "story"},
            {"slot_id": "w2-1", "week": 2, "date": "2027-01-08", "arm": "curiosity"},
            {"slot_id": "w2-2", "week": 2, "date": "2027-01-09", "arm": "story"},
        ]}},
        "readiness": {"w1-1": {"recordable": False}, "w2-1": {"recordable": True},
                      "w2-2": {"recordable": True}},
    }
    pending, writes, errors = [], [], []

    def respond(route):
        path = urlsplit(route.request.url).path
        if route.request.method != "GET":
            writes.append(path)
            return route.abort()
        if path.endswith("/week"):
            return route.fulfill(path=assets / "workspace.html")
        if path.endswith(("/workspace.js", "/workspace.css")):
            return route.fulfill(path=assets / Path(path).name)
        if path.endswith(".js"):
            return route.fulfill(content_type="application/javascript", body="")
        if path.endswith("/current/lineup"):
            return route.fulfill(json=week)
        if path.endswith("/hooks/growth"):
            pending.append(route)
            return
        if path.endswith("/hooks"):
            return route.fulfill(json={"hooks": [], "proved": 0, "picked": 0, "favorites": 0})
        if "/api/" in path:
            return route.fulfill(json={"enabled": False})
        return route.fulfill(status=204)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(timeout=15000)
        page = browser.new_page(viewport={"width": 375, "height": 812}, timezone_id="America/Los_Angeles")
        page.set_default_timeout(4000)
        page.route("**/*", respond)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("https://offline.invalid/tce/week", wait_until="domcontentloaded")
        page.locator(".week-card").first.wait_for()
        assert page.locator("#weekGrowth a").get_attribute("href") == "/tce/growth"
        assert len(pending) == 1
        status = page.locator("#pageStatus").inner_text()
        pending.pop().fulfill(json=growth)
        page.locator('#weekGrowth a[href="/tce/record?growthWeek=2"]').wait_for()
        assert "2 Instagram lessons" in page.locator("#weekGrowth").inner_text()
        assert page.locator('#weekGrowth a[href="/tce/growth#week2"]').count() == 1
        assert page.locator(".week-card").count() == 2
        assert page.locator("#pageStatus").inner_text() == status
        assert "8 Jan · Curiosity" in page.locator(".week-card").first.inner_text()
        assert "1 Jan · Story" in page.locator(".week-card").last.inner_text()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1280, "height": 820})
        page.reload(wait_until="domcontentloaded")
        page.locator("#weekGrowth").wait_for()
        pending.pop().fulfill(status=503, json={})
        assert page.locator("#weekGrowth a").get_attribute("href") == "/tce/growth"
        page.add_init_script("window.TCE_SCOPED = true; window.TCE_STUDIO_PILOT = true")
        page.reload(wait_until="domcontentloaded")
        page.locator(".week-card").first.wait_for()
        assert page.locator("#weekGrowth, [data-growth-label]").count() == 0
        assert not pending and not writes and not errors, (pending, writes, errors)
        browser.close()
