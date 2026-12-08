"""A calmer studio on a phone: one Aa button instead of nine. Synthetic data.

8-Dec (James, phone screenshot, a take paused, swapped and words over the video):
"can't we make the settings less chaotic? ... it's so like stuffed in". Nine buttons
stood down the right edge (A+, size, A-, moon, sun, auto-scroll, speed + and -) and
two more in the top bar (swap, words over the video).

Now, pressed for real at 390x844:
- the right edge holds one Aa button; text size, background and auto-scroll open
  from it in a labelled panel, and close on Aa again or a tap on the words;
- while he is talking the top bar is Points and Full script only; swap and words
  over the video come back when he pauses. Aa stays: mid-take is when he resizes
  the words (29-Sep), so the text size row shows in the panel then.
"""

from __future__ import annotations

import pytest

from tests.unit.test_recording_one_record_button import _shots, _stop
from tests.unit.test_recording_studio_mobile import studio  # noqa: F401 - fixture
from tests.unit.test_recording_studio_walk_safety import LANDSCAPE_CAMERA, _record, _studio_page

pytest.importorskip("playwright.sync_api")

# Every drawn button in the right-hand rail and the top bar.
SHOWN_JS = """(selector) => [...document.querySelectorAll(selector)].filter((el) => {
  const r = el.getBoundingClientRect();
  return getComputedStyle(el).display !== 'none' && r.width > 0 && r.height > 0;
}).map((el) => el.id || el.textContent.trim())"""

TAPPABLE_JS = """(id) => {
  const el = document.getElementById(id);
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return r.width > 0 && !!hit && el.contains(hit);
}"""

SETTINGS = ["shadeLighter", "shadeDarker", "scrollToggle"]
SIZE = ["textSmaller", "textBigger"]


def _rail(page):
    return page.evaluate(SHOWN_JS, ".size-rail button")


def _top_bar(page):
    return page.evaluate(SHOWN_JS, ".reader-main > .tabs button")


def _panel_open(page):
    return page.evaluate("() => !document.getElementById('readerSettings').hidden")


@pytest.mark.parametrize("layout", ["words-top", "swapped", "over-video", "swapped-over-video"])
def test_one_aa_button_holds_the_reader_settings(studio, tmp_path, layout):  # noqa: F811
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    with sync_playwright() as pw:
        browser, context, page = _studio_page(pw, studio["base"], LANDSCAPE_CAMERA)
        if "swapped" in layout:
            page.click("#flipLayoutButton")
        if "over-video" in layout:
            page.click("#overlayButton")

        # Before a take: one button on the right, the settings tucked away.
        assert _rail(page) == ["readerSettingsButton"], f"{layout}: the rail is not just Aa: {_rail(page)}"
        for bid in SETTINGS + SIZE:
            assert page.locator(f"#{bid}").is_hidden(), f"{layout}: {bid} shows with the panel closed"
        assert _top_bar(page) == ["pointsTab", "scriptTab", "flipLayoutButton", "overlayButton"]

        page.click("#readerSettingsButton")
        assert _panel_open(page)
        assert page.get_attribute("#readerSettingsButton", "aria-expanded") == "true"
        for bid in SETTINGS:
            assert page.evaluate(TAPPABLE_JS, bid), f"{layout}: {bid} cannot be tapped in the panel"
        page.screenshot(path=str(shots / f"calm-{layout}-1-panel.png"))
        # The settings still work from the panel, and it stays open while he uses them.
        page.click("#shadeDarker")
        assert page.get_attribute(".reader-shell", "data-shade") == "1"
        assert _panel_open(page)
        page.click("#shadeLighter")
        # Aa again closes it; so does a tap on the words.
        page.click("#readerSettingsButton")
        assert not _panel_open(page)
        page.click("#readerSettingsButton")
        page.click("#reader", position={"x": 40, "y": 40})
        assert not _panel_open(page), f"{layout}: a tap on the words left the panel open"

        # While he talks: Points and Full script only on top, Aa still on the right.
        _record(page, 2)
        assert _top_bar(page) == ["pointsTab", "scriptTab"], f"{layout}: {_top_bar(page)}"
        assert _rail(page) == ["readerSettingsButton"]
        page.screenshot(path=str(shots / f"calm-{layout}-2-talking.png"))
        page.click("#readerSettingsButton")
        for bid in SIZE:
            assert page.evaluate(TAPPABLE_JS, bid), f"{layout}: {bid} cannot be tapped mid-take"
        before = page.evaluate("() => document.getElementById('textSizeValue').textContent")
        page.click("#textBigger")
        assert page.evaluate("() => document.getElementById('textSizeValue').textContent") != before
        page.screenshot(path=str(shots / f"calm-{layout}-3-talking-panel.png"))
        page.click("#readerSettingsButton")

        # Paused: swap and words over the video come back.
        page.click("#pauseButton")
        page.wait_for_function("() => document.getElementById('pauseButton').textContent.trim() === 'Resume'")
        assert _top_bar(page) == ["pointsTab", "scriptTab", "flipLayoutButton", "overlayButton"], layout
        for bid in ("flipLayoutButton", "overlayButton", "readerSettingsButton"):
            assert page.evaluate(TAPPABLE_JS, bid), f"{layout} paused: {bid} cannot be tapped"
        page.screenshot(path=str(shots / f"calm-{layout}-4-paused.png"))
        page.click("#pauseButton")
        page.wait_for_function("() => document.getElementById('pauseButton').textContent.trim() === 'Pause'")
        assert _top_bar(page) == ["pointsTab", "scriptTab"], f"{layout} resumed: {_top_bar(page)}"
        _stop(page)
        assert _top_bar(page) == ["pointsTab", "scriptTab", "flipLayoutButton", "overlayButton"], layout
        context.close()
        browser.close()
