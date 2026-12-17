"""After Finish, the box offers a few videos to record next, not one. Synthetic data.

15-Dec call (T-29305), Ziv: at the end of recording a video TCE shows the details
of the video just recorded, "then a few options of what to record next. Right now
only one option shows." The box offered exactly one since 18-Nov. It now offers up
to three, in the list's own order, never the one just sent or one being built.
"""

from __future__ import annotations

import os

import pytest

from tests.unit.test_recording_studio_mobile import studio  # noqa: F401 - fixture
from tests.unit.test_recording_studio_walk_safety import LANDSCAPE_CAMERA, _record, _studio_page

pytest.importorskip("playwright.sync_api")


def test_finish_box_offers_up_to_three_next_videos(studio, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright

    from tce.api.routers import production as prod

    monkeypatch.setattr(prod.settings, "production_auto_edit", False)

    with sync_playwright() as pw:
        browser, context, page = _studio_page(pw, studio["base"], LANDSCAPE_CAMERA)
        _record(page, 3)
        queue = page.evaluate("async () => (await fetch('/api/v1/production/recording-queue')).json()")
        current = queue["ideas"][0]

        def script(n: int, title: str, **extra) -> dict:
            return {**current, "candidate_id": f"next-{n}", "packet_id": f"packet-{n}",
                    "active_session_id": None, "active_session_status": None, "title": title, **extra}

        busy = script(0, "Being built", active_session_status="finalizing")
        arriving = script(9, "Still on its way", on_the_way=True)
        ideas = [current, busy, script(1, "Script one"), arriving, script(2, "Script two"),
                 script(3, "Script three"), script(4, "Script four")]
        page.route("**/production/recording-queue*", lambda route: route.fulfill(json={"ideas": ideas}))

        page.evaluate("() => document.getElementById('finishSessionButton').click()")
        page.wait_for_selector("#queueView:not([hidden])", timeout=90000)
        page.wait_for_selector("#finishStatus:not([hidden])", timeout=5000)
        page.wait_for_function(
            "() => document.querySelectorAll('#finishStatus .finish-next:not([hidden])').length === 3",
            timeout=30000,
        )
        names = page.evaluate(
            "() => [...document.querySelectorAll('#finishStatus .finish-next:not([hidden])')]"
            ".map(b => b.firstChild.textContent)"
        )
        assert names == ["Record next: Script one", "Record next: Script two", "Record next: Script three"], names

        # A second paint (the box polls the edit) never doubles the choices.
        page.wait_for_timeout(9000)
        assert page.locator("#finishStatus .finish-next:not([hidden])").count() == 3

        width = page.viewport_size["width"]
        for b in page.locator("#finishStatus .finish-next:not([hidden])").all():
            box = b.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, "each choice fits the phone"
        shots = os.environ.get("TCE_SHOTS")
        if shots:
            page.screenshot(path=f"{shots}/finish-next-choices.png", full_page=True)

        page.get_by_role("button", name="Record next: Script three").click()
        assert page.locator("#hookViewIdea").inner_text() == "Script three"
        context.close()
        browser.close()
