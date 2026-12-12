"""Exercise the real owner workflow against an isolated SQLite workspace."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.unit.test_workspace_press_in_place import DESKTOP, PHONE, _page, browser, server  # noqa: F401


@pytest.mark.parametrize("size", [PHONE, DESKTOP])
def test_preview_choose_save_and_look_back(server, browser, tmp_path, size):
    page = _page(browser, size)
    shots = Path(os.environ.get("TCE_FORMAT_SHOTS", str(tmp_path)))
    shots.mkdir(exist_ok=True, parents=True)
    page.route("**/api/v1/news/workflow", lambda route: route.fulfill(json={"enabled": False}))
    page.goto(f"{server['base']}/week")
    panel = page.locator(".format-panel")
    panel.wait_for(timeout=12000)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.locator('[data-formats="draft"]').click()
    first = panel.locator(".format-pick").first
    first.wait_for(timeout=12000)
    first.locator("select").select_option("medium")
    panel.locator(".format-pick input").nth(1).uncheck()
    assert "medium" in panel.locator("#formatCount").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=str(shots / f"review-{size['width']}.png"))
    with page.expect_response("**/editorial/format-plan") as response:
        panel.locator('[data-formats="save"]').click()
    assert response.value.ok, response.value.text()[:350]
    panel.locator('[data-formats="draft"]').filter(has_text="Suggest formats").wait_for()
    page.reload()
    panel.get_by_text("Suggest formats", exact=True).wait_for()
    assert "Medium" in page.locator(".format-note").first.inner_text()
    panel.locator('[data-formats="results0"]').click()
    panel.get_by_text("0 new originals", exact=True).wait_for()
    panel.get_by_text("Earlier week", exact=True).click()
    panel.get_by_text("Later week", exact=True).wait_for()
    panel.get_by_text("Close", exact=True).click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=str(shots / f"saved-{size['width']}.png"))
    if size == DESKTOP:
        panel.evaluate("""el => {
          const t=el.querySelector('[data-formats=draft]');
          t.style.outline='4px solid #00b361';
          t.style.outlineOffset='2px';
          const mark=document.createElement('div');
          mark.dataset.fpAnno='1';
          mark.style.cssText='display:flex;align-items:center;gap:6px;font:600 15px system-ui;color:#075f38;padding-top:12px';
          mark.textContent='↑  Review lengths before saving your week';
          el.append(mark);
        }""")
        panel.screenshot(path=str(shots / "planner.png"))
        panel.evaluate("""el => {el.querySelector('[data-fp-anno]').remove();el.querySelector('[data-formats=draft]').style.outline='';}""")
    assert not page.errors
    page.context.close()
