"""The X on the take you just sent hides the card, never the take. Synthetic data.

16-Dec (T-29665, the owner on a call): "Naturally, when I see that X after recording
a video, I want to click that X so that I could focus on reading what's the next
idea, not because I wanna cancel uploading a video. Canceling uploading a video
should be something that you ask me, are you sure?"

The card's corner button never discarded anything, but a bare X reads as cancel.
Now, pressed for real at phone width:
- the button says Hide in words, and its spoken name says the take stays saved;
- pressing it hides the card, says the take is saved, and sends no discard or
  delete call: the take is still there and still being edited.
"""

from __future__ import annotations

import os

import pytest

from tests.unit.test_recording_studio_mobile import studio  # noqa: F401 - fixture
from tests.unit.test_recording_studio_walk_safety import LANDSCAPE_CAMERA, _record, _studio_page

pytest.importorskip("playwright.sync_api")

WATCH_CALLS = """
(() => {
  const real = window.fetch;
  window.__dropCalls = [];
  window.fetch = function (url, options) {
    const method = String((options && options.method) || 'GET').toUpperCase();
    const path = String(url);
    if (method === 'DELETE' || /discard|cancel|abandon/i.test(path)) window.__dropCalls.push(method + ' ' + path);
    return real.apply(this, arguments);
  };
})();
"""


def test_hide_on_the_finish_card_keeps_the_take(studio, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright

    from tce.api.routers import production as prod

    monkeypatch.setattr(prod.settings, "production_auto_edit", False)

    with sync_playwright() as pw:
        browser, context, page = _studio_page(pw, studio["base"], LANDSCAPE_CAMERA, WATCH_CALLS)
        assert page.viewport_size["width"] <= 430, "measured at phone width"
        _record(page, 3)
        page.evaluate("() => document.getElementById('finishSessionButton').click()")
        page.wait_for_selector("#queueView:not([hidden])", timeout=90000)
        page.wait_for_selector("#finishStatus:not([hidden])", timeout=5000)
        session_id = page.evaluate("() => JSON.parse(localStorage.getItem('tce-finish-tracking') || 'null')?.sessionId")
        assert session_id, "the card tracks the take it shows"

        close = page.locator("#finishStatusClose")
        assert close.inner_text().strip() == "Hide", "the corner button says what it does, in words"
        label = close.get_attribute("aria-label") or ""
        assert "saved" in label.lower(), label
        box = close.bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= 44, box
        assert box["x"] + box["width"] <= page.viewport_size["width"], "fits the phone"

        shots = os.environ.get("TCE_SHOTS")
        if shots:
            page.screenshot(path=f"{shots}/finish-card-hide.png")
        close.click()
        if shots:
            page.screenshot(path=f"{shots}/finish-card-hidden.png")
        assert page.locator("#finishStatus").is_hidden()
        notice = page.locator("#notice")
        assert notice.is_visible()
        assert "saved" in notice.inner_text().lower(), notice.inner_text()
        assert page.evaluate("() => window.__dropCalls") == [], "hiding sends no discard"

        # Read from inside the page: the phone's own request path, not a side door.
        take = page.evaluate(
            "async (id) => { const r = await fetch('/api/v1/production/recording-sessions/' + id);"
            " return { ok: r.ok, status: r.status, body: r.ok ? await r.json() : null }; }",
            session_id,
        )
        assert take["ok"], take["status"]
        body = take["body"]
        assert body.get("status") not in {"discarded", "cancelled", "abandoned"}, body.get("status")
        context.close()
        browser.close()
