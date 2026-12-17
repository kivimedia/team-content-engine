"""A private before/after pair stays within the owner studio and is never simulated."""

import hashlib
import json
import uuid
from pathlib import Path

import pytest

from tce.api.routers import hooks
from tce.hooks import catalog
from tce.settings import settings
from tests.unit.test_hook_library import WS, _client, store  # noqa: F401


def publish(folder):
    fixtures = Path(catalog.__file__).parent
    source = (fixtures / "studio_source/pinwheel.mp4").read_bytes()
    edited = (fixtures / "studio_demos/mistake-replay.mp4").read_bytes()
    digest = hashlib.sha256(edited).hexdigest()
    version = digest[:16]
    files = folder / version
    files.mkdir(parents=True)
    (files / "source.mp4").write_bytes(source)
    (files / "edited.mp4").write_bytes(edited)
    manifest = {
        "status": "verified",
        "version": version,
        "source_label": "An owner take",
        "observation": "The question precedes the first answer.",
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "edited_sha256": digest,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest, source, edited


def assert_visible_edited_frame(page, panel):
    """Scroll normally and measure the video bitmap before any playback interaction."""
    video = panel.locator("video")
    video.scroll_into_view_if_needed()
    page.wait_for_function("""v => {
        if (v.readyState < 2 || !v.currentSrc.includes('/edited#')) return false;
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 24;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(v, 0, 0, 24, 24);
        const pixels = ctx.getImageData(0, 0, 24, 24).data;
        const red = pixels.filter((_, i) => i % 4 === 0);
        return Math.max(...red) - Math.min(...red) > 24;
    }""", arg=video.element_handle())


def test_full_owner_pair_scoped_fence_and_missing_media(store, monkeypatch):
    client = _client(monkeypatch, store)
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    folder = store / "studio-owner-proofs" / str(WS) / "comment-answer"
    manifest, source, edited = publish(folder)

    def card():
        data = client.get("/api/v1/hooks").json()
        return next(c for c in data["hooks"] if c["id"] == "comment-answer")

    proof = card()["owner_proof"]
    assert proof["status"] == "verified" and proof["source_label"] == manifest["source_label"]
    assert client.get("/api/v1/" + proof["source_url"]).content == source
    assert client.get("/api/v1/" + proof["edited_url"]).content == edited
    assert client.get("/api/v1/hooks/comment-answer/preview").content == edited
    assert client.get("/api/v1/hooks/comment-answer/demo").content != edited
    assert "no-store" in client.get("/api/v1/" + proof["source_url"]).headers["Cache-Control"]

    for url, original in ((proof["source_url"], source), (proof["edited_url"], edited)):
        seek = client.get("/api/v1/" + url, headers={"Range": "bytes=4-7"})
        assert seek.status_code == 206 and seek.content == original[4:8]
        assert seek.headers["Content-Range"] == f"bytes 4-7/{len(original)}"
        assert seek.headers["Content-Disposition"].startswith("inline")
        assert "no-store" in seek.headers["Cache-Control"]
        denied = client.get("/api/v1/" + url, headers={"Range": f"bytes={len(original)}-"})
        assert denied.status_code == 416 and "no-store" in denied.headers["Cache-Control"]

    monkeypatch.setattr(
        hooks, "scoped_editor_workspace", lambda key: WS if key == "scoped" else None
    )
    monkeypatch.setattr(settings, "studio_pilot_workspaces", str(WS))
    scoped = {"X-TCE-Editor-Key": "scoped"}
    catalog = client.get("/api/v1/hooks", headers=scoped).json()
    assert manifest["source_label"] not in json.dumps(catalog)
    assert client.get("/api/v1/" + proof["source_url"], headers=scoped).status_code == 404
    assert client.get("/api/v1/hooks/comment-answer/preview", headers=scoped).content not in (
        source,
        edited,
    )

    monkeypatch.setattr(settings, "owner_workspace_ids", str(uuid.uuid4()))
    assert "owner_proof" not in card()
    assert client.get("/api/v1/" + proof["edited_url"]).status_code == 404
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))

    (folder / manifest["version"] / "source.mp4").write_bytes(b"different file")
    assert card()["owner_proof"] == {"status": "needs_footage"}
    assert not card()["has_example_footage"]
    assert client.get("/api/v1/" + proof["edited_url"]).status_code == 404
    assert client.get("/api/v1/hooks/comment-answer/preview").status_code == 404


