"""T-26418, Ziv: "Show vidoes of those trending". The Hooks page's Trending this week
list shows each video itself (YouTube's stills, playing in place on a tap) and only
videos in his field, at phone and desktop width. YouTube is stubbed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tce.api.routers import hooks as hooks_router
from tce.hooks import library, trending
from tce.settings import settings
from tests.unit.test_recording_studio_mobile import WS
from tests.unit.test_trends_more_and_in_field import FIELD, HIS_SCREENSHOT
from tests.unit.test_visual_hook_recording_phone import studio  # noqa: F401 - the shared fixture

pytest.importorskip("playwright.sync_api")

PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cf000000040001f61738550000000049454e44ae426082"
)
SIZES = (("390", {"width": 390, "height": 844}, True), ("1280", {"width": 1280, "height": 900}, False))

MEASURE = """
() => {
  const r = (el) => el.getBoundingClientRect();
  const items = [...document.querySelectorAll('.hook-trend')];
  const nav = document.getElementById('bottomNav');
  return {
    said: (document.getElementById('hookTrendingSaid') || {}).textContent || '',
    ids: items.map((li) => li.dataset.trend),
    plays: items.map((li) => !!li.querySelector('[data-hook-trend-play]')),
    widths: items.map((li) => Math.round(r(li.querySelector('.trend-play, .trend-video')).width)),
    beside: items.every((li) => { const t = li.querySelector('.trend-play'); const a = li.querySelector('a');
      return !t || (r(a).left >= r(t).right && r(a).top < r(t).bottom); }),
    firstLoaded: [...items[0].querySelectorAll('.trend-play img')].every((i) => i.complete && i.naturalWidth > 0),
    titlesNewTab: items.every((li) => li.querySelector('a').target === '_blank'),
    overflowX: document.documentElement.scrollWidth > innerWidth + 1,
    inside: items.every((li) => r(li).right <= innerWidth + 1),
    smallest: Math.min(...items.flatMap((li) => [...li.querySelectorAll('a, span:not(.trend-play-badge), button')])
      .filter((e) => r(e).width).map((e) => parseFloat(getComputedStyle(e).fontSize))),
    video: (document.querySelector('iframe.hook-trend-video') || {}).src || null,
    navTop: nav ? r(nav).top : null,
  };
}
"""


def test_trending_list_shows_each_video_in_his_field_and_plays_it(studio, tmp_path, monkeypatch):  # noqa: F811
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    from tce.api import dashboard

    out = Path(os.environ.get("TCE_PROOF_DIR") or tmp_path)
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "youtube_api_key", "k")
    monkeypatch.setattr(settings, "youtube_key_files", "")
    rows = HIS_SCREENSHOT + FIELD

    async def search(_key, _query):
        return [r["video_id"] for r in rows]

    async def stats(_self, ids):
        return [{**r, "views": 5000 - n, "views_per_hour": 90 - n, "hours_old": 20} for n, r in enumerate(rows)]

    async def lineup(_sm, _ws):
        return {"primary": [], "reserve": []}

    async def enabled():
        return True

    monkeypatch.setattr(trending, "_search_shorts", search)
    monkeypatch.setattr(trending.YouTubeDemandService, "fetch_video_stats", stats)
    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    monkeypatch.setattr(hooks_router, "_lineup", lineup)

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except PlaywrightError as exc:  # pragma: no cover
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        for name, viewport, mobile in SIZES:
            library.write_store(WS, {"favorites": [], "weeks": {}})
            context = browser.new_context(viewport=viewport, device_scale_factor=2, is_mobile=mobile, has_touch=mobile)
            context.route("https://i.ytimg.com/**", lambda route: route.fulfill(body=PIXEL, content_type="image/png"))
            context.route("https://www.youtube-nocookie.com/**",
                          lambda route: route.fulfill(body="<p>player</p>", content_type="text/html"))
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{studio['base']}/hooks")
            # 15-Dec (QC): trending videos sit on the Hooks page's Research tab.
            page.locator('[data-studio-tab="research"]').click()
            page.wait_for_selector("[data-hook-trending='look']")
            page.click("[data-hook-trending='look']")
            page.wait_for_selector(".hook-trend [data-hook-trend-play]")
            page.evaluate("document.querySelector('.hook-trend').scrollIntoView({block: 'start'})")
            page.wait_for_function("[...document.querySelectorAll('.hook-trend')[0].querySelectorAll('.trend-play img')]"
                                   ".every((i) => i.complete && i.naturalWidth > 0)", timeout=10000)
            m = page.evaluate(MEASURE)
            page.screenshot(path=str(out / f"hooks-trending-{name}.png"))
            assert m["ids"] == ["k1", "k2", "k3"], m  # none of his three football videos
            assert m["said"].startswith("3 short videos in your field"), m
            assert all(m["plays"]) and m["firstLoaded"] and m["titlesNewTab"], m
            assert all(0 < w <= 100 for w in m["widths"]), m
            assert m["beside"], m  # the tile sits beside its title, not above it
            assert not m["overflowX"] and m["inside"] and m["smallest"] >= 15, m
            page.click(".hook-trend [data-hook-trend-play]")
            page.wait_for_selector("iframe.hook-trend-video")
            m = page.evaluate(MEASURE)
            assert m["video"].startswith("https://www.youtube-nocookie.com/embed/k1?"), m
            assert not m["overflowX"], m
            page.screenshot(path=str(out / f"hooks-trending-playing-{name}.png"))
            assert not errors, errors
            context.close()
        browser.close()
