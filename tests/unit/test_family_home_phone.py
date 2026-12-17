"""Phone walk of the two pillar workspaces, in French and in Hebrew (17-Dec-2026).

Boots the real screens and the editorial routers on a throwaway SQLite file behind a fake
client proxy, loads a pillar file, and drives headless Chromium at 390x844. Asserts what
each person was shown on the 17-Dec call: her three pillars as tabs, ideas filtered by
length, the script of her week to film, Record with and without a script from Home, all in
her own language, with nothing left in English on those controls and no sideways overflow.

TCE_PILLAR_FILES (a folder with fr.json and he.json) walks real files instead of the
synthetic ones; TCE_TEST_SHOTS keeps the screenshots. Nothing calls a paid service.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tce.api import dashboard, private_access
from tce.api.routers import editorial as editorial_router
from tce.api.routers import editorial_workspace as workspace_router
from tce.api.routers import production as production_router
from tce.db.session import get_db
from tce.editorial import lane_profile
from tce.editorial.lineup import week_start_for
from tce.models.editorial import RecordingPacket
from tce.models.editorial_workspace import WeeklyLineup, WeeklyLineupItem
from tce.models.workspace_context import WorkspaceStrategy
from tce.settings import settings
from tests.editorial_db import create_tables
from tests.unit.test_family_home_pillars import FR, HE, _data, _loader
from tests.unit.test_workspace_today_phone import _free_port

pytest.importorskip("playwright.sync_api")

OWNER_KEY = "owner-" + uuid.uuid4().hex
CLIENT_KEY = "client-" + uuid.uuid4().hex

WALKS = {
    "fr": dict(ws=FR, profile="family_home_fr", record="Filmer ce script", solo="Filmer sans script",
               any_length="Toutes les durées", short="Courte", length="Durée de la vidéo",
               lines=["Chacun avance à son rythme.", "[votre histoire ici]", "Et un jour, c'est oui."]),
    "he": dict(ws=HE, profile="family_home_he", record="להקליט את התסריט הזה", solo="להקליט בלי תסריט",
               any_length="כל האורכים", short="קצר", length="אורך הסרטון",
               lines=["כל משפחה מתקדמת בקצב שלה.", "[הסיפור שלך כאן]", "ויום אחד זה כן."]),
}


def _file(lang: str) -> dict:
    folder = os.environ.get("TCE_PILLAR_FILES")
    if folder:
        data = json.loads((Path(folder) / f"{lang}.json").read_text(encoding="utf-8"))
        return {**data, "workspace": str(WALKS[lang]["ws"])}
    return _data(WALKS[lang]["ws"], WALKS[lang]["profile"], lang)


@pytest.fixture(params=sorted(WALKS))
def workspace(request, monkeypatch, tmp_path):
    lang = request.param
    walk = WALKS[lang]
    ws = walk["ws"]
    monkeypatch.setattr(settings, "private_access_key", SecretStr(OWNER_KEY))
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{CLIENT_KEY}:{ws}"))
    monkeypatch.setattr(settings, "workspace_languages", f"{ws}:{lang}", raising=False)
    monkeypatch.setattr(settings, "workspace_lane_profiles", f"{ws}:{walk['profile']}", raising=False)

    async def enabled() -> bool:
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'w.db').as_posix()}", poolclass=NullPool)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    seed, data = _loader(), _file(lang)
    first = seed.order(data["ideas"])[0]

    async def prepare():
        await create_tables(engine)
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: WorkspaceStrategy.__table__.create(c, checkfirst=True))
        async with sm() as db:
            await seed.write(db, data)
            await db.commit()
            cid = seed.candidate_id(ws, first["key"])
            lineup = WeeklyLineup(id=uuid.uuid4(), workspace_id=ws, week_start=week_start_for(None), primary_slots=3)
            db.add(lineup)
            await db.flush()
            db.add(WeeklyLineupItem(id=uuid.uuid4(), workspace_id=ws, lineup_id=lineup.id, candidate_id=cid,
                                    rank=1, slot="primary", lane=lane_profile.PROFILES[walk["profile"]].lanes[0].key, reason="", status="planned"))
            db.add(RecordingPacket(workspace_id=ws, candidate_id=cid, version=1, bullets=walk["lines"][:1],
                                   script_phrases=walk["lines"], status="ready", citations_private=[]))
            await db.commit()

    asyncio.run(prepare())
    app = FastAPI()
    app.include_router(dashboard.router)
    for router in (workspace_router.router, workspace_router.production_router, production_router.router):
        app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: sm

    async def db():
        async with sm() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = db
    guarded = private_access.ScopedEditorGuard(app)

    async def proxy(scope, receive, send):
        if scope["type"] == "http":
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"x-tce-editor-key"]
            scope = dict(scope, headers=[*headers, (b"x-tce-editor-key", CLIENT_KEY.encode())])
        await guarded(scope, receive, send)

    import uvicorn

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(proxy, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(300):
        if server.started:
            break
        time.sleep(0.1)
    try:
        yield {"base": f"http://127.0.0.1:{port}", "lang": lang, "data": data, "first": first, **walk}
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        asyncio.run(engine.dispose())


def test_her_phone_shows_pillars_lengths_and_both_ways_to_record(workspace, tmp_path):
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import expect, sync_playwright

    shots = Path(os.environ.get("TCE_TEST_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    base, lang = workspace["base"], workspace["lang"]
    shorts = [i for i in workspace["data"]["ideas"] if i["length"] == "short"]
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True, args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                      is_mobile=True, has_touch=True, permissions=["camera", "microphone"])
        context.set_default_timeout(30_000)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def shot(name: str) -> None:
            page.screenshot(path=str(shots / f"{lang}-{name}.png"), full_page=True)
            assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"), name

        page.goto(f"{base}/today")
        expect(page.get_by_role("link", name=workspace["record"])).to_be_visible()
        expect(page.get_by_role("link", name=workspace["solo"])).to_be_visible()
        expect(page.locator(".client-record h2")).to_have_text(workspace["first"]["title"])
        assert page.evaluate("document.documentElement.lang") == lang
        shot("1-home")

        page.goto(f"{base}/topics")
        expect(page.locator("article.card").first).to_be_visible()
        tabs = page.locator('.chips:not(.length-filters .chips) .chip[data-filter]').all_inner_texts()
        assert len(tabs) == 7  # best, three pillars, her ideas, later, away
        expect(page.locator(".length-filters")).to_contain_text(workspace["length"])
        expect(page.locator(".length-filters")).to_contain_text(workspace["any_length"])
        shot("2-topics")
        page.locator('[data-length-filter="short"]').click()
        expect(page.locator("article.card")).to_have_count(len(shorts))
        facts = page.locator("article.card .video-facts").all_inner_texts()
        assert len(facts) == len(shorts) and all(workspace["short"] in f for f in facts)
        shot("3-topics-short")

        page.goto(f"{base}/week")
        expect(page.locator("article.week-card")).to_have_count(1)
        assert "planned" not in page.locator(".lede").inner_text()
        shot("4-week")
        page.goto(f"{base}/record")
        expect(page.locator("#soloEntry")).to_be_visible()
        expect(page.locator("#soloEntry")).to_have_text(workspace["solo"])
        card = page.locator("#queue").inner_text()
        assert "30" not in card.split("\n")[1] and "hook" not in card.lower()
        shot("5-record")
        page.goto(f"{base}/record/solo")
        expect(page.locator("#soloRecord")).to_be_enabled()
        expect(page.locator(".identity strong")).to_have_text(workspace["solo"])
        assert "Press Record" not in page.locator("#soloHelp").inner_text()
        shot("6-no-script")
        assert errors == []
        browser.close()