def test_owner_phone_reaches_the_edited_pair_and_the_missing_take(store, monkeypatch):
    from tce.api import dashboard
    from tests.unit.test_hook_waiting import _in_process_page

    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    folder = store / "studio-owner-proofs" / str(WS) / "comment-answer"
    publish(folder)
    client = _client(monkeypatch, store)
    client.app.include_router(dashboard.router)
    with playwright.sync_playwright() as pw:
        browser, page = _in_process_page(pw, client)
        try:
            page.route("https://**/*", lambda route: route.abort())
            page.route(
                "**/api/v1/hooks/studio/clips", lambda route: route.fulfill(json={"clips": []})
            )
            page.goto("http://tce.test/hooks", wait_until="domcontentloaded")
            card = page.locator("#recipe-comment-answer")
            leading = card.locator(":scope > [data-owner-comparison]")
            leading.wait_for(timeout=5000)
            assert leading.locator("video").get_attribute("src").split("#")[0].endswith("/edited")
            assert card.locator('video[src*="/demo"]').count() == 0
            assert_visible_edited_frame(page, leading)
            leading.get_by_role("button", name="Original take").click()
            assert leading.locator("video").get_attribute("src").split("#")[0].endswith("/source")
            leading.get_by_role("button", name="With this hook").click()
            page.goto("http://tce.test/hooks#my-hook-proofs", wait_until="domcontentloaded")
            index = page.locator("#my-hook-proofs")
            index.get_by_role("link", name="Answer a viewer comment").wait_for()
            assert index.get_by_role("link").count() == 6
            assert index.get_by_text("Ready to compare").count() == 1
            index.get_by_role("link", name="Answer a viewer comment").click()
            card = page.locator("#recipe-comment-answer")
            assert page.url.endswith("/hooks#recipe-comment-answer")
            assert "An owner take" in card.inner_text()
            assert card.locator("video").count() == 1

            page.wait_for_function(
                """() => [...document.querySelectorAll('#recipe-comment-answer video')].every(
                     video => video.readyState >= 1 && video.duration > 0 && video.videoWidth > 0)"""
            )

            page.goto("http://tce.test/make?hook=comment-answer", wait_until="domcontentloaded")
            page.get_by_text("Original take", exact=True).wait_for()
            assert page.locator(".owner-proof-pair video").count() == 2
            assert page.locator("[data-do=practice]").count() == 0

            page.goto("http://tce.test/make?hook=mistake-replay", wait_until="domcontentloaded")
            page.get_by_text("Needs a matching take").wait_for()
            assert page.locator("video").count() == 0
            assert page.get_by_role("button", name="I have a clip").is_visible()
        finally:
            browser.close()


