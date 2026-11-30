"""An actual creator upload, preview and resume through the studio interface."""

import os
from pathlib import Path

import pytest

from tce.hooks import catalog
from tests.unit.test_visual_hook_recording_phone import studio  # noqa: F401

playwright_api = pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize("width", [390, 1280])
def test_make_upload_preview_reopen(studio, width, monkeypatch):
    from tce.api import dashboard

    async def workspace_enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", workspace_enabled)
    sample = Path(catalog.__file__).parent / "studio_source" / "pinwheel.mp4"
    with playwright_api.sync_playwright() as playwright:
        kwargs = {"channel": "msedge"} if os.name == "nt" else {}
        browser = playwright.chromium.launch(headless=True, **kwargs)
        try:
            page = browser.new_page(viewport={"width":width, "height":844})
            problems = []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.on("response", lambda r: problems.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            page.goto(studio["base"] + "/make")
            try:
                page.wait_for_selector('[data-do="clip-mode"]', timeout=12000)
            except playwright_api.TimeoutError:
                pytest.fail(f"Make did not load. {' '.join(page.locator('body').inner_text().split())[-1800:]} {problems}")
            question = "What makes this pinwheel spin?"
            if width == 390:
                topic = "How to make a paper pinwheel spin"
                page.get_by_role("button", name="I have a clip").click()
                page.locator("[data-file]").set_input_files(str(sample))
                page.locator("[data-topic]").fill(topic)
                page.get_by_role("button", name="Use this clip").click()
            else:
                topic = "What makes a paper pinwheel spin?"
                page.get_by_role("button", name="Try a practice clip").click()
            select = page.locator("[data-opening-select]")
            select.wait_for()
            assert page.get_by_text(topic, exact=True).first.is_visible()
            if width == 390:
                select.select_option("comment-answer")
                page.locator('[name="comment"]').fill(question)
            else:
                assert select.input_value() == "comment-answer"
                assert page.locator('[name="comment"]').input_value() == question
            page.get_by_role("button", name="Preview on my clip").click()
            page.wait_for_selector("[data-audition] video", timeout=90000)
            page.wait_for_function("() => [...document.querySelectorAll('[data-audition] video')].every(v => v.readyState >= 1 && v.videoWidth > 0)")
            assert page.locator("[data-audition] video").count() == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            page.get_by_role("button", name="Edit without captions").click()
            keep = page.get_by_role("button", name="Keep this cut")
            try:
                keep.wait_for(timeout=120000)
            except playwright_api.TimeoutError:
                pytest.fail("Cut did not render: " + " ".join(page.locator("body").inner_text().split())[-2000:])
            assert "Opening applied" in page.locator("body").inner_text()
            keep.click()
            page.get_by_text("Kept in my cuts", exact=True).wait_for()
            page.get_by_text("My saved cuts (1)").click()
            download = page.locator('a[href*="/kept/"]').last
            download_url = download.evaluate("link => link.href")
            artifact = page.request.get(download_url)
            assert artifact.ok and b"ftyp" in artifact.body()[:32]
            if folder := os.environ.get("TCE_STUDIO_PROOF_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(folder) / f"make-{width}.png"), full_page=True)
                (Path(folder) / f"comment-answer-{width}.mp4").write_bytes(artifact.body())
                if width == 1280:
                    (Path(folder) / "comment-answer.mp4").write_bytes(artifact.body())
            page.reload()
            page.wait_for_selector("[data-opening-select]")
            assert page.locator("[data-opening-select]").input_value() == "comment-answer"
            assert page.get_by_role("button", name="Apply opening and edit").is_visible()
            assert page.get_by_text("Kept in my cuts", exact=True).is_visible()
            if width == 390:
                from urllib.parse import parse_qs, urlparse
                current = parse_qs(urlparse(page.url).query)["upload"][0]
                target = studio["candidate_id"]
                page.goto(studio["base"] + "/make?candidate=" + target)
                page.get_by_role("button", name="Use an existing clip").click()
                page.locator("[data-existing]").select_option(current)
                page.wait_for_function("new URLSearchParams(location.search).has('upload')")
                reused = parse_qs(urlparse(page.url).query)
                assert reused["candidate"] == [target] and reused["upload"] != [current]
                retry = page.request.post(studio["base"] + f"/api/v1/hooks/studio/candidates/{target}/use-clip/{current}")
                assert retry.ok and retry.json()["id"] == reused["upload"][0]
                assert artifact.body() == page.request.get(download_url).body()
        finally:
            browser.close()
