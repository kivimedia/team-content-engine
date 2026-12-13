"""Phone-width proof of T-28433 (Ziv's call 10-Dec): a video with no visual hook gets one
recommended on the opening step before he records; he can take it, see it with two
others, or say no visual hook on this video, and the studio line says which. Real pages
and routers on a throwaway SQLite file, headless Chromium at 390x844. Synthetic data."""

from __future__ import annotations

import pytest

from tce.api.routers import hooks as hooks_router
from tce.hooks import catalog, library
from tests.unit.test_recording_studio_mobile import PHONE, WS
from tests.unit.test_visual_hook_recording_phone import studio  # noqa: F401  (fixture)

pytest.importorskip("playwright.sync_api")

MEASURE = """
() => {
  const r = (el) => el.getBoundingClientRect();
  const box = document.getElementById('hookViewVisual');
  const shown = [...box.querySelectorAll('span, strong, p, button')].filter((e) => r(e).width);
  return {
    boxShown: !box.hidden && r(box).height > 0,
    name: document.getElementById('hookViewVisualName').textContent,
    why: document.getElementById('hookViewVisualWhy').textContent,
    boxAboveOptions: r(box).bottom <= r(document.getElementById('hookViewOptions')).top + 1,
    smallest: Math.min(...shown.map((e) => parseFloat(getComputedStyle(e).fontSize))),
    shortestButton: Math.min(...[...box.querySelectorAll('button')].map((b) => r(b).height)),
    overflowX: document.documentElement.scrollWidth > innerWidth + 1,
    buttonsInside: [...box.querySelectorAll('button')].every((b) => r(b).right <= innerWidth + 1 && r(b).left >= -1),
  };
}
"""


def _launch(pw):
    from playwright.sync_api import Error as PlaywrightError

    try:
        return pw.chromium.launch(headless=True, args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
    except PlaywrightError as exc:  # pragma: no cover
        pytest.skip(f"Chromium is not installed for Playwright: {exc}")


def _to_step(page, base):
    page.goto(f"{base}/record")
    page.wait_for_selector(".idea-card")
    page.click(".idea-card")
    page.wait_for_selector("#hookView:not([hidden])")


def test_phone_recommends_a_visual_hook_before_recording(studio, tmp_path, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright

    cid = studio["candidate_id"]
    week = hooks_router._week_key()
    fitted = []

    async def fit_existing(sm, ws, target_week, candidate_id, hook_id):
        # no metered writer in a test: the opening is marked written as it stands
        fitted.append(hook_id)
        await library.set_script(ws, target_week, hook_id, candidate_id, "fitted", "New opening is ready.")

    monkeypatch.setattr(hooks_router.script_fit, "fit_script", fit_existing)
    assert library.for_video(WS, week, cid) == []
    with sync_playwright() as pw:
        browser = _launch(pw)
        context = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True, permissions=["camera", "microphone"])
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        _to_step(page, studio["base"])
        if not page.locator("#visualSettings").evaluate("el => el.open"):
            page.click("#visualSettings > summary")
        page.wait_for_selector("#hookViewVisual:not([hidden])")
        m = page.evaluate(MEASURE)
        page.screenshot(path=str(tmp_path / "offer-step-390.png"), full_page=True)
        names = {h.name: h.id for h in catalog.HOOKS}
        assert m["boxShown"] and m["name"] in names and m["why"], m
        assert m["boxAboveOptions"] and not m["overflowX"] and m["buttonsInside"], m
        assert m["smallest"] >= 15 and m["shortestButton"] >= 44, m
        recommended = names[m["name"]]

        # See it and others: its clip, why, two others, and no visual hook
        page.tap("#hookViewVisualMore")
        page.wait_for_selector("#hookOfferSheet:not([hidden])")
        assert page.locator("#hookOfferTitle").inner_text() == m["name"]
        assert page.locator("#hookOfferClip").get_attribute("src") == f"/api/v1/hooks/{recommended}/preview"
        assert page.locator("#hookOfferList button").count() == 2
        page.screenshot(path=str(tmp_path / "offer-sheet-390.png"))
        page.tap("#hookOfferLater")
        page.wait_for_selector("#hookOfferSheet", state="hidden")

        # Use this hook: it goes on the video, the step stops offering, his opening choice stays
        page.tap("#hookViewVisualUse")
        page.wait_for_function("document.getElementById('hookViewVisual').hidden", timeout=30000)
        on_video = library.for_video(WS, week, cid)
        assert [h["id"] for h in on_video] == [recommended] and on_video[0]["chosen_by"] == "owner"
        assert fitted == [recommended]
        assert page.locator("#hookView").is_visible() and page.locator("#hookView .hook-use").count() >= 2
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#visualHook:not([hidden])")
        assert page.locator("#visualHookTitle").inner_text() == m["name"]
        assert not errors, errors
        context.close()

        # No visual hook on this video: saved, said on the step with the way back,
        # and the studio heading gains nothing
        library.write_store(WS, {"favorites": [], "weeks": {}})  # sync: playwright holds the loop
        context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True, permissions=["camera", "microphone"])
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        _to_step(page, studio["base"])
        if not page.locator("#visualSettings").evaluate("el => el.open"):
            page.click("#visualSettings > summary")
        page.wait_for_selector("#hookViewVisual:not([hidden])")
        page.tap("#hookViewVisualNone")
        page.wait_for_function("document.getElementById('hookViewVisualName').textContent === 'No visual hook on this video'")
        assert library.no_visual(WS, cid)
        assert page.locator("#hookViewVisualUse").inner_text() == "Offer me one"
        assert page.locator("#hookViewVisualMore").is_hidden() and page.locator("#hookViewVisualNone").is_hidden()
        page.screenshot(path=str(tmp_path / "offer-off-step-390.png"))
        # a fresh visit still says so (it is saved, not just on this phone)
        page.reload()
        _to_step(page, studio["base"])
        if not page.locator("#visualSettings").evaluate("el => el.open"):
            page.click("#visualSettings > summary")
        page.wait_for_selector("#hookViewVisual:not([hidden])")
        assert page.locator("#hookViewVisualName").inner_text() == "No visual hook on this video"
        # Offer me one: the mark is taken back and the recommendation is back
        page.tap("#hookViewVisualUse")
        page.wait_for_function("document.getElementById('hookViewVisualUse').textContent === 'Use this hook'")
        assert not library.no_visual(WS, cid)
        # The visual settings collapse again, leaving the name beside the preview.
        preview = page.locator("#openingPreviewName").inner_text()
        assert preview in {h.name for h in catalog.HOOKS}
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")
        assert page.locator("#hookOfferSheet").is_hidden() and page.locator("#visualHook").is_visible()
        assert page.locator("#visualHookTitle").inner_text() == preview
        assert not errors, errors
        browser.close()


