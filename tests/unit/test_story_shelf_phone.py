"""An isolated owner workspace and real Chromium MediaRecorder, using a fake camera."""

import os
import shutil
from pathlib import Path

import pytest

from tce.api import dashboard
from tce.settings import settings
from tce.hooks.story_catalog import story
from tests.unit.test_recording_studio_mobile import WS
from tests.unit.test_visual_hook_recording_phone import studio  # noqa: F401


def _clip(page):
    # Wait for actual encoded camera time even when parallel renders load the host.
    page.wait_for_function(
        """() => {
            const video = document.querySelector('.story-camera video');
            const frames = video.getVideoPlaybackQuality().totalVideoFrames;
            if (!video.dataset.first) {
                video.dataset.first = String(frames);
                video.dataset.start = String(video.currentTime);
            }
            return frames - Number(video.dataset.first) >= 8 &&
                   video.currentTime - Number(video.dataset.start) >= 1.75;
        }""",
        timeout=30000,
    )


def _small_camera(page):
    # Chromium still records a real stream. Bound the synthetic sensor on CI.

    page.add_init_script("""
        const devices = navigator.mediaDevices;
        if (devices) {
            const original = devices.getUserMedia.bind(devices);
            devices.getUserMedia = opts => original({
                ...opts, video: {width: {ideal: 320}, height: {ideal: 240}}
            });
        }
    """)


