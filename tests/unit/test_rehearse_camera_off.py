"""Rehearsing with the camera and microphone off (14-Dec-2026).

Two places: the storytelling shelf ("Rehearse first", the 28 formats) and the Record
studio ("Rehearse first"). Both walk the lines cue by cue and must never ask the
browser for the camera or the microphone. T-29311 (15-Dec-2026, Ziv): in the Record
studio practice mode is for trend videos only, one cue per step of the trend with
its own on-camera lines; a regular video has no practice button. Real pages and routers on a
throwaway SQLite file, headless Chromium at phone and desktop width. Synthetic data.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tce.api import dashboard
from tce.api.routers import hooks as hooks_router
from tce.hooks import format_library, formats
from tce.settings import settings
from tests.unit.test_recording_studio_mobile import WS
from tests.unit.test_visual_hook_recording_phone import _open, studio  # noqa: F401

GBB = formats.GOOD_BETTER_BEST
LINES = {
    "open": "Three ways to plan a course.",
    "good": "Good: a list of topics.",
    "better": "Better: one lesson a week, each with a task.",
    "best": "Best: a plan built from what your students ask.",
    "close": "I use the last one for every course.",
}
# T-29310: a five-line script (one round) is still good, better, best: the steps it says.
STEPS = format_library.spoken_steps(GBB, LINES)
API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"
NODE = shutil.which("node")


def _cues(model, phrases):
    source = (API / "recording.js").read_text(encoding="utf-8")
    fn = re.search(r"^function trendRehearsalCues\(.*?^\}\r?$", source, re.M | re.S).group(0)
    script = fn + f"\nprocess.stdout.write(JSON.stringify(trendRehearsalCues({json.dumps(model)}, {json.dumps(phrases)})));"
    return json.loads(subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30).stdout)


def _model(written):
    steps = [{"title": s.label, "say": LINES[s.id] if written else s.does, "guide": not written,
              "coach": list(s.coach), "screen": s.screen} for s in STEPS]
    return {"show": True, "id": GBB.id, "title": GBB.name, "written": written, "steps": steps}


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_practice_cues_are_the_trends_own_steps_and_nothing_without_a_trend():
    # No trend on the video: no cues, so no practice button.
    assert _cues(None, ["A line."]) == []
    assert _cues({"show": False, "steps": []}, ["A line."]) == []
    # Script written: each step says its line and carries its own on-camera lines.
    cues = _cues(_model(True), ["Whole one.", "Whole two."])
    assert [c["title"] for c in cues] == [s.label for s in STEPS] + ["The whole script"]
    for cue, step in zip(cues, STEPS):
        assert cue["lines"] == [LINES[step.id]] and cue["coach"] == list(step.coach) and not cue["guide"]
    # The last screen is the script he reads on Record, never the edit's words.
    assert cues[-1]["final"] and cues[-1]["lines"] == ["Whole one.", "Whole two."] and cues[-1]["coach"] == []
    assert not any("On screen" in line or "big letters" in line for c in cues for line in c["lines"] + c["coach"])
    # No prompter script yet: the whole script is the trend's own lines in order.
    assert _cues(_model(True), [])[-1]["lines"] == [LINES[s.id] for s in STEPS]
    # Before the trend's script is written: what each line does, nothing in quotes,
    # the on-camera lines still there, and no whole-script screen to read.
    guide = _cues(_model(False), [])
    assert len(guide) == len(STEPS) and not any(c.get("final") for c in guide)
    assert all(c["lines"] == [] and c["guide"] == s.does and c["coach"] == list(s.coach) for c, s in zip(guide, STEPS))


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
def test_a_regular_video_has_no_practice_mode(studio, width):
    with pw.sync_playwright() as engine:
        browser, page = _browser(engine, width)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            _open(page, studio["base"], studio["candidate_id"])
            page.wait_for_selector("#reader q, #reader p, #reader li")
            page.wait_for_timeout(800)
            assert page.locator("#trendFormat").is_hidden()
            assert page.locator("#rehearseOpen").count() == 0
            assert page.locator("#rehearseSheet").is_hidden()
            assert errors == []
        finally:
            browser.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_a_trend_video_practices_each_step_with_the_trends_own_instructions(studio, width):
    cid = studio["candidate_id"]
    week = hooks_router._week_key()
    lineup = {"primary": [{"candidate_id": cid, "title": "Plan the course", "filmed": False}], "reserve": []}
    asyncio.run(format_library.pick(WS, week, GBB.id, lineup, cid))
    asyncio.run(format_library.set_script(WS, week, GBB.id, cid, {"state": "approved", "lines": LINES, "detail": "x"}))
    with pw.sync_playwright() as engine:
        browser, page = _browser(engine, width)
        # The trend's own step cards open once by themselves; seen already here.
        page.add_init_script(f"localStorage.setItem('tce-format-seen-{cid}-{GBB.id}', '1');")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            _open(page, studio["base"], cid)
            # The studio itself may start the camera preview when a video opens
            # (recording.js, "the camera first"); the rehearsal must add no ask of its own.
            page.wait_for_timeout(1500)
            assert page.locator("#trendFormat").is_visible()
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
            for _ in range(20):
                coach_box = page.locator("#rehearseCoachBox")
                cues.append(
                    {
                        "title": page.locator("#rehearseTitle").inner_text(),
                        "mode": page.locator("#rehearseMode").inner_text(),
                        "lines": page.locator("#rehearseCue q").all_inner_texts(),
                        "coach": page.locator("#rehearseCoach li").all_inner_texts() if coach_box.is_visible() else [],
                        "label": coach_box.inner_text().upper() if coach_box.is_visible() else "",
                    }
                )
                assert sheet.evaluate("s => s.scrollWidth <= s.clientWidth + 1")
                if os.environ.get("TCE_PROOF_DIR"):
                    page.screenshot(path=str(Path(os.environ["TCE_PROOF_DIR"]) / f"practice-{len(cues)}-{width}.png"))
                if page.locator("#rehearseNext").inner_text().strip().upper() == "DONE":
                    break
                page.locator("#rehearseNext").click()
            else:
                pytest.fail("the rehearsal never reached the whole script")

            # One cue per step of the trend: its line in quotes, its own on-camera lines.
            assert len(cues) == len(STEPS) + 1, cues
            for k, (cue, step) in enumerate(zip(cues, STEPS)):
                assert cue["title"] == step.label, cue
                assert cue["mode"].upper() == f"SAY THIS ALOUD · CUE {k + 1} OF {len(STEPS)}", cue
                assert cue["lines"] == [LINES[step.id]], cue
                assert cue["coach"] == list(step.coach) and cue["label"].startswith("ON CAMERA"), cue
            # The edit's words (titles, captions) are never in what he practices.
            assert not any("big letters" in t or "On screen" in t for c in cues for t in c["lines"] + c["coach"])
            # The last screen: the whole script in order, no on-camera list.
            assert cues[-1]["mode"].upper().startswith("SAY IT ALL") and cues[-1]["lines"] and cues[-1]["coach"] == []

            page.keyboard.press("Escape")
            assert sheet.is_hidden()
            assert page.evaluate("window.__mediaAsks") == before
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert errors == []
        finally:
            browser.close()
