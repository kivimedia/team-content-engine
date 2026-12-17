"""15-Dec QC call (Ziv): settings-type items leave the Hooks page for Settings.

"Make it four tabs ... and the things that are settings, put them in settings." The video
color was a fold at the foot of the Hooks page; it is now a card on Settings, read from
GET /hooks/style and saved with POST /hooks/style as before.
"""

import json

import pytest

from tce.api import dashboard
from tce.hooks import library
from tests.unit.test_hook_library import WS, _client, store  # noqa: F401 - shared fixture
from tests.unit.test_hook_waiting import _in_process_page

SETTINGS = {"videos_per_week": 4, "min": 1, "max": 14, "post_rules": "", "post_rules_default": ""}


def test_the_color_is_read_on_its_own(monkeypatch, store):  # noqa: F811
    client = _client(monkeypatch, store)
    got = client.get("/api/v1/hooks/style").json()["style"]
    assert got["accent"] is None and len(got["swatches"]) == 6
    client.post("/api/v1/hooks/style", json={"accent": got["swatches"][0]["hex"]})
    assert client.get("/api/v1/hooks/style").json()["style"]["accent"] == got["swatches"][0]["hex"]


def test_every_workspace_has_its_color_even_without_the_studios(monkeypatch, store):  # noqa: F811
    """17-Dec (Angel): the QC fixes apply to every workspace, now and future."""
    client = _client(monkeypatch, store, scoped=True)  # a client login, studios not switched on
    assert client.get("/api/v1/hooks").status_code == 403  # the hook page stays the owner's
    got = client.get("/api/v1/hooks/style").json()["style"]
    saved = client.post("/api/v1/hooks/style", json={"accent": got["swatches"][2]["hex"]}).json()
    assert saved == {"style": {**got, "accent": got["swatches"][2]["hex"]}}


def test_the_color_is_on_settings_and_not_on_hooks(store, monkeypatch):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    client = _client(monkeypatch, store)
    client.app.include_router(dashboard.router)
    swatch = client.get("/api/v1/hooks/style").json()["style"]["swatches"][1]
    with playwright.sync_playwright() as pw:
        browser, page = _in_process_page(pw, client)
        try:
            page.route("**/preview*", lambda route: route.abort())
            page.route("https://**/*", lambda route: route.abort())
            page.route("**/api/v1/editorial/settings",
                       lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(SETTINGS)))
            page.route("**/api/v1/editorial/notifications/config", lambda route: route.fulfill(status=404, body="{}"))
            page.route("**/api/v1/hootsuite/status", lambda route: route.fulfill(status=404, body="{}"))

            def save(route):  # the shared proxy drops the JSON content type a POST needs
                if route.request.method != "POST":
                    return route.fallback()
                got = client.post("/api/v1/hooks/style", content=route.request.post_data_buffer,
                                  headers={"content-type": "application/json"})
                route.fulfill(status=got.status_code, content_type="application/json", body=got.content)

            page.route("**/api/v1/hooks/style", save)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            page.goto("http://tce.test/hooks", wait_until="domcontentloaded")
            page.locator("[data-studio-tab]").first.wait_for()
            assert page.locator("[data-hook-accent]").count() == 0
            assert page.get_by_text("Video color", exact=True).count() == 0

            page.goto("http://tce.test/settings", wait_until="domcontentloaded")
            card = page.locator("#videoColor")
            card.wait_for()
            assert card.locator("h3").text_content() == "Video color"
            assert card.locator('[data-hook-accent=""]').get_attribute("aria-pressed") == "true"
            card.locator(f'[data-hook-accent="{swatch["hex"]}"]').click()
            page.locator(f'#videoColor [data-hook-accent="{swatch["hex"]}"][aria-pressed="true"]').wait_for()
            assert swatch["name"] in page.locator("#hookStyleNow").text_content()
            assert library.accent_rgb(WS) == [int(swatch["hex"][i:i + 2], 16) for i in (1, 3, 5)]
            assert errors == []
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["he", "fr"])
def test_the_color_card_is_translated(lang):
    from pathlib import Path

    words = (Path(__file__).resolve().parents[2] / f"src/tce/api/i18n-{lang}.js").read_text(encoding="utf-8")
    for label in ("Video color", "From the footage",
                  "Each video picks its color from its own footage. Choose one to use it on every video."):
        assert f'"{label}":' in words, (lang, label)
    assert "Every hook and headline in your Creatorz edits is drawn in" in words