@pytest.mark.parametrize("status", ["verified", "partial"])
def test_private_format_pairs_include_their_edit_scope_and_stay_in_owner_workspace(store, monkeypatch, status):
    client = _client(monkeypatch, store)
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    folder = store / "studio-owner-proofs" / str(WS) / "formats" / "beat-montage"
    manifest, source, edited = publish(folder)
    manifest.update(status=status, mechanism="The editor places beat labels on the footage.")
    if status == "partial":
        manifest["remaining"] = "Choose a licensed sound in the platform editor."
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    def card(headers=None):
        response = client.get("/api/v1/hooks", headers=headers or {})
        assert response.status_code == 200
        return next(c for c in response.json()["formats"] if c["id"] == "beat-montage")

    data = card()
    proof = data["owner_proof"]
    assert proof["status"] == status and proof["mechanism"] == manifest["mechanism"]
    assert proof.get("remaining", "") == manifest.get("remaining", "")
    source_url = "/api/v1/" + proof["source_url"]
    edited_url = "/api/v1/" + proof["edited_url"]
    assert client.get(source_url).content == source
    assert client.get(edited_url).content == edited
    assert "no-store" in client.get(source_url).headers["Cache-Control"]
    assert client.get("/api/v1/" + data["studio_example_url"]).content not in (edited, source)
    monkeypatch.setattr(hooks, "scoped_editor_workspace", lambda key: WS if key == "pilot" else None)
    monkeypatch.setattr(settings, "studio_pilot_workspaces", str(WS))
    scoped = {"X-TCE-Editor-Key": "pilot"}
    assert "owner_proof" not in card(scoped)
    assert client.get(source_url, headers=scoped).status_code == 404
    assert client.get(edited_url, headers=scoped).status_code == 404
    assert client.get("/api/v1/" + data["studio_example_url"], headers=scoped).status_code == 200
    if status == "partial":
        del manifest["remaining"]
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        assert card()["owner_proof"]["status"] == "needs_footage"
        assert client.get(edited_url).status_code == 404
    (folder / manifest["version"] / "source.mp4").write_bytes(b"broken")
    assert card()["owner_proof"] == {"status": "needs_footage"}
    assert client.get(source_url).status_code == 404


def test_owner_phone_switches_between_format_edits_without_fetching_all_media(store, monkeypatch):
    from tce.api import dashboard
    from tests.unit.test_hook_waiting import _in_process_page

    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    folder = store / "studio-owner-proofs" / str(WS) / "formats" / "beat-montage"
    manifest, _, _ = publish(folder)
    manifest.update(status="partial", mechanism="Cuts align with the original clicks.", remaining="Add the licensed song.")
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    client = _client(monkeypatch, store)
    client.app.include_router(dashboard.router)

    with playwright.sync_playwright() as pw:
        browser, page = _in_process_page(pw, client)
        try:
            page.route("https://**/*", lambda route: route.abort())
            page.goto("http://tce.test/trends", wait_until="domcontentloaded")
            # 15-Dec (QC): the classic format cards are on their own tab.
            page.locator('[data-studio-tab="classic"]').click()
            card = page.locator("#format-beat-montage")
            panel = card.locator(".trend-top > [data-owner-comparison]")
            panel.wait_for(timeout=5000)
            assert panel.locator("video").get_attribute("src").split("#")[0].endswith("/edited")
            assert card.locator('video[src*="/demo"]').count() == 0
            assert not panel.locator("video").evaluate("v => Boolean(v.closest('details'))")
            assert_visible_edited_frame(page, panel)
            page.goto("http://tce.test/trends#my-trend-proofs", wait_until="domcontentloaded")
            index = page.locator("#my-trend-proofs[open]")
            index.wait_for()
            assert index.get_by_role("link").count() == 12
            assert index.get_by_text("Partial edit", exact=True).count() == 1
            assert index.get_by_text("Needs a matching take", exact=True).count() == 11
            # The first frame comes from the edit; original versions load only on request.
            assert not page.locator('[data-owner-comparison] video[src*="/source"]').count()
            index.locator('a[href$="#format-beat-montage"]').click()
            panel.wait_for()
            assert card.get_by_text("Cuts align with the original clicks.").is_visible()
            assert card.get_by_text("Add the licensed song.").is_visible()
            for label, suffix in (("With this format", "edited"), ("Original excerpt", "source")):
                button = panel.get_by_role("button", name=label)
                button.click()
                assert button.get_attribute("aria-pressed") == "true"
                page.wait_for_function("""suffix => {
                    const v = document.querySelector('#format-beat-montage [data-owner-comparison] video');
                    return v.currentSrc.includes('/' + suffix + '#') && v.videoWidth > 0 && v.duration > 0;
                }""", arg=suffix)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        finally:
            browser.close()
