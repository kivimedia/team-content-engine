"""Use real HTTP routes and the ordinary teleprompter with isolated SQLite data."""

import os
from pathlib import Path

import pytest

from tce.api import dashboard
from tests.unit.test_visual_hook_recording_phone import studio  # noqa: F401


@pytest.mark.parametrize("width", [390, 1280])
def test_one_tap_to_real_reader(studio, width, monkeypatch, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    out = Path(os.environ.get("TREND_QA_SHOTS", tmp_path))
    out.mkdir(exist_ok=True, parents=True)
    with pw.sync_playwright() as engine:
        try:
            browser = engine.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except pw.Error as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        ctx = browser.new_context(
            viewport={"width": width, "height": 844},
            is_mobile=width < 500,
            has_touch=True,
            permissions=["camera", "microphone"],
        )
        ctx.route("https://**/*", lambda route: route.abort())
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(10000)
        try:
            page.goto(studio["base"] + "/trends")
            # 15-Dec (QC): Ready to record, the results and the research are tabs of their own.
            page.locator('[data-studio-tab="ready"]').click()
            page.wait_for_selector("[data-ready] .read-lines")
            page.screenshot(path=str(out / f"scripts-{width}.png"))
            assert page.locator("[data-ready] [data-index]").count() == 3
            assert page.locator("[data-trend-card]").count() == 12
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.locator('[data-studio-tab="classic"]').click()
            page.locator("[data-script-instead]").first.click()
            assert page.locator('[data-studio-tab="ready"]').get_attribute("aria-selected") == "true"
            assert "no extra footage" in page.locator("[data-ready] [role=status]").inner_text()
            page.locator("[data-index='1']").click()
            page.locator("[data-business=edit]").click()
            line = "What will your customer actually use?"
            page.locator(".read-lines textarea").first.fill(line)
            page.locator("[data-business=keep]").click()
            assert page.locator(".read-lines p").first.inner_text() == line
            if page.locator("[data-confirm-fact]").count():
                page.locator("[data-confirm-fact]").check()
            with page.expect_response("**/hooks/business/record") as res:
                page.locator("[data-business=record]").click()
            assert res.value.status == 200, res.value.text()
            page.wait_for_url("**/record?candidate=*")
            page.wait_for_function("text => document.body.innerText.includes(text)", arg=line)
            page.wait_for_timeout(600)
            page.screenshot(path=str(out / f"reader-{width}.png"))
            assert page.locator("#visualHookSheet").is_hidden()
            assert page.locator("#scriptTab").get_attribute("aria-selected") == "true"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.goto(studio["base"] + "/trends")
            page.locator('[data-studio-tab="research"]').click()
            page.get_by_text("Business results", exact=True).first.click()
            page.locator(".business-row summary").first.click()
            page.get_by_text("Correct effort or draft status").first.click()
            page.locator("[name=owner_seconds]").first.fill("64")
            page.get_by_role("button", name="Save changes", exact=True).first.click()
            page.wait_for_selector(".business-row [role=status]:has-text('Saved')")
            assert "64s" in page.locator(".business-row").first.inner_text()
            page.screenshot(path=str(out / f"results-{width}.png"))

            # Generated titles may be the first line. Do not ask the owner to read it twice.
            def generated(route):
                response = route.fetch()
                data = response.json()
                draft = data["scripts"][0]
                draft.update(generated=True, title=draft["lines"][0])
                route.fulfill(response=response, json=data)

            page.route("**/hooks/business/scripts", generated)
            page.reload()
            page.locator('[data-studio-tab="ready"]').click()
            page.wait_for_selector("[data-ready] .read-lines")
            panel = page.locator("[data-ready]")
            intro = panel.locator(".read-lines p").first.inner_text()
            assert "AI draft" in panel.inner_text()
            assert panel.inner_text().count(intro) == 1
            assert panel.locator(".read-lines p").count() == 4
            from tce.hooks import discovery

            lines = [
                "What happens between the inquiry and your reply?",
                "Check the date and match the venue to a package.",
                "Ask for a draft that flags missing information.",
                "Check the price before you press send.",
            ]
            trial = dict(
                format_id="candidate-handoff",
                name="Follow an inquiry",
                candidate=True,
                examples=[
                    dict(
                        video_id="a" * 11,
                        channel="Demo",
                        comparisons=[{}],
                        views=1000,
                        trial_lines=lines,
                    )
                ],
            )
            monkeypatch.setattr(discovery, "summary", lambda ws: {"experiments": [trial]})
            page.reload()
            page.locator('[data-studio-tab="ready"]').click()
            page.wait_for_selector("[data-ready] .read-lines")
            page.locator("[data-test-format]").click()
            assert panel.locator(".read-lines p").all_inner_texts() == lines
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.screenshot(path=str(out / f"trial-{width}.png"))
            with page.expect_response("**/hooks/business/record") as response:
                page.locator("[data-business=record]").click()
            assert response.value.status == 200, response.value.text()
            page.wait_for_url("**/record?candidate=*")
            page.wait_for_function("text => document.body.innerText.includes(text)", arg=lines[0])
            assert page.locator("#scriptTab").get_attribute("aria-selected") == "true"
            assert not errors, errors
        except Exception:
            page.screenshot(path=str(out / f"failure-{width}.png"))
            print(
                "Page", page.url, "errors", errors, "text", page.locator("body").inner_text()[:850]
            )
            raise
        finally:
            ctx.close()
            browser.close()
