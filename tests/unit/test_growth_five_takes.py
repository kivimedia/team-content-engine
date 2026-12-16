"""A full Instagram week with synthetic recordings and a local database."""

import asyncio
import json

import pytest

from tce.api import dashboard
from tce.api.routers import production
from tests.unit.test_recording_studio_mobile import PHONE, _seed, studio  # noqa: F401
from tests.unit.test_recording_studio_walk_safety import LANDSCAPE_CAMERA, _record

pytest.importorskip("playwright.sync_api")


def test_five_instagram_recordings_in_order(studio, monkeypatch):  # noqa: F811
    from playwright.sync_api import expect, sync_playwright

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    monkeypatch.setattr(production.settings, "production_auto_edit", False)
    for rank in range(2, 6):
        asyncio.run(_seed(studio["sessionmaker"], rank))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
        )
        page = browser.new_page(viewport=PHONE, permissions=["camera", "microphone"])
        page.add_init_script(LANDSCAPE_CAMERA)
        page.set_default_timeout(15000)
        page.goto(studio["base"] + "/api/v1/production/recording-queue")
        ideas = json.loads(page.locator("body").inner_text())["ideas"]
        assert len(ideas) == 5
        order = [ideas[index] for index in (4, 0, 3, 1, 2)]
        slots = {f"w1-{n}": i for n, i in enumerate(order, 1)}
        growth = {
            "username": "owner",
            "state": {
                "campaign": ["owner", "2026-12-17"],
                "assignments": {k: {"candidate_id": i["candidate_id"]} for k, i in slots.items()},
                "confirmed": {},
            },
            "topics": [dict(i, prepared=True, used=False, status="selected") for i in order],
            "readiness": {k: dict(i, recordable=True) for k, i in slots.items()},
        }
        page.route("**/api/v1/hooks/growth", lambda r: r.fulfill(json=growth))
        conflicts = []
        page.on("response", lambda r: conflicts.append(r.status) if r.status == 409 else None)
        page.goto(studio["base"] + "/record?growthWeek=1")
        expect(page.locator("#batchList li")).to_have_count(5)
        expect(page.locator("#batchNext")).to_be_in_viewport()
        page.locator("#batchNext").click()
        for n, idea in enumerate(order, 1):
            expect(page.locator("#hookViewIdea")).to_have_text(idea["title"], timeout=20000)
            page.locator("#hookView .hook-use").first.click()
            _record(page, 3)
            page.locator("#finishSessionButton").click()
        expect(page.locator("#batchProgress")).to_have_text("5 of 5 videos saved", timeout=90000)
        assert not conflicts
        page.reload()
        expect(page.locator("#batchProgress")).to_have_text("5 of 5 videos saved")
        expect(page.locator("#batchNext")).to_be_hidden()
        browser.close()
