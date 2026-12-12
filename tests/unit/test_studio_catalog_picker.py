"""A creator can find every opening and trend from the top of either studio."""

import os
from pathlib import Path

import pytest

from tce.api import dashboard, private_access
from tests.unit.test_hook_library import WS, _client, store  # noqa: F401 - shared fixture
from tests.unit.test_hook_waiting import _in_process_page


@pytest.mark.parametrize(
    ("path", "label", "field", "prefix", "card_attribute", "count"),
    [
        ("hooks", "hook recipes", "hooks", "recipe", "data-hook-card", 18),
        ("trends", "trend formats", "formats", "format", "data-trend-card", 12),
    ],
)
def test_catalog_picker_and_direct_link_reach_the_last_card(
    path,
    label,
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
            page.locator(f"[{card_attribute}]").first.wait_for()
            picker = page.get_by_role("combobox", name=f"Browse all {count} {label}")
            assert picker.count() == 1
            assert picker.bounding_box()["y"] < page.viewport_size["height"]
            if proof_dir := os.environ.get("TCE_PROOF_DIR"):
                proof = Path(proof_dir)
                proof.mkdir(parents=True, exist_ok=True)
                page.locator(".page-head").screenshot(path=str(proof / f"{path}-picker-390.png"))
            assert picker.locator("option").all_text_contents()[1:] == [
                name for _, name in expected
            ]
            assert picker.locator("option").evaluate_all(
                "(opts) => opts.slice(1).map(o => o.value)"
            ) == [item_id for item_id, _ in expected]
            assert page.locator(f"[{card_attribute}]").count() == count
            picker.select_option(expected_id)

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
                assert page.url == f"{url}#{expected_id}"
                assert picker.input_value() == expected_id

            assert_target()
            # A fresh navigation exercises first paint with a permalink, independently of selection.
            page.goto("about:blank")
            page.goto(f"{url}#{expected_id}", wait_until="domcontentloaded")
            assert_target()
            # Verify the same permalink on a Hebrew pilot workspace, including the accessible label.
            monkeypatch.setattr(dashboard, "_scoped_workspace", lambda request: WS)
            monkeypatch.setattr(dashboard, "_page_language", lambda request: "he")
            monkeypatch.setattr(private_access, "studio_pilot", lambda workspace: True)
            page.reload(wait_until="domcontentloaded")
            if path == "hooks":
                hebrew_prompt = "כל 18 מתכוני הפתיחה"
                last_name = "מרוץ נגד השעון"
            else:
                hebrew_prompt = "כל 12 הפורמטים לטרנדים"
                assert expected_id == "format-book-alphabet"
                last_name = "ספר לכל אות"
            localized = page.get_by_role("combobox", name=hebrew_prompt)
            localized.wait_for()
            assert page.locator('html[lang="he"][dir="rtl"]').count() == 1
            assert localized.locator("option").first.text_content() == hebrew_prompt
            option_labels = localized.locator("option").all_text_contents()[1:]
            assert option_labels[-1] == last_name
            if path == "trends":
                assert "עורכים השוואה עיוורת בין שתי אפשרויות" in option_labels
            assert all(any("א" <= char <= "ת" for char in name) for name in option_labels)
            assert localized.input_value() == expected_id
            if proof_dir:
                page.locator(".page-head").screenshot(path=str(proof / f"{path}-he-picker-390.png"))
            assert not errors
        finally:
            browser.close()
