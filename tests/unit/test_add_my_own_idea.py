"""Topics has a way to add an idea of your own, and the chat names it.

15-Dec, James on the new-client test: he asked the planning chat for an idea of his own
and it told him to "add a new idea in TCE yourself". No screen had a way to. Topics now
opens with "Add my own idea", which sends his words down the path the voice call uses,
so the same checks decide, and an idea they turn down has its Add anyway right there.

The browser half runs the real pages and routers as a client's login, on a throwaway
SQLite file with the model faked. Screenshots go to TCE_SHOT_DIR when it is set.
"""

from __future__ import annotations

import asyncio
import os
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import tce.llm
from tce.api import dashboard
from tce.api.private_access import ScopedEditorGuard
from tce.api.routers import editorial as editorial_router
from tce.api.routers import editorial_voice
from tce.api.routers import editorial_workspace as ews_router
from tce.db.session import get_db
from tce.editorial import conversation, idea_lane
from tce.editorial import status as job_status
from tce.llm import LLMResult
from tce.models.editorial import EvidenceMoment, EvidenceSource, TopicCandidate
from tce.settings import settings
from tests.editorial_db import create_tables
from tests.unit.test_idea_lane import gates

CLIENT_KEY = "client-" + uuid.uuid4().hex
WS = uuid.uuid4()
IDEA = "I fired my team, then had to call them back"
STORY = "I thought I could do it all. By Saturday I was on the phone asking them to come back."


async def test_the_planning_chat_says_where_to_add_an_idea(editorial_sessionmaker):
    async with editorial_sessionmaker() as s:
        context = await conversation._room_context(s, uuid.uuid4())
    assert '"Add my own idea"' in context
    js = (Path(dashboard.__file__).parent / "workspace.js").read_text(encoding="utf-8")
    assert "<summary>Add my own idea</summary>" in js  # the name it gives is the name on the screen