def test_one_tap_uses_the_previewed_opening_and_keeps_reader_preference(studio, tmp_path):  # noqa: F811
    """Accepting the prepared visual cannot launch a rewrite or lose the chosen line."""
    from playwright.sync_api import sync_playwright

    cid = studio["candidate_id"]
    with sync_playwright() as pw:
        browser = _launch(pw)
        page = browser.new_page(viewport=PHONE, is_mobile=True, has_touch=True, permissions=["camera", "microphone"])
        _to_step(page, studio["base"])
        assert page.locator("#hookView .hook-option:visible").count() == 1
        assert page.locator("#hookView .hook-why:visible").count() == 0
        assert page.locator("#hookView .hook-own:visible").count() == 0
        line = page.locator("#hookView .hook-option:visible .hook-text").inner_text()
        preview = page.locator("#openingPreviewName").inner_text()
        page.click("#openingPreviewPlay")
        page.wait_for_function("document.getElementById('openingPreviewClip').currentTime > 0.01")
        page.wait_for_function("document.getElementById('openingPreviewClip').paused", timeout=7500)
        page.wait_for_selector("#openingPreviewClip", state="hidden")
        assert page.locator("#openingPreviewClip").evaluate("v => v.currentTime") <= 3.6
        assert page.locator("#hookView .hook-option:visible .hook-use").evaluate(
            "b => { const r = b.getBoundingClientRect(); return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === b; }"
        )
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(tmp_path / "one-opening.png"), full_page=True)
        with page.expect_response(lambda r: r.url.endswith("/pick")) as applied:
            page.locator("#hookView .hook-option:visible .hook-use").click()
        assert applied.value.status == 200, applied.value.text()[:260]
        page.wait_for_selector("#studioView:not([hidden])")
        assert page.locator("#scriptTab").get_attribute("aria-selected") == "true"
        assert line in page.locator("#reader").inner_text()
        assert page.locator("#visualHookTitle").inner_text() == preview
        assert page.locator("#visualHookSheet").is_hidden()
        assignments = library.for_video(WS, hooks_router._week_key(), cid)
        assert assignments[0]["script"]["state"] == "fitted"
        page.click("#pointsTab")
        page.reload()
        _to_step(page, studio["base"])
        page.locator("#hookView .hook-option:visible .hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")
        assert page.locator("#pointsTab").get_attribute("aria-selected") == "true"
        page.click("#scriptTab")
        assert line in page.locator("#reader").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
