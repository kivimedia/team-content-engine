"""17-Dec (Angel): "cover images for all videos so that it shows the hooks when the videos
are not played" and "a feature where the user can view the edited static image with the
hook text". On a phone: an edited video's card asks for its cover, shows it under the
title, opens it full size, and redraws it with his own words.
"""

import io
import json
import uuid

import pytest
from PIL import Image

from tce.api import dashboard
from tests.unit.test_hook_library import _client, store  # noqa: F401 - shared fixture
from tests.unit.test_hook_waiting import _in_process_page

UID = str(uuid.UUID("00000000-0000-4000-8000-0000000c0e17"))
ITEM = {
    "upload_id": UID, "candidate_id": None, "title": "Why most coaches lose clients",
    "status": "edited", "state_sentence": "Edited and ready", "has_edit": True, "archived": False,
    "stage": "ready", "stage_label": "Ready to post", "actions": [], "publishing": [], "cover": None,
}


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1080, 1920), (20, 30, 20)).save(out, "JPEG")
    return out.getvalue()


def test_a_card_gets_its_cover_and_opens_it_with_words_to_change(store, monkeypatch):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    client = _client(monkeypatch, store)
    client.app.include_router(dashboard.router)
    asked = []
    cover = {"style": "label_bar", "name": "Label bar", "text": "", "styles": [],
             "url": f"production/uploads/{UID}/cover.jpg?v=1"}

    def cover_api(route):
        req = route.request
        body = json.loads(req.post_data) if req.method == "POST" and req.post_data else None
        asked.append((req.method, body))
        if body and "text" in body:
            cover.update(text=body["text"], url=f"production/uploads/{UID}/cover.jpg?v=2")
        route.fulfill(status=200, content_type="application/json", body=json.dumps(cover))

    with playwright.sync_playwright() as pw:
        browser, page = _in_process_page(pw, client)
        try:
            page.route("https://**/*", lambda route: route.abort())
            page.route("**/api/v1/production/library?*", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"filter": "all", "filters": [], "items": [ITEM], "total": 1, "counts": {}})))
            page.route(f"**/api/v1/production/uploads/{UID}/cover", cover_api)
            page.route(f"**/api/v1/production/uploads/{UID}/cover.jpg*",
                       lambda route: route.fulfill(status=200, content_type="image/jpeg", body=_jpeg()))
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto("http://tce.test/library", wait_until="domcontentloaded")

            thumb = page.locator(f'[data-cover="{UID}"] .cover-thumb img')
            thumb.wait_for()
            assert asked[0] == ("GET", None)  # the card asked for the cover nobody had opened
            assert page.locator(f'[data-cover="{UID}"] span').nth(1).text_content() == "Label bar"

            import os
            shots = os.environ.get("TCE_PROOF_DIR")
            if shots:
                page.screenshot(path=f"{shots}/cover-card.png")
            page.locator(f'[data-cover="{UID}"] .cover-thumb').click()
            viewer = page.locator("#coverViewer")
            viewer.locator("img.cover-full").wait_for()
            assert viewer.evaluate("d => d.open")
            viewer.locator("#coverWords").fill("Stop losing clients")
            viewer.locator("[data-cover-words]").click()
            page.wait_for_function("() => document.querySelector('#coverViewer img.cover-full').src.includes('v=2')")
            assert asked[-1] == ("POST", {"text": "Stop losing clients"})
            assert viewer.locator("#coverWords").input_value() == "Stop losing clients"
            if shots:
                page.screenshot(path=f"{shots}/cover-viewer.png")
            assert "v=2" in page.locator(f'[data-cover="{UID}"] img').get_attribute("src")
            viewer.locator("[data-cover-close]").click()
            assert not viewer.evaluate("d => d.open")
            assert errors == []
        finally:
            browser.close()