@pytest.fixture
def site(monkeypatch, tmp_path):
    """The real pages behind a proxy that logs in as a client. `fail_gate` picks the answer."""
    monkeypatch.setattr(settings, "private_access_key", SecretStr("owner-" + uuid.uuid4().hex))
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(uuid.uuid4()))
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{CLIENT_KEY}:{WS}"))

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'idea.db').as_posix()}", poolclass=NullPool)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    asyncio.run(create_tables(engine))
    state: dict = {"fail_gate": None, "sm": sm}

    async def fake_complete(req, *, wait_timeout_s=None):
        async with sm() as s:
            newest = (
                await s.execute(
                    select(EvidenceMoment)
                    .join(EvidenceSource, EvidenceSource.id == EvidenceMoment.source_id)
                    .where(EvidenceSource.source_kind == idea_lane.SPOKEN_KIND)
                    .order_by(EvidenceSource.fetched_at.desc())
                )
            ).scalars().first()
        cand = {
            "moment_ids": [str(newest.id)], "title": newest.lesson_summary,
            "lesson": "Know what each person does before you let them go.", "audience": "coaches",
            "reasons_to_care": ["it happens to every owner"], "public_angle": "What I did not see.",
            "public_safety_notes": "", "gates": gates(state["fail_gate"]), "freshness_role": "evergreen",
            "scores": {"owner_relevance": 4, "useful_lesson": 4, "support_strength": 3},
        }
        return LLMResult(job_id=uuid.uuid4(), text="", structured={"candidates": [cand], "rejections": []},
                         model="claude-opus-5-5")

    monkeypatch.setattr(tce.llm, "complete", fake_complete)
    job_status.clear()
    app = FastAPI()
    app.include_router(dashboard.router)
    for router in (editorial_router.router, editorial_voice.router, ews_router.router):
        app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: sm

    async def _db():
        async with sm() as s:
            yield s
            await s.commit()

    app.dependency_overrides[get_db] = _db
    app.add_middleware(ScopedEditorGuard)

    async def proxy(scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope, headers=[*scope["headers"], (b"x-tce-editor-key", CLIENT_KEY.encode())])
        await app(scope, receive, send)

    uvicorn = pytest.importorskip("uvicorn")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(proxy, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("server did not start")
    try:
        yield {"base": f"http://127.0.0.1:{port}", "state": state}
    finally:
        srv.should_exit = True
        thread.join(timeout=10)
        asyncio.run(engine.dispose())
        job_status.clear()


@pytest.fixture
def page(site):
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        p = browser.new_context(viewport={"width": 360, "height": 800}, device_scale_factor=2,
                                is_mobile=True, has_touch=True).new_page()
        errors: list[str] = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(site["base"] + "/topics")
        p.wait_for_selector("#ownIdea")
        yield p
        browser.close()
    assert not errors, errors


def _shot(page, name: str) -> None:
    if os.environ.get("TCE_SHOT_DIR"):
        page.screenshot(path=str(Path(os.environ["TCE_SHOT_DIR"]) / f"own-idea-{name}.png"))


def _add(page) -> None:
    page.click("#ownIdea > summary")
    page.fill("#ownIdeaLine", IDEA)
    page.fill("#ownIdeaStory", STORY)
    _shot(page, "typed")
    page.click("[data-own-idea]")
    page.wait_for_selector("[data-own-idea][disabled]")
    _shot(page, "checking")


def _rows(site, model):
    async def read():
        async with site["state"]["sm"]() as s:
            return (await s.execute(select(model).where(model.workspace_id == WS))).scalars().all()

    # Playwright's own loop runs in this thread, so the read gets a thread of its own.
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(lambda: asyncio.run(read())).result()


def test_an_idea_that_passes_joins_his_list(site, page):
    _add(page)
    page.wait_for_selector("text=It is on your list.", timeout=15000)
    page.wait_for_selector(f'.card-list article h3:has-text("{IDEA}")')
    _shot(page, "saved")
    assert page.input_value("#ownIdeaLine") == "" and page.input_value("#ownIdeaStory") == ""
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    [source] = _rows(site, EvidenceSource)
    assert source.payload_private["said"] == STORY and source.payload_private["idea"] == IDEA
    [topic] = _rows(site, TopicCandidate)
    assert topic.status == "proposed" and "typed in Topics" in topic.editor_notes
    page.click("#ownIdea [data-open-room]")
    page.wait_for_selector('[data-decide="this_week"]')


def test_an_idea_the_checks_turn_down_can_be_added_right_there(site, page):
    site["state"]["fail_gate"] = "coach_or_event_owner_relevance"
    _add(page)
    page.wait_for_selector("text=The check said no to this one.", timeout=15000)
    _shot(page, "turned-down")
    assert "not something a coach would act on" in page.inner_text(".own-idea-said")
    # In sight without scrolling: above the bar at the bottom.
    assert page.evaluate("""document.querySelector('#ownIdea [data-add-anyway]').getBoundingClientRect().bottom
                            <= document.getElementById('actionBar').getBoundingClientRect().top""")
    page.click("#ownIdea [data-add-anyway]")
    page.wait_for_selector("text=It is on your list.")
    page.wait_for_selector(f'.card-list article h3:has-text("{IDEA}")')
    _shot(page, "added-anyway")


def test_what_he_typed_survives_a_filter_and_a_refusal(site, page):
    page.click("#ownIdea > summary")
    page.fill("#ownIdeaStory", STORY)
    page.click("[data-own-idea]")
    page.wait_for_selector("text=Write your idea in one line first.")
    page.fill("#ownIdeaLine", IDEA)
    page.click(".chip[data-filter] >> nth=1")
    page.wait_for_selector('.chip[data-filter][aria-pressed="true"] >> nth=0')
    page.wait_for_function("document.getElementById('ownIdeaLine') && document.getElementById('ownIdeaLine').value !== ''")
    assert page.input_value("#ownIdeaStory") == STORY
    page.route("**/editorial/spoken-idea", lambda r: r.fulfill(status=503, body=""))
    page.click("[data-own-idea]")
    page.wait_for_selector(".toast.is-bad")
    assert page.input_value("#ownIdeaLine") == IDEA and not page.locator("[data-own-idea][disabled]").count()
