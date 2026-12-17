"""The gear says Settings, and the recording page is called Record.

14-Dec, James on the new-client test: Settings was reached only by a blue gear with no
word on it, and the recording page was titled "Walking studio", a name nobody had told
him. The gear now carries the word, and the page uses the name on the bottom bar.

Rendered the way test_buttons_clear_of_bars does: the page's own HTML and CSS in
headless Chromium, no server, at the narrowest phone width we test.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"


def _page_html(page_file: str) -> str:
    html = (API / page_file).read_text(encoding="utf-8")
    html = re.sub(r'<link rel="stylesheet" href="([a-z0-9.-]+\.css)"[^>]*>',
                  lambda m: "<style>" + (API / m.group(1)).read_text(encoding="utf-8") + "</style>", html)
    return re.sub(r'<script src="[^"]+"[^>]*></script>', "", html)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True)
        except PlaywrightError as exc:  # pragma: no cover
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        yield b
        b.close()


@pytest.mark.parametrize("width", [360, 390, 1280])
def test_the_gear_is_named_settings_and_fits_the_top_bar(browser, width):
    context = browser.new_context(viewport={"width": width, "height": 800}, device_scale_factor=2)
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    page.set_content(_page_html("workspace.html"), wait_until="domcontentloaded")
    # The longest title the bar shows on a phone.
    page.evaluate("""() => {
        const id = document.querySelector('.topbar .identity');
        id.querySelector('strong').textContent = 'Topics';
        id.querySelector('span').textContent = '11 ideas best matches';
    }""")
    got = page.evaluate("""() => {
        const a = document.querySelector('.settings-link'), r = a.getBoundingClientRect();
        const id = document.querySelector('.topbar .identity').getBoundingClientRect();
        const bar = document.querySelector('.topbar').getBoundingClientRect();
        return {text: a.innerText.trim(), label: a.getAttribute('aria-label'), title: a.title, left: r.left, right: r.right, top: r.top, bottom: r.bottom,
                idRight: id.right, barTop: bar.top, barBottom: bar.bottom,
                sideways: document.documentElement.scrollWidth > window.innerWidth};
    }""")
    context.close()
    # 15-Dec (QC, Ziv): the gear alone, no word; still named Settings for the screen reader
    # and on hover.
    assert got["text"] == "\u2699" and got["label"] == "Settings" and got["title"] == "Settings", got
    assert got["right"] <= width and got["left"] >= got["idRight"], got  # whole, beside the title
    assert got["top"] >= got["barTop"] and got["bottom"] <= got["barBottom"], got
    assert not got["sideways"], got


def test_the_recording_page_is_called_record():
    html = (API / "recording.html").read_text(encoding="utf-8")
    assert '<strong id="studioName">Record</strong>' in html
    assert "Walking studio" not in html
