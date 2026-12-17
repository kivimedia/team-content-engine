"""Guide buttons keep whole words on a phone (T-29056).

The owner saw the guide's Close button break into "Clos" / "e" at phone width
under a two-line title. The shelf lets long text break anywhere, and the bar
squeezed the button to fit the title. This renders the real stylesheet with
the guide's bar, its action buttons and a story card, at phone widths, and
checks that no button label is split inside a word and Close keeps one line.
"""

from pathlib import Path

import pytest

CSS = (Path(__file__).parents[2] / "src/tce/api/story-shelf.css").read_text(encoding="utf-8")
JS = (Path(__file__).parents[2] / "src/tce/api/story-shelf.js").read_text(encoding="utf-8")

# Every fixed label the guide draws with its button() helper, read from the script.
LABELS = sorted(set(__import__("re").findall(r'button\("[a-z-]+","([^"]+)"', JS)))

PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>:root{{--ink:#102033;--body:#30475a;--line:#d5dde5;--helper:#4b5d6b;--shadow:none}}
body{{margin:0;font-family:Arial,sans-serif}}{css}</style></head><body>
<section id="storytelling">
  <div class="story-grid"><article class="story-card"><div class="story-meta">Proven · One setup · 4 clips</div>
    <h3>Show the goal, name three frustrations</h3><p>A short card.</p>
    <button type="button" class="story-button">See script &amp; record</button>
    <button type="button" class="story-button subtle">New video</button></article></div>
  <dialog data-story-dialog aria-labelledby="story-title">
    <div class="story-bar"><div><div class="story-meta">One setup - 4 clips</div>
      <h2 id="story-title">Show the goal, name three frustrations</h2></div>
      <button class="story-button subtle" data-story="close" type="button">Close</button></div>
    <div class="story-body"><p>Body</p></div>
    <div class="story-controls"><div role="status"></div><div class="story-actions">{buttons}</div></div>
  </dialog>
</section>
<script>document.querySelector('dialog').showModal()</script></body></html>"""

# For each button: every word of its label must lie on a single line box.
SPLIT_WORDS = """() => [...document.querySelectorAll('.story-button')].flatMap(b => {
  const node = [...b.childNodes].find(n => n.nodeType === 3);
  if (!node) return [];
  const out = [];
  for (const m of node.data.matchAll(/\\S+/g)) {
    const r = document.createRange();
    r.setStart(node, m.index); r.setEnd(node, m.index + m[0].length);
    const tops = new Set([...r.getClientRects()].map(x => Math.round(x.top)));
    if (tops.size > 1) out.push(b.textContent.trim() + ' -> ' + m[0]);
  }
  return out;
})"""


@pytest.mark.parametrize("width", [360, 390, 1280])
def test_guide_buttons_keep_whole_words(width, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    assert "Close" in LABELS and "Guide me through it" in LABELS
    buttons = "".join(
        f'<button class="story-button{" main" if i == 0 else ""}" type="button">{label}</button>'
        for i, label in enumerate(LABELS)
    )
    with pw.sync_playwright() as engine:
        try:
            browser = engine.chromium.launch(headless=True)
        except pw.Error as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        try:
            page = browser.new_page(viewport={"width": width, "height": 800})
            page.set_content(PAGE.format(css=CSS, buttons=buttons))
            assert page.evaluate(SPLIT_WORDS) == []
            close = page.locator('.story-bar [data-story="close"]')
            box = close.bounding_box()
            line = close.evaluate("b => parseFloat(getComputedStyle(b).lineHeight)")
            # One line of text inside the 46px minimum, not two stacked.
            assert box["height"] < 46 + line, box
            assert close.evaluate("b => b.scrollWidth <= b.clientWidth + 1")
            bar = page.locator(".story-bar").bounding_box()
            assert box["x"] + box["width"] <= bar["x"] + bar["width"] + 1
            page.screenshot(path=str(tmp_path / f"guide-bar-{width}.png"))
        finally:
            browser.close()
