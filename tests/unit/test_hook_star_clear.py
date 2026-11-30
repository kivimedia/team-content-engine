"""The favorite star never covers a hook's title (30-Nov-2026).

On the team call of 30 November Ziv said of the Hooks page on a computer: "the star is in
the way of the headline of the hook, and that's bad." Phones were fine. The page is at most
860px wide, and from a 1080px window up the grid made three columns, which left each title a
41px box beside the 44px star, so every title ran under it.
"""

from __future__ import annotations

import pytest

from tests.unit.test_hook_library import store  # noqa: F401 - the shared fixture

STAR_CLEAR = """
() => [...document.querySelectorAll('.hook-grid .hook-card')].map((card) => {
  const h = card.querySelector('h3'), star = card.querySelector('.star');
  const range = document.createRange(); range.selectNodeContents(h);
  const textRight = [...range.getClientRects()].reduce((m, r) => Math.max(m, r.right), 0);
  return {name: h.textContent, textRight: Math.round(textRight),
          starLeft: Math.round(star.getBoundingClientRect().left),
          overflow: h.scrollWidth > h.clientWidth + 1};
})
"""


def _page(pw, client, width):
    from playwright.sync_api import Error as PlaywrightError

    try:
        browser = pw.chromium.launch(headless=True)
    except PlaywrightError as exc:  # pragma: no cover
        pytest.skip(f"Chromium is not installed for Playwright: {exc}")
    context = browser.new_context(viewport={"width": width, "height": 900}, device_scale_factor=1)

    def answer(route):
        req = route.request
        path = req.url.split("://", 1)[1].split("/", 1)[1]
        got = client.request(req.method, "/" + path, content=req.post_data_buffer)
        headers = {k: v for k, v in got.headers.items() if k.lower() not in ("content-length", "content-encoding")}
        route.fulfill(status=got.status_code, headers=headers, body=got.content)

    context.route("http://tce.test/**", answer)
    return browser, context.new_page()


@pytest.mark.parametrize("width", [390, 768, 1080, 1280, 1440])
def test_no_hook_title_runs_under_its_star(store, monkeypatch, width):  # noqa: F811
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

    from tce.api import dashboard
    from tests.unit.test_hook_library import _client

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    client = _client(monkeypatch, store)
    client.app.include_router(dashboard.router)
    with sync_playwright() as pw:
        browser, page = _page(pw, client, width)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("http://tce.test/hooks")
        page.wait_for_selector(".hook-grid .hook-card .star")
        cards = page.evaluate(STAR_CLEAR)
        browser.close()
    assert len(cards) == 18, len(cards)  # a page with no cards must not pass
    under = [c for c in cards if c["overflow"] or c["textRight"] > c["starLeft"] - 2]
    assert not under, f"{len(under)} of {len(cards)} titles run under the star at {width}px: {under[:3]}"
    assert not errors, errors
