"""Every button on every TCE screen can be seen whole, never under a menu bar (T-26416).

Ziv, 29-Nov-2026 12:06 Israel, from his phone, on a picture of the Walking studio
opening chooser where "Ask for more openings" sat behind the bottom tab bar: "All
buttons on kmbot and tce must be fully seen and not blocked."

The cause was a rule written for one screen: the Record queue reserved the tab
bar's height, the opening chooser beside it did not, and the room was a fixed
68px guess rather than the bar's real height.

This renders each page's own HTML and CSS in headless Chromium at phone width
(390x844) and desktop width (1280x800), one screen at a time, with a long run of
content so every screen scrolls. For every visible button and link it scrolls the
thing to the middle of the screen the way a thumb would, and fails when any part
of it is still under a fixed or sticky bar (the top bar, the tab bar, the action
bar, the player) or off the screen. A screen that cannot scroll its last button
clear of the tab bar fails here, which is exactly the picture he sent.

Static on purpose: no server, no port, no database, so it runs where loopback is
closed. The page scripts are left out except each page's own inline ones, which
is where the bar measuring lives.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"

VIEWPORTS = {"phone": {"width": 390, "height": 844}, "narrow phone": {"width": 360, "height": 740},
             "desktop": {"width": 1280, "height": 800},
             # Android "large text": the tab bar's labels wrap and the bar outgrows the old 68px guess.
             "phone with large text": {"width": 390, "height": 844}}
LARGE_TEXT = "document.documentElement.style.fontSize = '24px';"

FILLER = "".join(
    f'<p style="margin:0 0 14px;line-height:1.5">Filler line {i}: a long screen, so the last button has to scroll.</p>'
    for i in range(40)
)

# Each screen: the page, what to show, and the buttons a real screen ends with.
SCREENS = {
    "record queue": ("recording.html", """
        document.getElementById('queueView').hidden = false;
        document.getElementById('hookView').hidden = true;
        document.getElementById('studioView').hidden = true;
        const q = document.getElementById('queueView');
        q.insertAdjacentHTML('beforeend', FILLER + '<button class="idea-card" id="lastIdea"><strong>Last idea</strong></button>');
    """),
    "opening chooser": ("recording.html", """
        document.getElementById('queueView').hidden = true;
        document.getElementById('studioView').hidden = true;
        document.getElementById('hookView').hidden = false;
        const opts = document.getElementById('hookViewOptions');
        let html = '';
        for (let i = 1; i <= 3; i++) html += '<div class="hook-option"><span>OPTION ' + i + '</span><p>' + FILLER.slice(0, 1200)
          + '</p><button type="button" class="hook-use">Use this opening</button></div>';
        opts.innerHTML = html;
    """),
    "workspace page": ("workspace.html", """
        const page = document.querySelector('main .page');
        page.innerHTML = FILLER + '<div class="card"><button type="button" class="btn" id="lastCardButton">Last card button</button></div>';
    """),
    "workspace page with the action bar": ("workspace.html", """
        document.body.classList.add('has-talk');
        const bar = document.getElementById('actionBar');
        bar.hidden = false;
        bar.innerHTML = '<button class="bar-btn is-record">Start recording</button><button class="bar-btn is-talk">Talk about this</button>';
        const page = document.querySelector('main .page');
        page.innerHTML = FILLER + '<div class="card"><button type="button" class="btn" id="lastCardButton">Last card button</button></div>';
    """),
}

MEASURE = """
() => {
  const vh = innerHeight;
  const shown = (el) => {
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const all = [...document.querySelectorAll('body *')];
  const bars0 = all.filter((el) => {
    const p = getComputedStyle(el).position;
    return (p === 'fixed' || p === 'sticky') && shown(el) && el.getBoundingClientRect().height < vh * 0.5;
  });
  const bars = bars0.filter((b) => !bars0.some((o) => o !== b && o.contains(b)));
  const name = (el) => el.id || (el.className && String(el.className)) || el.tagName;
  const targets = [...document.querySelectorAll('button, a[href], [role=button], input[type=submit], summary, select')]
    .filter((el) => shown(el) && !bars.some((b) => b.contains(el)));
  const bad = [];
  for (const el of targets) {
    el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
    const r = el.getBoundingClientRect();
    const hit = [];
    for (const b of bars) {
      const q = b.getBoundingClientRect();
      const ix = Math.min(r.right, q.right) - Math.max(r.left, q.left);
      const iy = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top);
      if (ix > 1 && iy > 1) hit.push(name(b) + ' covers ' + Math.round(iy) + 'px');
    }
    if (r.top < -1 || r.bottom > vh + 1) hit.push('off the screen');
    if (hit.length) bad.push((el.id || el.textContent.trim().slice(0, 40)) + ': ' + hit.join(', '));
  }
  return { bars: bars.map(name), buttons: targets.length, bad };
}
"""


def _page_html(page_file: str) -> str:
    html = (API / page_file).read_text(encoding="utf-8")
    # Inline each stylesheet so the page renders with no server.
    def css(m):
        return "<style>" + (API / m.group(1)).read_text(encoding="utf-8") + "</style>"
    html = re.sub(r'<link rel="stylesheet" href="([a-z0-9.-]+\.css)"[^>]*>', css, html)
    # External scripts need a server and data; the inline ones (the base tag, the bar measuring) stay.
    html = re.sub(r'<script src="[^"]+"[^>]*></script>', "", html)
    return html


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


@pytest.mark.parametrize("viewport", list(VIEWPORTS))
@pytest.mark.parametrize("screen", list(SCREENS))
def test_every_button_can_be_seen_whole(browser, screen, viewport):
    page_file, show = SCREENS[screen]
    vp = VIEWPORTS[viewport]
    context = browser.new_context(viewport=vp, device_scale_factor=2,
                                  is_mobile=viewport != "desktop", has_touch=viewport != "desktop")
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    page.set_content(_page_html(page_file), wait_until="domcontentloaded")
    if viewport == "phone with large text":
        page.evaluate("() => { " + LARGE_TEXT + " }")
    page.evaluate("(FILLER) => { " + show + " }", FILLER)
    page.wait_for_timeout(150)  # one frame for the bar measuring to settle
    m = page.evaluate(MEASURE)
    m["nav"] = page.evaluate("() => Math.round(document.querySelector('.bottom-nav').getBoundingClientRect().height)")
    context.close()
    assert m["buttons"] > 0, m
    assert not m["bad"], f"{screen} at {viewport} width: {m['bad']} (bars: {m['bars']})"
