"""T-29653 (Ziv's call 16-Dec): he pressed Use this hook while a TCE release restarted
the server, and the page said "Request failed with 502" although the hook went on the
video. A restart answers 502 for about 20 seconds; the page waits it out instead.
Real pages and routers on a throwaway SQLite file, headless Chromium at 390x844, the
restart played by answering 502 to the first requests. Synthetic data."""

from __future__ import annotations

import pytest

from tce.api.routers import hooks as hooks_router
from tce.hooks import library
from tests.unit.test_recording_studio_mobile import PHONE, WS
from tests.unit.test_visual_hook_recording_phone import studio  # noqa: F401  (fixture)

pytest.importorskip("playwright.sync_api")

BAD_GATEWAY = "<html><head><title>502 Bad Gateway</title></head><body>nginx</body></html>"


def _launch(pw):
    from playwright.sync_api import Error as PlaywrightError

    try:
        return pw.chromium.launch(headless=True, args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
    except PlaywrightError as exc:  # pragma: no cover
        pytest.skip(f"Chromium is not installed for Playwright: {exc}")


def test_use_this_hook_waits_out_a_restart(studio, tmp_path, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright

    cid = studio["candidate_id"]
    week = hooks_router._week_key()
    fitted = []

    async def fit_existing(sm, ws, target_week, candidate_id, hook_id):
        fitted.append(hook_id)
        await library.set_script(ws, target_week, hook_id, candidate_id, "fitted", "New opening is ready.")

    monkeypatch.setattr(hooks_router.script_fit, "fit_script", fit_existing)
    hits = {"pick": 0, "for": 0}

    def pick_route(route):
        # The first press meets the restart and never reaches TCE; the page looks,
        # finds the hook is not on the video, and presses once more for him.
        hits["pick"] += 1
        if hits["pick"] == 1:
            route.fulfill(status=502, body=BAD_GATEWAY, content_type="text/html")
        else:
            route.fallback()

    def for_route(route):
        # The server is still coming back for the first two looks.
        hits["for"] += 1
        if hits["for"] <= 2:
            route.fulfill(status=502, body=BAD_GATEWAY, content_type="text/html")
        else:
            route.fallback()

    with sync_playwright() as pw:
        browser = _launch(pw)
        context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True, permissions=["camera", "microphone"])
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.wait_for_selector("#hookView:not([hidden])")
        if not page.locator("#visualSettings").evaluate("el => el.open"):
            page.click("#visualSettings > summary")
        page.wait_for_selector("#hookViewVisual:not([hidden])")
        page.route("**/api/v1/hooks/*/pick", pick_route)
        page.route("**/api/v1/hooks/for/**", for_route)
        said = []
        page.expose_function("tceSaid", lambda text: said.append(text))
        page.evaluate("""() => new MutationObserver(() => window.tceSaid(document.getElementById('hookViewVisualState').textContent))
            .observe(document.getElementById('hookViewVisualState'), { childList: true, characterData: true, subtree: true })""")

        page.tap("#hookViewVisualUse")
        page.wait_for_function("document.getElementById('hookViewVisual').hidden", timeout=45000)

        on_video = library.for_video(WS, week, cid)
        assert [h["id"] for h in on_video] and on_video[0]["chosen_by"] == "owner", on_video
        assert len(on_video) == 1 and fitted == [on_video[0]["id"]], (on_video, fitted)
        assert hits["pick"] == 2 and hits["for"] >= 3, hits
        assert not any("502" in text or "Request failed" in text for text in said), said
        assert "TCE is updating. Still putting the hook on, one moment." in said, said
        assert "502" not in page.locator("body").inner_text()
        page.screenshot(path=str(tmp_path / "after-restart-390.png"), full_page=True)
        assert not errors, errors
        browser.close()
