"""Rehearsing with the camera and microphone off (14-Dec-2026).

Two places: the storytelling shelf ("Rehearse first", the 28 formats) and the Record
studio ("Rehearse", the weekly script). Both walk the lines cue by cue and must never
ask the browser for the camera or the microphone. Real pages and routers on a
throwaway SQLite file, headless Chromium at phone and desktop width. Synthetic data.
"""

from __future__ import annotations

import pytest

from tce.api import dashboard
from tce.settings import settings
from tests.unit.test_recording_studio_mobile import WS
from tests.unit.test_visual_hook_recording_phone import _open, studio  # noqa: F401

pw = pytest.importorskip("playwright.sync_api")

# Every ask for the camera or the microphone is counted, before any page script runs.
COUNT_MEDIA = """
  window.__mediaAsks = 0;
  const devices = navigator.mediaDevices;
  if (devices && devices.getUserMedia) {
    const original = devices.getUserMedia.bind(devices);
    devices.getUserMedia = (opts) => { window.__mediaAsks += 1; return original(opts); };
  }
"""


def _browser(engine, width):
    try:
        browser = engine.chromium.launch(
            headless=True,
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
        )
    except pw.Error as exc:
        pytest.skip(f"Chromium unavailable: {exc}")
    ctx = browser.new_context(
        viewport={"width": width, "height": 844},
        is_mobile=width < 500,
        has_touch=True,
        permissions=["camera", "microphone"],
    )
    ctx.route("https://**/*", lambda route: route.abort())
    page = ctx.new_page()
    page.add_init_script(COUNT_MEDIA)
    page.set_default_timeout(30000)
    return browser, page


@pytest.mark.parametrize("width", [390, 1280])
def test_story_shelf_rehearsal_never_opens_the_camera(studio, width, monkeypatch):
    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    with pw.sync_playwright() as engine:
        browser, page = _browser(engine, width)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        dialog = page.locator("[data-story-dialog]")
        try:
            page.goto(studio["base"] + "/trends#storytelling")
            page.wait_for_selector("[data-story-pick]")
            page.locator("[data-story-filter]").select_option("all")
            page.locator('[data-story-pick="two-role-sale"]').click()
            dialog.locator('[data-story="rehearse"]').click()

            text = dialog.inner_text()
            assert "CAMERA AND MICROPHONE OFF" in text.upper() and "CUE 1 OF" in text.upper()
            seen = []
            for _ in range(40):
                if dialog.locator('[data-story="practice-next"]').count() == 0:
                    break
                seen.append(dialog.locator(".story-stage").inner_text())
                assert dialog.locator(".story-camera, video").count() == 0
                assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                dialog.locator('[data-story="practice-next"]').click()
            else:
                pytest.fail("the rehearsal never reached its last screen")

            # The cues are the format's own: its spoken lines, its silent moves.
            assert any("SAY THIS ALOUD" in s.upper() for s in seen)
            assert any("DO THIS SILENTLY" in s.upper() for s in seen)
            assert any("Can we just use a playlist at our wedding?" in s for s in seen)
            # Last screen: the lines in story order, each with its speaker.
            final = dialog.inner_text()
            assert "STORY ORDER" in final.upper()
            roles = dialog.locator(".story-lines .story-role").all_inner_texts()
            assert [r.upper() for r in roles[:2]] == ["BUYER", "DJ"], roles
            assert dialog.locator('[data-story="start"]').is_visible()

            # Back from the end returns to the last cue; "Back to script" ends it.
            dialog.locator('[data-story="practice-back"]').click()
            assert dialog.locator('[data-story="practice-next"]').is_visible()
            dialog.locator('[data-story="practice-stop"]').click()
            assert dialog.locator('[data-story="rehearse"]').is_visible()

            assert page.evaluate("window.__mediaAsks") == 0
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert errors == []
        finally:
            browser.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_record_studio_rehearsal_walks_the_script_with_the_camera_off(studio, width):
    with pw.sync_playwright() as engine:
        browser, page = _browser(engine, width)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            _open(page, studio["base"], studio["candidate_id"])
            # The studio itself may start the camera preview when a video opens
            # (recording.js, "the camera first"); the rehearsal must add no ask of its own.
            page.wait_for_timeout(1500)
            before = page.evaluate("window.__mediaAsks")
            button = page.locator("#rehearseOpen")
            assert button.is_visible()
            # The button has its own room in the bar under the words.
            hit = button.evaluate(
                "b => { const r = b.getBoundingClientRect();"
                " const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);"
                " return t === b || b.contains(t); }"
            )
            assert hit
            # With the Aa panel open, a tap on the button only puts the panel away
            # (test_recording_calmer_controls taps the top of the words to close it).
            page.click("#readerSettingsButton")
            assert page.locator("#readerSettings").is_visible()
            page.click("#reader", position={"x": 40, "y": 40})
            assert page.locator("#readerSettings").is_hidden()
            assert page.locator("#rehearseSheet").is_hidden()
            button.click()
            sheet = page.locator("#rehearseSheet")
            assert sheet.is_visible()
            # Honest either way: "off" only when no camera track is live, else "nothing is recorded".
            kicker = page.locator("#rehearseKicker").inner_text().upper()
            live = page.evaluate(
                "[...document.querySelectorAll('video')].some(v => v.srcObject && v.srcObject.getVideoTracks().some(t => t.readyState === 'live'))"
            )
            assert kicker.endswith(
                "NOTHING IS RECORDED" if live else "CAMERA AND MICROPHONE OFF"
            ), (kicker, live)
            assert sheet.evaluate(
                "s => { const r = s.getBoundingClientRect();"
                " return r.top <= 0 && r.height >= innerHeight - 1; }"
            )

            cues = []
            for _ in range(60):
                cues.append(
                    {
                        "mode": page.locator("#rehearseMode").inner_text(),
                        "lines": page.locator("#rehearseCue q").all_inner_texts(),
                    }
                )
                assert sheet.evaluate("s => s.scrollWidth <= s.clientWidth + 1")
                if page.locator("#rehearseNext").inner_text().strip().upper() == "DONE":
                    break
                page.locator("#rehearseNext").click()
            else:
                pytest.fail("the rehearsal never reached the whole script")

            assert len(cues) >= 2
            assert all(c["lines"] for c in cues)
            assert cues[0]["mode"].upper().startswith("SAY THIS ALOUD")
            # The last screen is every line in order, which is every cue's lines joined.
            spoken = [line for c in cues[:-1] for line in c["lines"]]
            assert cues[-1]["lines"] == spoken

            page.keyboard.press("Escape")
            assert sheet.is_hidden()
            assert page.evaluate("window.__mediaAsks") == before
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert errors == []
        finally:
            browser.close()
