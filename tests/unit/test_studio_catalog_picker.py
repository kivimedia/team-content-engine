"""A creator finds every opening and trend from the tabs at the top of either studio."""

import os
from pathlib import Path

import pytest

from tce.api import dashboard, private_access
from tests.unit.test_hook_library import WS, _client, store  # noqa: F401 - shared fixture
from tests.unit.test_hook_waiting import _in_process_page


@pytest.mark.parametrize(
    ("path", "tab_key", "field", "prefix", "card_attribute", "count"),
    [
        ("hooks", "openings", "hooks", "recipe", "data-hook-card", 18),
        ("trends", "classic", "formats", "format", "data-trend-card", 12),
    ],
)
def test_catalog_tabs_and_direct_link_reach_the_last_card(
    path,
    tab_key,
    field,
    prefix,
    card_attribute,
    count,
    store,
    monkeypatch,  # noqa: F811
):
    playwright = pytest.importorskip("playwright.sync_api")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    client = _client(monkeypatch, store)
    client.app.include_router(dashboard.router)
    data = client.get("/api/v1/hooks").json()
    assert len(data["hooks"]) == 18 and len(data["formats"]) == 12
    assert data["proved"] == 12  # Only twelve library entries also have owner reference footage.
    expected = [(f"{prefix}-{item['id']}", item["name"]) for item in data[field]]
    expected_id = expected[-1][0]
    with playwright.sync_playwright() as pw:
        browser, page = _in_process_page(pw, client)
        try:
            # This test reads the controls and their geometry. It needs no media or external service.
            page.route("**/preview*", lambda route: route.abort())
            page.route("**/demo*", lambda route: route.abort())
            page.route("https://**/*", lambda route: route.abort())
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            url = f"http://tce.test/{path}"
            page.goto(url, wait_until="domcontentloaded")
            page.locator("[data-studio-tab]").first.wait_for()
            # 15-Dec (QC, Ziv): four tabs, no combo box; the count is on the tab, so a page
            # never says 12 beside 28.
            assert page.locator("select.studio-picker, [data-studio-picker]").count() == 0
            tab = page.locator(f'[data-studio-tab="{tab_key}"]')
            assert tab.locator("[data-tab-count]").text_content() == str(count)
            assert page.get_by_role("tab").count() >= 3
            assert tab.bounding_box()["y"] < page.viewport_size["height"]
            if proof_dir := os.environ.get("TCE_PROOF_DIR"):
                proof = Path(proof_dir)
                proof.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(proof / f"{path}-tabs-390.png"))
            tab.click()
            assert tab.get_attribute("aria-selected") == "true"
            pane = page.locator(f'[data-studio-pane="{tab_key}"]')
            assert pane.is_visible()
            assert pane.locator(f"[{card_attribute}]").count() == count
            assert [
                (el_id, name)
                for el_id, name in zip(
                    pane.locator(f"[{card_attribute}]").evaluate_all("cards => cards.map(c => c.id)"),
                    [n for _, n in expected],
                )
            ] == expected
            # Another tab hides this one; only one pane shows at a time.
            page.locator(f'[data-studio-tab]:not([data-studio-tab="{tab_key}"])').first.click()
            assert not pane.is_visible()
            assert page.locator("[data-studio-pane]:visible").count() == 1

            def assert_target():
                page.wait_for_function(
                    """id => {
                    const card = document.getElementById(id);
                    if (!card || document.activeElement !== card) return false;
                    const box = card.getBoundingClientRect();
                    return window.scrollY > 0 && box.top >= -1 && box.top < innerHeight && box.bottom > 0;
                }""",
                    arg=expected_id,
                )
                assert page.locator(f'[data-studio-tab="{tab_key}"]').get_attribute("aria-selected") == "true"

            # A link to the last card opens its tab and brings the card into view.
            page.goto("about:blank")
            page.goto(f"{url}#{expected_id}", wait_until="domcontentloaded")
            assert_target()
            # The same link on a Hebrew pilot workspace, with the tab names in Hebrew.
            monkeypatch.setattr(dashboard, "_scoped_workspace", lambda request: WS)
            monkeypatch.setattr(dashboard, "_page_language", lambda request: "he")
            monkeypatch.setattr(private_access, "studio_pilot", lambda workspace: True)
            page.reload(wait_until="domcontentloaded")
            page.locator('html[lang="he"][dir="rtl"]').wait_for(state="attached")
            assert_target()
            hebrew_tab = "פתיחות" if path == "hooks" else "פורמטים קלאסיים"
            assert hebrew_tab in page.locator(f'[data-studio-tab="{tab_key}"]').inner_text()
            assert page.locator(f"#{expected_id}").inner_text().strip()
            if proof_dir:
                page.screenshot(path=str(proof / f"{path}-he-tabs-390.png"))
            assert not errors
        finally:
            browser.close()
