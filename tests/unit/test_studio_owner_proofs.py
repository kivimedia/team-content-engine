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
            page.goto("http://tce.test/hooks#my-hook-proofs", wait_until="domcontentloaded")
            index = page.locator("#my-hook-proofs")
            index.get_by_role("link", name="Answer a viewer comment").wait_for()
            assert index.get_by_role("link").count() == 6
            assert index.get_by_text("Ready to compare").count() == 1
            index.get_by_role("link", name="Answer a viewer comment").click()
            card = page.locator("#recipe-comment-answer")
            assert page.url.endswith("/hooks#recipe-comment-answer")
            assert "An owner take" in card.inner_text()
            videos = card.locator(".owner-proof-pair video")
            assert videos.count() == 2
            assert videos.nth(0).get_attribute("src").split("#")[0].endswith("/source")
            assert videos.nth(1).get_attribute("src").split("#")[0].endswith("/edited")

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