@pytest.mark.parametrize("width", [390, 1280])
def test_story_shelf(studio, width, monkeypatch, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("The recording test needs ffmpeg and ffprobe")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    out = Path(os.environ.get("TREND_QA_SHOTS", tmp_path))
    out.mkdir(exist_ok=True, parents=True)
    with pw.sync_playwright() as engine:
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
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        _small_camera(page)
        page.set_default_timeout(30000)
        base = studio["base"] + "/trends#storytelling"
        dialog = page.locator("[data-story-dialog]")

        def tap(action):
            dialog.locator(f'[data-story="{action}"]').click()

        def snap(label):
            page.screenshot(path=str(out / f"story-{label}-{width}.png"))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            if dialog.is_visible():
                assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth+1")
                assert dialog.locator(".story-body").evaluate(
                    "el => el.scrollWidth <= el.clientWidth+1"
                )

        def capture(expected):
            page.wait_for_selector('[data-story="record"]:enabled')
            assert expected in dialog.inner_text()
            tap("record")
            page.wait_for_selector('[data-story="stop"]')
            _clip(page)
            with page.expect_response("**/takes/*", timeout=30000) as upload:
                tap("stop")
            assert upload.value.status == 200, upload.value.text()
            assert upload.value.request.post_data_buffer
            page.wait_for_selector('[data-story="stop"]', state="detached")

        try:
            page.goto(base)
            page.wait_for_selector("[data-story-pick]")
            assert page.locator("[data-story-pick]").count() == 3
            snap("featured")
            page.locator("[data-story-filter]").select_option("all")
            assert page.locator("[data-story-pick]").count() == 28
            page.locator("[data-story-find]").fill("both sides")
            page.locator('[data-story-pick="two-role-sale"]').click()
            dialog.locator(".story-details summary").click()
            assert (
                dialog.locator(".story-links a").first.get_attribute("href").startswith("https://")
            )
            if dialog.locator("[data-story-topic]").count():

                def rewrite(route):
                    assert route.request.post_data_json["topic"] == "A sample wedding"
                    assert route.request.post_data_json["format_id"] == "two-role-sale"
                    route.fulfill(
                        json={"lines": ["My example", *story("two-role-sale")["lines"][1:]]}
                    )

                page.route("**/storytelling/adapt", rewrite)
                dialog.locator("[data-story-topic]").fill("A sample wedding")
                tap("adapt")
                page.get_by_text("My example", exact=True).wait_for()
            tap("adjust")
            line = "Can we do the music ourselves?"
            dialog.locator("textarea").first.fill(line)
            tap("apply")
            assert dialog.locator(".story-lines li span").first.inner_text() == line
            snap("lines")
            tap("start")
            tap("next")
            page.wait_for_selector('[data-story="record"]:enabled')
            assert dialog.locator(".story-cue").inner_text() == line
            snap("record")
            capture("Buyer")
            tap("back")
            capture("Buyer")
            tap("close")
            page.reload()
            page.locator('[data-story-pick="two-role-sale"]').click()
            page.wait_for_selector('[data-story="record"]:enabled')
            assert dialog.locator(".story-cue").inner_text() != line
            capture("Buyer")
            capture("Silent reaction")
            assert "jacket" in dialog.locator(".story-cue").inner_text()
            snap("change")
            tap("next")
            capture("Say this aloud")
            capture("Say this aloud")
            assert dialog.locator(".story-clips li").count() == 5
            snap("review")
            tap("finish")
            page.wait_for_selector(".story-output, .story-error", timeout=110000)
            assert dialog.locator(".story-output").count() == 1, dialog.inner_text()
            page.wait_for_function("document.querySelector('.story-output').readyState > 0")
            assert dialog.locator(".story-output").evaluate(
                "v => v.videoWidth > 0 && v.duration > 0"
            )
            dialog.locator(".story-output").evaluate("v => {v.muted = true; return v.play()}")
            page.wait_for_function("document.querySelector('.story-output').currentTime > .25")
            dialog.locator(".story-output").evaluate("v => v.pause()")
            snap("ready")
            with page.expect_download() as result:
                dialog.get_by_text("Download MP4", exact=True).click()
            assert result.value.path().stat().st_size > 1024
            tap("close")
            page.locator("[data-story-filter]").select_option("saved")
            assert page.locator("[data-story-pick]").count() == 1
            assert not errors, errors
        except Exception:
            page.screenshot(path=str(out / f"story-failure-{width}.png"))
            print("Owner shelf", ascii(page.locator("body").inner_text()[:1000]), errors)
            raise
        finally:
            ctx.close()
            browser.close()


def test_story_speech_silent_and_targets(studio, monkeypatch, tmp_path):
    """Preview and capture use different visual languages for speech and directions."""
    pw = pytest.importorskip("playwright.sync_api")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    out = Path(os.environ.get("TREND_QA_SHOTS", tmp_path))
    out.mkdir(exist_ok=True, parents=True)
    with pw.sync_playwright() as engine:
        try:
            browser = engine.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except pw.Error as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        page = browser.new_page(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            permissions=["camera", "microphone"],
        )
        page.route("https://**/*", lambda route: route.abort())
        _small_camera(page)
        page.set_default_timeout(24000)
        dlg = page.locator("[data-story-dialog]")

        def button(action):
            return dlg.locator(f'[data-story="{action}"]')

        def shot(label):
            page.screenshot(path=str(out / f"story-{label}-390.png"))
            assert dlg.locator(".story-body").evaluate("el=>el.scrollWidth <= el.clientWidth+1")

        try:
            page.goto(studio["base"] + "/trends#storytelling")
            page.locator('[data-story-pick="two-role-sale"]').click()
            assert dlg.locator(".story-lines q").count() == 4
            assert dlg.locator(".story-instruction q").count() == 0
            assert "Say this aloud" in dlg.inner_text()
            shot("quoted")
            button("start").click()
            button("next").wait_for()
            assert "Do this silently" in dlg.inner_text()
            assert dlg.locator("q").count() == 0
            shot("silent")
            button("next").click()
            page.wait_for_selector('[data-story="record"]:enabled')
            assert "Acting note" in dlg.inner_text()
            assert dlg.locator(".story-cue q").evaluate(
                "q => getComputedStyle(q, '::before').content === 'open-quote' && getComputedStyle(q).quotes.includes('\\u201c')"
            )
            assert dlg.locator(".story-instruction q").count() == 0
            shot("quoted-cue")
            button("close").click()
            page.locator('[data-story-pick="good-better-best"]').click()
            button("start").click()
            button("next").click()
            page.wait_for_selector('[data-story="record"]:enabled')
            assert dlg.locator(".story-targets span").all_inner_texts() == [
                "Good",
                "Better",
                "Best",
            ]
            if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                button("record").click()
                _clip(page)
                button("stop").click()
                page.wait_for_selector(".story-targets .current", timeout=30000)
                assert dlg.locator(".story-targets .current").inner_text() == "Good"
                page.wait_for_selector('[data-story="record"]:enabled')
                shot("targets")
            button("close").click()
        finally:
            browser.close()
