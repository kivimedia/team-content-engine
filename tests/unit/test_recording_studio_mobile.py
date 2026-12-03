"""Phone-width recorder walk-through with a fake camera: the hook chooser. Synthetic data.

Boots the real recorder pages plus the production and editorial routers on a
throwaway SQLite file, then drives headless Chromium at 390x844 with Chromium's
fake media devices. Asserts the chooser layout at phone width (no horizontal
overflow, tap targets), that choosing the second opening calls choose-hook and
rebinds the studio to the new packet version with the chosen opening as the
first spoken phrase, and that a take set with a clip locks the opening.

Skipped when Playwright or its Chromium build is not installed. Nothing here
calls a paid service or a real database.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tce.api import dashboard
from tce.api.routers import content_runs as content_runs_router
from tce.api.routers import editorial as editorial_router
from tce.api.routers import production as prod
from tce.db.session import get_db
from tce.editorial.lineup import week_start_for
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import WeeklyLineup, WeeklyLineupItem
from tce.settings import settings
from tests.editorial_db import create_tables
from tests.unit.test_editorial_packets import good_output

pytest.importorskip("playwright.sync_api")

KEY = "mobile-chooser-" + uuid.uuid4().hex
WS = uuid.UUID("beefbeef-1111-4111-8111-111111111111")
PHONE = {"width": 390, "height": 844}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _seed(sessionmaker, rank=1, scripts=True) -> dict:
    output = good_output()
    if scripts:
        # Each opening with its whole script, as the early write leaves them (T-24293).
        from tests.unit.test_recording_hook_choice import with_scripts

        output["hook_options"] = with_scripts(output)
    cand = TopicCandidate(
        id=uuid.uuid4(),
        workspace_id=WS,
        week_start=datetime(2026, 9, 14),
        moment_ids=["11111111-1111-1111-1111-111111111111"],
        title="Plan the course from the problems" if rank == 1 else f"Script {rank}",
        lesson="Start from what the person can do afterward.",
        audience="coaches",
        public_angle="The outline question.",
        gates={},
        status="selected",
    )
    packet = RecordingPacket(
        id=uuid.uuid4(),
        workspace_id=WS,
        candidate_id=cand.id,
        version=1,
        bullets=output["bullets"],
        script_phrases=output["script_phrases"],
        facebook_post=output["facebook_post"],
        linkedin_post=output["linkedin_post"],
        interviewer_prompt=output["interviewer_prompt"],
        hook_options=output["hook_options"],
        selected_hook_id=output["selected_hook_id"],
        beats=output["beats"],
        citations_private=[],
        public_safety={"status": "clean", "issues": []},
        status="ready",
    )
    async with sessionmaker() as s:
        s.add_all([cand, packet])
        # The studio lists this week's lineup, so a recordable idea lives in it.
        if rank == 1:
            lineup = WeeklyLineup(id=uuid.uuid4(), workspace_id=WS, week_start=week_start_for(None))
            s.add(lineup)
        else:
            from sqlalchemy import select
            lineup = (await s.execute(select(WeeklyLineup))).scalar_one()
        await s.flush()
        s.add(WeeklyLineupItem(
            id=uuid.uuid4(), workspace_id=WS, lineup_id=lineup.id, candidate_id=cand.id,
            rank=rank, slot="primary", lane="other",
        ))
        await s.commit()
    return {
        "candidate_id": str(cand.id),
        "packet_id": str(packet.id),
        "hooks": output["hook_options"],
    }


@pytest.fixture
def studio(monkeypatch, tmp_path):
    """The recorder served at http://127.0.0.1:<port>/ behind a fake authenticating proxy."""
    monkeypatch.setattr(settings, "private_access_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(WS))
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path / "rec"))
    monkeypatch.setattr(settings, "production_google_export", "off")

    db_path = (tmp_path / "studio.db").as_posix()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    sessionmaker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def prepare():
        await create_tables(engine)
        return await _seed(sessionmaker)

    seeded = asyncio.run(prepare())
    monkeypatch.setattr(prod, "session_factory", lambda: sessionmaker)

    app = FastAPI()
    app.include_router(dashboard.router)
    app.include_router(prod.router, prefix="/api/v1")
    app.include_router(editorial_router.router, prefix="/api/v1")
    # The page asks whether a worker is running before he presses anything, so the
    # harness serves that route too rather than letting it 404 into the console.
    app.include_router(content_runs_router.router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: sessionmaker

    async def _db():
        async with sessionmaker() as s:
            yield s
            await s.commit()

    app.dependency_overrides[get_db] = _db

    async def proxy(scope, receive, send):
        # The browser never holds the key; nginx injects it after Basic Auth.
        if scope["type"] == "http" and scope["path"].startswith("/api/v1/"):
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"x-tce-editor-key"]
            headers.append((b"x-tce-editor-key", KEY.encode()))
            scope = dict(scope, headers=headers)
        await app(scope, receive, send)

    import uvicorn

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(proxy, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("recorder server did not start")
    try:
        yield {"base": f"http://127.0.0.1:{port}", "sessionmaker": sessionmaker, **seeded}
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        asyncio.run(engine.dispose())


LAYOUT_JS = """
() => {
  const vw = window.innerWidth;
  const cards = [...document.querySelectorAll('#hookView .hook-option')];
  const buttons = [...document.querySelectorAll('#hookView .hook-use')];
  const rect = (el) => el.getBoundingClientRect();
  return {
    overflowX: document.documentElement.scrollWidth > vw + 1,
    cardCount: cards.length,
    cardsStacked: cards.every((c, i) => i === 0 || rect(c).top >= rect(cards[i - 1]).bottom - 1),
    cardsFit: cards.every((c) => rect(c).left >= 0 && rect(c).right <= vw + 1),
    smallTargets: buttons.filter((b) => rect(b).height < 44).length,
    firstRank: cards[0]?.querySelector('.hook-rank')?.textContent,
    rationales: cards.map((c) => c.querySelector('.hook-why')?.textContent || ''),
  };
}
"""


def test_phone_hook_chooser_selects_a_new_version_and_locks_after_a_clip(studio, tmp_path):
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    hooks = studio["hooks"]
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE,
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")

        # Choosing the opening is its own step now, before the studio opens.
        chooser = page.locator("#hookView")
        chooser.wait_for(state="visible")
        layout = page.evaluate(LAYOUT_JS)
        assert layout["overflowX"] is False, layout
        assert layout["cardCount"] == 3
        assert layout["cardsStacked"] and layout["cardsFit"], layout
        assert layout["smallTargets"] == 0, layout
        assert (
            layout["firstRank"].startswith("Recommended")
            and "current opening" in layout["firstRank"]
        )
        assert all(r.startswith("Why (private):") for r in layout["rationales"]), layout
        # The studio is not reached until the opening is chosen.
        assert page.locator("#studioView").is_hidden()
        page.screenshot(path=str(tmp_path / "hook-chooser-phone.png"))

        with page.expect_response(
            lambda r: "/choose-hook" in r.url and r.request.method == "POST"
        ) as chosen:
            page.locator("#hookView .hook-option").nth(1).locator(".hook-use").click()
        assert chosen.value.status == 200
        chooser.wait_for(state="hidden")
        second_text = hooks[1]["text"]
        # ...and then the studio opens on the script, with that opening in it.
        page.wait_for_selector("#studioView:not([hidden])")
        page.click("#scriptTab")
        first_line = page.locator("#reader .reader-line").first.text_content()
        assert first_line.endswith(second_text), first_line
        page.screenshot(path=str(tmp_path / "hook-chosen-phone.png"))

        # The studio is now bound to version 2 with its own draft take set.
        queue = page.evaluate(
            "() => fetch('/api/v1/production/recording-queue').then((r) => r.json())"
        )
        idea = queue["ideas"][0]
        assert idea["packet_version"] == 2 and idea["selected_hook_id"] == hooks[1]["id"]
        assert idea["packet_id"] != studio["packet_id"]
        assert idea["active_session_status"] == "draft"

        # A clip binds that take set; reopening the idea offers no chooser and says why.
        clip = page.evaluate(
            """(sid) => fetch(`/api/v1/production/recording-sessions/${sid}/clips`, {
                 method: 'POST', headers: {'Content-Type': 'application/json'},
                 body: JSON.stringify({local_clip_id: crypto.randomUUID(),
                                       mime_type: 'video/webm', extension: 'webm'}),
               }).then((r) => r.status)""",
            idea["active_session_id"],
        )
        assert clip == 201
        page.click("#homeButton")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        # A bound take set skips the opening step entirely and says why in the studio.
        page.wait_for_selector("#hookPanel .hook-lock")
        assert page.locator("#hookView").is_hidden()
        assert page.locator("#hookChooser").is_hidden()
        lock = page.locator("#hookPanel .hook-lock").text_content()
        assert "locked" in lock and "v2" in lock, lock
        refused = page.evaluate(
            """(pid) => fetch(`/api/v1/editorial/packets/${pid}/choose-hook`, {
                 method: 'POST', headers: {'Content-Type': 'application/json'},
                 body: JSON.stringify({hook_id: 'hook-3'}),
               }).then((r) => r.status)""",
            idea["packet_id"],
        )
        assert refused == 409
        page.screenshot(path=str(tmp_path / "hook-locked-phone.png"))
        browser.close()

    # The deliberate refused probe above logs one 409 in the console; nothing else may.
    unexpected = [e for e in errors if "409" not in e]
    assert not unexpected, unexpected
    Path(tmp_path / "hook-chooser-report.json").write_text(json.dumps(layout, indent=2))


async def _set_hook_text(sessionmaker, packet_id: str, hook_id: str, text: str) -> None:
    async with sessionmaker() as s:
        row = await s.get(RecordingPacket, uuid.UUID(packet_id))
        options = [dict(option) for option in row.hook_options]
        chosen = next(option for option in options if option["id"] == hook_id)
        chosen["text"] = text
        if isinstance(chosen.get("script"), dict):
            chosen["script"] = {
                **chosen["script"],
                "script_phrases": [text, *chosen["script"]["script_phrases"][1:]],
            }
        row.hook_options = options
        await s.commit()


FLAG_BOX_JS = """
() => {
  const box = document.getElementById('hookViewFlags');
  const r = box.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + 12, r.top + 12);
  return {
    overflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
    fits: r.left >= 0 && r.right <= window.innerWidth + 1,
    uncovered: Boolean(hit && box.contains(hit)),
    items: [...box.querySelectorAll('li')].map((li) => li.textContent),
    link: box.querySelector('a') ? box.querySelector('a').getAttribute('href') : null,
  };
}
"""


def test_a_flagged_opening_keeps_the_studio_closed_and_says_why(studio, tmp_path):
    """28-Sep review: he picked an opening that makes a promise, the new version
    came back a draft, and the studio still said "Opening changed", opened a take
    set on it and let him record. The studio now stays shut, names the flagged
    line, and a clean opening chosen next opens it on the new version."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    promise = "This course plan works every time, guaranteed."
    asyncio.run(_set_hook_text(studio["sessionmaker"], studio["packet_id"], "hook-2", promise))
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        opened: list[str] = []
        page.on(
            "request",
            lambda r: opened.append(r.url)
            if r.method == "POST" and r.url.endswith("/recording-sessions")
            else None,
        )

        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible")
        with page.expect_response(
            lambda r: "/choose-hook" in r.url and r.request.method == "POST"
        ) as chosen:
            page.locator("#hookView .hook-option").nth(1).locator(".hook-use").click()
        assert chosen.value.status == 200
        flagged = chosen.value.json()
        assert flagged["status"] == "draft"

        # No take set on the flagged version, and he stays on the choice.
        page.wait_for_timeout(1500)
        assert opened == [], opened
        assert page.locator("#studioView").is_hidden()
        page.locator("#hookViewFlags").wait_for(state="visible", timeout=5000)
        box = page.evaluate(FLAG_BOX_JS)
        assert len(box["items"]) == 1 and box["items"][0].startswith(
            "Line 1 makes a promise: "
        ), box
        assert box["overflowX"] is False and box["fits"] and box["uncovered"], box
        assert box["link"].endswith(f"/scripts/{flagged['id']}"), box
        # The choices are the new version's: the one he picked is the current one.
        current = page.locator("#hookView .hook-option.is-current .hook-text")
        assert current.text_content() == promise
        page.screenshot(path=str(tmp_path / "flagged-opening-phone.png"))

        # A clean opening chosen next: ready again, and the take set opens on it.
        with page.expect_response(
            lambda r: "/choose-hook" in r.url and r.request.method == "POST"
        ) as fixed, page.expect_response(
            lambda r: r.url.endswith("/recording-sessions") and r.request.method == "POST",
            timeout=60000,
        ) as take_set:
            # By id: his pick (the flagged one) is now the recommended, first card.
            page.locator("#hookView .hook-option[data-hook-id='hook-1'] .hook-use").click()
        assert fixed.value.status == 200
        assert (fixed.value.json()["version"], fixed.value.json()["status"]) == (3, "ready")
        assert take_set.value.status == 201
        assert take_set.value.json()["session"]["packet_version"] == 3
        page.wait_for_selector("#studioView:not([hidden])")
        queue = page.evaluate(
            "() => fetch('/api/v1/production/recording-queue').then((r) => r.json())"
        )
        assert queue["count"] == 1
        assert queue["ideas"][0]["packet_version"] == 3
        assert queue["ideas"][0]["active_session_status"] == "draft"
        page.screenshot(path=str(tmp_path / "flagged-then-clean-phone.png"))
        context.close()
        browser.close()

    assert not errors, errors


def test_a_landscape_camera_is_previewed_and_recorded_as_a_vertical_video(studio, tmp_path):
    """Chromium's fake camera is landscape, which is exactly what Ziv's Android
    Chrome handed back on 22-Sep: every clip came out 2288x1288 and cut off the
    top of his head. What the preview shows must be what the recorder gets."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        # Chromium's fake camera is portrait inside a phone context, which is the
        # case that always worked. Android Chrome hands back a LANDSCAPE camera on
        # a portrait phone, so the test has to hand the page one too, or it proves
        # nothing: this version of the test passed against the unfixed code.
        page.add_init_script(
            """
            const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (constraints) => {
              const stream = await real(constraints);
              const canvas = document.createElement('canvas');
              canvas.width = 1280; canvas.height = 720;
              const context2d = canvas.getContext('2d');
              const paint = () => {
                context2d.fillStyle = '#123'; context2d.fillRect(0, 0, 1280, 720);
                requestAnimationFrame(paint);
              };
              paint();
              const landscape = canvas.captureStream(30);
              // Android reported NO size at all the instant the camera opened, so
              // the app read 0x0, called it portrait and skipped the crop: the
              // take came back 2288x1716 with the fix already live.
              landscape.getVideoTracks().forEach((track) => { track.getSettings = () => ({}); });
              stream.getAudioTracks().forEach((track) => landscape.addTrack(track));
              return landscape;
            };
            """
        )
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")

        shapes = page.wait_for_function(
            """() => {
                 const preview = document.getElementById('camera').srcObject;
                 const track = preview && preview.getVideoTracks()[0];
                 const settings = track && track.getSettings();
                 if (!settings || !settings.width) return null;
                 return {preview: [settings.width, settings.height],
                         audio: preview.getAudioTracks().length};
               }""",
            timeout=20000,
        ).json_value()

        # Words on top, video below: the lens is at the top of the phone, and text
        # read from the lower half pulls the eyes down and away from it (23-Sep).
        def tops():
            return page.evaluate(
                """() => ({reader: document.querySelector('.reader-shell').getBoundingClientRect().top,
                          camera: document.querySelector('.camera-stage').getBoundingClientRect().top,
                          cameraBottom: document.querySelector('.camera-stage').getBoundingClientRect().bottom,
                          finish: document.getElementById('finishSessionButton').getBoundingClientRect().top})"""
            )
        idle = tops()
        assert idle["reader"] < idle["camera"], f"the words are below the video: {idle}"
        page.evaluate(
            "() => { document.getElementById('studioView').classList.add('is-recording');"
            " document.body.classList.add('rec-live'); }"
        )
        live = tops()
        assert live["reader"] < live["camera"], f"while recording the words are below the video: {live}"
        assert live["camera"] <= live["finish"] <= live["cameraBottom"], (
            f"Finish is not on the foot of the video: {live}"
        )
        page.evaluate(
            "() => { document.getElementById('studioView').classList.remove('is-recording');"
            " document.body.classList.remove('rec-live'); }"
        )

        width, height = shapes["preview"]
        assert height > width, f"the preview is still landscape: {width}x{height}"
        assert abs(width / height - 9 / 16) < 0.02, f"{width}x{height} is not 9:16"
        assert shapes["audio"] == 1, "the cropped stream lost the microphone"
        page.screenshot(path=str(tmp_path / "studio-portrait.png"))
        context.close()
        browser.close()


def test_a_portrait_camera_is_used_whole_and_never_cropped(studio, tmp_path):
    """Cropping is the last resort, not the plan: a phone that HAS a portrait mode
    must be recorded untouched, or he sees himself "zoomed in A LOT" for nothing."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        # A phone with a real portrait mode: 720x1280 when asked, landscape if not.
        page.add_init_script(
            """
            window.__opened = [];
            const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (constraints) => {
              const video = constraints.video || {};
              const wants = video.width && (video.width.exact || video.width.ideal);
              const tall = video.height && (video.height.exact || video.height.ideal);
              const portrait = Boolean(tall && wants && tall > wants);
              window.__opened.push(portrait ? 'portrait' : 'landscape');
              const stream = await real(constraints);
              const canvas = document.createElement('canvas');
              canvas.width = portrait ? 720 : 1280;
              canvas.height = portrait ? 1280 : 720;
              const ctx = canvas.getContext('2d');
              const paint = () => {
                ctx.fillStyle = '#123';
                ctx.fillRect(0, 0, canvas.width, canvas.height);
                requestAnimationFrame(paint);
              };
              paint();
              const made = canvas.captureStream(30);
              stream.getAudioTracks().forEach((track) => made.addTrack(track));
              return made;
            };
            """
        )
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")

        shape = page.wait_for_function(
            """() => {
                 const preview = document.getElementById('camera').srcObject;
                 const track = preview && preview.getVideoTracks()[0];
                 const settings = track && track.getSettings();
                 if (!settings || !settings.width) return null;
                 return [settings.width, settings.height];
               }""",
            timeout=20000,
        ).json_value()
        assert shape == [720, 1280], f"a portrait camera was not used as it came: {shape}"
        assert page.evaluate("() => window.__opened[0]") == "portrait", (
            "the portrait camera was not even asked for first"
        )
        context.close()
        browser.close()


def test_the_camera_ladder_never_holds_two_cameras_open(studio, tmp_path):
    """His phone's camera report, 22-Sep: exact 1080x1920 came back 1920x1080, and
    every attempt after it failed with NotReadableError, because the ladder kept
    that stream open while asking for the next. Android opens ONE camera. The
    720x1280 portrait mode was never even tried."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        page.add_init_script(
            """
            window.__live = [];
            window.__busy = 0;
            const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (constraints) => {
              if (window.__live.some((t) => t.readyState === 'live')) {
                window.__busy += 1;
                throw new DOMException('Could not start video source', 'NotReadableError');
              }
              const v = constraints.video || {};
              const w = v.width && (v.width.exact || v.width.ideal);
              const h = v.height && (v.height.exact || v.height.ideal);
              // Like his phone: 1080x1920 is answered in landscape; 720x1280 is a
              // real portrait mode; anything else is 1920x1440 landscape.
              let size = [1920, 1440];
              if (w === 1080 && h === 1920) size = [1920, 1080];
              if (w === 720 && h === 1280) size = [720, 1280];
              const stream = await real(constraints);
              stream.getVideoTracks().forEach((t) => t.stop());
              const canvas = document.createElement('canvas');
              [canvas.width, canvas.height] = size;
              const ctx = canvas.getContext('2d');
              const paint = () => {
                ctx.fillStyle = '#123'; ctx.fillRect(0, 0, canvas.width, canvas.height);
                requestAnimationFrame(paint);
              };
              paint();
              const made = canvas.captureStream(30);
              made.getVideoTracks().forEach((t) => window.__live.push(t));
              stream.getAudioTracks().forEach((t) => made.addTrack(t));
              return made;
            };
            """
        )
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")

        shape = page.wait_for_function(
            """() => {
                 const preview = document.getElementById('camera').srcObject;
                 const track = preview && preview.getVideoTracks()[0];
                 const s = track && track.getSettings();
                 return s && s.width ? [s.width, s.height] : null;
               }""",
            timeout=30000,
        ).json_value()
        busy = page.evaluate("() => window.__busy")
        assert busy == 0, f"{busy} attempt(s) hit a camera the ladder itself still held open"
        assert shape == [720, 1280], f"the phone's real portrait mode was not found: {shape}"
        context.close()
        browser.close()


TAPPABLE_JS = """(ids) => ids.map((id) => {
  const b = document.getElementById(id);
  const r = b.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return {id, shown: getComputedStyle(b).display !== 'none' && r.height > 0,
          inside: r.top >= 0 && r.bottom <= innerHeight, tappable: !!hit && (hit === b || b.contains(hit)),
          hit: hit && (hit.id || hit.className)};
})"""


def test_split_screen_recording_can_always_be_stopped_and_the_layouts_switch(studio, tmp_path):
    """23-Sep, in split screen: "I need a way ... to click a stop recording button!
    I am stuck". Pause and Finish were painted but the video sat on top of them,
    so every tap hit the video. Pressed for real, in a half-height window."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    split = {"width": 390, "height": 420}
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=split, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")

        # Points / Full script sit UNDER the words, so the words are nearest the lens.
        order = page.evaluate(
            "() => ({tabs: document.querySelector('.reader-main > .tabs').getBoundingClientRect().top,"
            " reader: document.getElementById('reader').getBoundingClientRect().top})"
        )
        assert order["reader"] < order["tabs"], f"the tabs are above the words: {order}"

        page.wait_for_timeout(1500)
        page.click("#recordButton")
        page.wait_for_function(
            "() => document.getElementById('studioView').classList.contains('is-recording')",
            timeout=20000,
        )
        buttons = page.evaluate(TAPPABLE_JS, ["pauseButton", "finishClipButton", "finishSessionButton"])
        for b in buttons:
            assert b["shown"] and b["inside"] and b["tappable"], f"cannot stop the take: {b}"
        assert page.locator("#finishClipButton").inner_text().startswith("Stop")
        page.screenshot(path=str(tmp_path / "split-recording.png"))

        # Stop really stops: the take is kept and the full bar comes back.
        page.click("#finishClipButton")
        page.wait_for_function(
            "() => !document.getElementById('studioView').classList.contains('is-recording')",
            timeout=20000,
        )

        # Swap: video on top, words below - and the buttons follow to the seam:
        # the Points bar above the words, the recording buttons at the foot of
        # the video ("when script is bottom the buttons of it are on the top").
        page.click("#flipLayoutButton")
        swapped = page.evaluate(
            """() => ({camera: document.querySelector('.camera-stage').getBoundingClientRect().top,
                      reader: document.querySelector('.reader-shell').getBoundingClientRect().top,
                      tabs: document.querySelector('.reader-main > .tabs').getBoundingClientRect().top,
                      words: document.getElementById('reader').getBoundingClientRect().top})"""
        )
        assert swapped["camera"] < swapped["reader"], f"the swap did not put the video on top: {swapped}"
        assert swapped["tabs"] < swapped["words"], f"swapped, the Points bar is not above the words: {swapped}"
        page.click("#recordButton")
        page.wait_for_function(
            "() => document.getElementById('studioView').classList.contains('is-recording')",
            timeout=20000,
        )
        seam = page.evaluate(
            """() => ({cameraBottom: document.querySelector('.camera-stage').getBoundingClientRect().bottom,
                      reader: document.querySelector('.reader-shell').getBoundingClientRect().top,
                      finish: document.getElementById('finishSessionButton').getBoundingClientRect().bottom})"""
        )
        assert seam["finish"] <= seam["cameraBottom"] + 1 and seam["finish"] <= seam["reader"] + 1, (
            f"swapped and recording, the buttons are not at the foot of the video: {seam}"
        )
        for b in page.evaluate(TAPPABLE_JS, ["pauseButton", "finishClipButton", "finishSessionButton"]):
            assert b["tappable"], f"swapped, a recording button cannot be tapped: {b}"
        page.screenshot(path=str(tmp_path / "split-swapped-recording.png"))
        page.click("#finishClipButton")
        page.wait_for_function(
            "() => !document.getElementById('studioView').classList.contains('is-recording')",
            timeout=20000,
        )
        page.click("#flipLayoutButton")

        # Words over the video: the video fills the studio, the words float over it
        # on a see-through backing, and the rail buttons stay reachable.
        page.click("#overlayButton")
        over = page.evaluate(
            """() => { const v = document.getElementById('studioView').getBoundingClientRect();
                 const c = document.querySelector('.camera-stage').getBoundingClientRect();
                 const r = document.querySelector('.reader-shell').getBoundingClientRect();
                 return {studio: [v.top, v.bottom], camera: [c.top, c.bottom], reader: [r.top, r.bottom],
                         readerBg: getComputedStyle(document.getElementById('reader')).backgroundColor,
                         text: getComputedStyle(document.getElementById('reader')).color,
                         pressed: document.getElementById('overlayButton').getAttribute('aria-pressed')}; }"""
        )
        assert over["pressed"] == "true"
        assert over["camera"][0] <= over["studio"][0] + 1, f"the video does not start at the top: {over}"
        assert over["camera"][1] - over["camera"][0] >= 0.6 * (over["studio"][1] - over["studio"][0]), over
        assert over["reader"][0] < over["camera"][1] and over["reader"][1] > over["camera"][0], (
            f"the words are not over the video: {over}"
        )
        assert over["readerBg"] in ("rgba(0, 0, 0, 0)", "transparent"), over["readerBg"]
        # The whole frame, not a fill-the-screen crop: "shows me zoomed in - BAD".
        assert page.evaluate(
            "() => getComputedStyle(document.getElementById('camera')).objectFit"
        ) == "contain"
        assert over["text"] == "rgb(255, 255, 255)", over["text"]
        # Text size controls appear only while the camera is recording. After
        # Stop, the overlay and swap controls remain reachable in idle mode.
        rail = page.evaluate(TAPPABLE_JS, ["overlayButton", "flipLayoutButton"])
        for b in rail:
            assert b["tappable"], f"a rail button is covered in overlay mode: {b}"
        assert page.locator("#textBigger").is_hidden()
        assert page.locator("#textSmaller").is_hidden()
        page.screenshot(path=str(tmp_path / "split-overlay.png"))
        context.close()
        browser.close()



def test_a_huge_three_by_four_camera_is_recorded_as_full_hd_nine_by_sixteen(studio, tmp_path):
    """Take c2e0b4fb, 23-Sep: his phone's camera answered 3000x4000. Passed through
    whole it showed black bands above and below (3:4 in a 9:16 box) and recorded
    at 20 fps (12 megapixels a frame). The video must come out 1080x1920."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        page = context.new_page()
        page.add_init_script(
            """
            const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (constraints) => {
              const stream = await real(constraints);
              stream.getVideoTracks().forEach((t) => t.stop());
              const canvas = document.createElement('canvas');
              canvas.width = 3000; canvas.height = 4000;
              const ctx = canvas.getContext('2d');
              const paint = () => { ctx.fillStyle = '#123'; ctx.fillRect(0, 0, 3000, 4000); requestAnimationFrame(paint); };
              paint();
              const made = canvas.captureStream(30);
              stream.getAudioTracks().forEach((t) => made.addTrack(t));
              return made;
            };
            """
        )
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")
        shape = page.wait_for_function(
            """() => {
                 const preview = document.getElementById('camera').srcObject;
                 const track = preview && preview.getVideoTracks()[0];
                 const s = track && track.getSettings();
                 return s && s.width ? [s.width, s.height] : null;
               }""",
            timeout=30000,
        ).json_value()
        assert shape == [1080, 1920], f"a 3000x4000 camera was not turned into full HD 9:16: {shape}"
        context.close()
        browser.close()


async def _drop_script(sessionmaker, packet_id: str, hook_id: str) -> None:
    async with sessionmaker() as s:
        row = await s.get(RecordingPacket, uuid.UUID(packet_id))
        options = [dict(option) for option in row.hook_options]
        next(option for option in options if option["id"] == hook_id).pop("script", None)
        row.hook_options = options
        await s.commit()


def _phone(pw):
    from playwright.sync_api import Error as PlaywrightError

    try:
        browser = pw.chromium.launch(
            headless=True,
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
        )
    except PlaywrightError as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"Chromium is not installed for Playwright: {exc}")
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
        permissions=["camera", "microphone"],
    )
    return browser, context.new_page()


PROGRESS_JS = """
(hookId) => {
  const card = document.querySelector(`#hookView .hook-option[data-hook-id="${hookId}"]`);
  const el = card.querySelector('.hook-use');
  const note = card.querySelector('.hook-note');
  const r = el.getBoundingClientRect();
  const style = getComputedStyle(el);
  // What is really on top at the middle of the line: nothing may cover it.
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  const nav = document.getElementById('bottomNav');
  const navTop = nav ? nav.getBoundingClientRect().top : window.innerHeight;
  const notice = document.getElementById('notice');
  return {
    text: el.textContent,
    note: note ? note.textContent : null,
    noteFontPx: note ? parseFloat(getComputedStyle(note).fontSize) : null,
    onScreen: r.top >= 0 && r.bottom <= Math.min(window.innerHeight, navTop) + 1,
    uncovered: Boolean(hit && (hit === el || el.contains(hit))),
    fits: r.left >= 0 && r.right <= window.innerWidth + 1,
    fontPx: parseFloat(style.fontSize),
    opacity: parseFloat(style.opacity),
    overflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
    toastShown: Boolean(notice && !notice.hidden),
    studioHidden: document.getElementById('studioView').hidden,
    othersDisabled: [...document.querySelectorAll('#hookView .hook-use')].every((b) => b.disabled),
  };
}
"""


def test_a_pick_waits_for_its_whole_script_with_a_progress_line(studio, tmp_path, monkeypatch):
    """T-24293: the third opening had no whole script yet. The page says it is
    writing, keeps the recorder shut, and opens it on the script written for
    that opening, so line two follows from it."""
    from playwright.sync_api import sync_playwright

    from tce.editorial import packets as packets_mod
    from tce.llm import LLMUnavailable

    asyncio.run(_drop_script(studio["sessionmaker"], studio["packet_id"], "hook-3"))
    third = studio["hooks"][2]["text"]

    class Result:
        def __init__(self, data):
            self.structured, self.text, self.job_id = data, "", uuid.uuid4()

    async def complete(request, *, wait_timeout_s=None, **_kw):
        if wait_timeout_s == 0:
            raise LLMUnavailable("timeout", "queued", job_id=uuid.uuid4())
        await asyncio.sleep(7)  # the writer takes a while
        from tests.unit.test_recording_hook_choice import script_for

        return Result({"scripts": [{"hook_id": "hook-3", **script_for(third, "hook 3")}]})

    monkeypatch.setattr(packets_mod._llm, "complete", complete)
    with sync_playwright() as pw:
        browser, page = _phone(pw)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible")
        hint = page.locator("#hookView .hook-view-hint").text_content()
        assert "whole script" in hint and "stays the same" not in hint, hint

        page.locator("#hookView .hook-option").nth(2).locator(".hook-use").click()
        page.wait_for_function(
            "() => document.querySelector('#hookView .hook-option[data-hook-id=\"hook-3\"] .hook-use')"
            ".textContent.includes('Writing')",
            timeout=5000,
        )
        during = page.evaluate(PROGRESS_JS, "hook-3")
        # On the button he pressed, on screen, uncovered, full strength, readable.
        assert during["onScreen"] and during["uncovered"] and during["fits"], during
        assert not during["overflowX"] and during["opacity"] == 1, during
        assert during["fontPx"] >= 15, during
        assert during["studioHidden"] and during["othersDisabled"], during
        page.wait_for_function(
            "() => /\\(\\d+s so far\\)/.test(document.querySelector("
            "'#hookView .hook-option[data-hook-id=\"hook-3\"] .hook-use').textContent)",
            timeout=10000,
        )
        page.screenshot(path=str(tmp_path / "hook-writing-phone.png"))

        try:
            page.wait_for_selector("#studioView:not([hidden])", timeout=30000)
        except Exception:
            raise AssertionError(page.evaluate(PROGRESS_JS, "hook-3")) from None
        page.click("#scriptTab")
        lines = page.locator("#reader .reader-line").all_text_contents()
        assert lines[0].endswith(third), lines
        assert lines[1].endswith("Here is the hook 3 part people skip."), lines
        page.screenshot(path=str(tmp_path / "hook-written-phone.png"))
        browser.close()
    assert not errors, errors


def test_no_writer_capacity_keeps_the_opening_and_says_so(studio, tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    from tce.editorial import status as job_status

    asyncio.run(_drop_script(studio["sessionmaker"], studio["packet_id"], "hook-2"))

    async def parked(_session, **_kw):
        return datetime(2026, 11, 23, 17, 0)

    monkeypatch.setattr(job_status, "capacity_park", parked)
    with sync_playwright() as pw:
        browser, page = _phone(pw)
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible")
        page.locator("#hookView .hook-option").nth(1).locator(".hook-use").click()
        page.wait_for_selector("#hookView .hook-option[data-hook-id='hook-2'] .hook-note")
        after = page.evaluate(PROGRESS_JS, "hook-2")
        assert "Claude limit" in after["note"] and "matches its first line" in after["note"], after
        assert after["noteFontPx"] >= 15, after
        # Said in the card, never as a toast floating over the other openings.
        assert not after["toastShown"], after
        assert after["text"] == "Use this opening" and after["studioHidden"], after
        assert not after["othersDisabled"], after
        page.wait_for_timeout(800)  # the smooth scroll that brings the note into view
        box = page.evaluate(
            """() => { const n = document.querySelector('#hookView .hook-note').getBoundingClientRect();
                       const nav = document.getElementById('bottomNav').getBoundingClientRect();
                       return {top: n.top, bottom: n.bottom, navTop: nav.top}; }"""
        )
        assert box["top"] >= 0 and box["bottom"] <= box["navTop"] + 1, box
        page.screenshot(path=str(tmp_path / "hook-no-capacity-phone.png"))
        browser.close()
    queue = asyncio.run(_queue_versions(studio["sessionmaker"]))
    assert queue == [1]


async def _queue_versions(sessionmaker) -> list[int]:
    from sqlalchemy import select

    async with sessionmaker() as s:
        return [r.version for r in (await s.execute(select(RecordingPacket))).scalars().all()]


def test_phone_opening_is_asked_again_on_a_video_answered_before(studio, tmp_path):
    """T-27290 (3-Dec): the batch's second video opened straight in the studio
    because the phone remembered an earlier answer for that script version. Every
    video asks its opening, recommended first, until a clip binds the take set."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    cid = studio["candidate_id"]
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
            )
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(
            viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True,
            permissions=["camera", "microphone"],
        )
        # What the phone carried on 3-Dec: this version answered on an earlier visit.
        context.add_init_script(f"localStorage.setItem('tce-hook-chosen-{cid}-v1', '1')")
        page = context.new_page()
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible", timeout=10000)
        layout = page.evaluate(LAYOUT_JS)
        assert layout["overflowX"] is False, layout
        assert layout["cardCount"] == 3 and layout["smallTargets"] == 0, layout
        assert layout["firstRank"].startswith("Recommended"), layout
        assert page.locator("#studioView").is_hidden()
        page.screenshot(path=str(tmp_path / "opening-asked-again-phone.png"))

        # Keeping the recommended one opens the studio, and that Record press records.
        page.locator("#hookView .hook-option").first.locator(".hook-use").click()
        page.wait_for_selector("#studioView:not([hidden])")
        page.wait_for_timeout(1000)
        page.click("#recordButton")
        page.wait_for_function(
            "() => document.getElementById('studioView').classList.contains('is-recording')",
            timeout=20000,
        )
        assert page.locator("#hookChooser").is_hidden()
        browser.close()


OWN_JS = """
() => {
  const box = document.querySelector('#hookView .hook-own');
  const input = box.querySelector('.hook-own-input');
  const use = box.querySelector('.hook-own-use');
  const vw = window.innerWidth;
  const r = (el) => el.getBoundingClientRect();
  const last = [...document.querySelectorAll('#hookView .hook-option')].pop();
  return {
    overflowX: document.documentElement.scrollWidth > vw + 1,
    fits: r(box).left >= 0 && r(box).right <= vw + 1,
    belowTheOpenings: r(box).top >= r(last).bottom - 1,
    inputFontPx: parseFloat(getComputedStyle(input).fontSize),
    buttonHeight: r(use).height,
    buttonDisabled: use.disabled,
    label: box.querySelector('.hook-own-label').textContent,
  };
}
"""


def test_phone_he_writes_his_own_opening_and_the_script_follows_it(studio, tmp_path, monkeypatch):
    """T-27344 (3-Dec call): the opening step offered only the suggested openings.
    He types his own line, it becomes the opening, and line two follows from it."""
    from playwright.sync_api import sync_playwright

    from tce.editorial import packets as packets_mod
    from tce.llm import LLMUnavailable

    mine = "Most coaches plan the lessons first, and that is why nobody finishes."

    class Result:
        def __init__(self, data):
            self.structured, self.text, self.job_id = data, "", uuid.uuid4()

    async def complete(request, *, wait_timeout_s=None, **_kw):
        if wait_timeout_s == 0:
            raise LLMUnavailable("timeout", "queued", job_id=uuid.uuid4())
        await asyncio.sleep(4)  # the writer takes a while
        import json

        from tests.unit.test_recording_hook_choice import script_for

        listed = json.loads(
            request.messages[0]["content"]
            .split("THE OPENINGS TO WRITE A WHOLE SCRIPT FOR:\n", 1)[1]
            .split("\n\nEVIDENCE", 1)[0]
        )
        return Result({"scripts": [{"hook_id": h["hook_id"], **script_for(h["text"], "own")} for h in listed]})

    monkeypatch.setattr(packets_mod._llm, "complete", complete)
    with sync_playwright() as pw:
        browser, page = _phone(pw)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible")
        before = page.evaluate(OWN_JS)
        assert not before["overflowX"] and before["fits"] and before["belowTheOpenings"], before
        assert before["inputFontPx"] >= 16 and before["buttonHeight"] >= 44, before
        assert before["buttonDisabled"] and before["label"] == "Or write your own opening", before
        # The existing openings stay exactly as they were: three cards, three buttons.
        layout = page.evaluate(LAYOUT_JS)
        assert layout["cardCount"] == 3 and layout["smallTargets"] == 0, layout

        page.fill("#hookView .hook-own-input", mine)
        page.locator("#hookView .hook-own").scroll_into_view_if_needed()
        page.screenshot(path=str(tmp_path / "own-opening-typed-phone.png"))
        page.click("#hookView .hook-own-use")
        page.wait_for_function(
            "() => /Writing|Saving/.test(document.querySelector('#hookView .hook-own-state').textContent)",
            timeout=5000,
        )
        assert page.locator("#studioView").is_hidden()
        page.screenshot(path=str(tmp_path / "own-opening-writing-phone.png"))
        try:
            page.wait_for_selector("#studioView:not([hidden])", timeout=30000)
        except Exception:
            raise AssertionError(page.locator("#hookView .hook-own-state").text_content()) from None
        page.click("#scriptTab")
        lines = page.locator("#reader .reader-line").all_text_contents()
        assert lines[0].endswith(mine), lines
        assert lines[1].endswith("Here is the own part people skip."), lines

        # Next time the opening is asked, his line is the recommended, current one.
        page.click("#homeButton")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible")
        ranks = page.locator("#hookView .hook-rank").all_text_contents()
        assert ranks[0] == "Recommended · your opening · current opening", ranks
        mine_card = page.locator("#hookView .hook-option", has_text=mine)
        assert mine_card.locator(".hook-why").count() == 0
        page.screenshot(path=str(tmp_path / "own-opening-recommended-phone.png"))
        browser.close()
    assert not errors, errors


def test_phone_his_own_pick_is_the_recommended_opening_on_his_next_record_press(studio, tmp_path):
    """T-27300 (Ziv, 3-Dec): an opening he picked himself for a video is the one
    recommended, and already selected, the next time he presses Record on it,
    not the first one the engine wrote."""
    from playwright.sync_api import sync_playwright

    hooks = studio["hooks"]
    with sync_playwright() as pw:
        browser, page = _phone(pw)
        page.goto(f"{studio['base']}/record")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible", timeout=10000)
        before = page.evaluate(LAYOUT_JS)
        assert before["firstRank"].startswith("Recommended"), before

        # Take 1: he picks the second opening himself.
        with page.expect_response(
            lambda r: "/choose-hook" in r.url and r.request.method == "POST"
        ) as chosen:
            page.locator("#hookView .hook-option").nth(1).locator(".hook-use").click()
        assert chosen.value.status == 200
        page.wait_for_selector("#studioView:not([hidden])")

        # He leaves and presses Record on the same video again.
        page.click("#homeButton")
        page.wait_for_selector(".idea-card")
        page.click(".idea-card")
        page.locator("#hookView").wait_for(state="visible", timeout=10000)
        after = page.evaluate(
            """() => [...document.querySelectorAll('#hookView .hook-option')].map((c) => ({
                 id: c.dataset.hookId,
                 rank: c.querySelector('.hook-rank').textContent,
                 current: c.classList.contains('is-current'),
                 button: c.querySelector('.hook-use').textContent,
               }))"""
        )
        layout = page.evaluate(LAYOUT_JS)
        page.screenshot(path=str(tmp_path / "own-pick-recommended-phone.png"))
        browser.close()

    assert layout["overflowX"] is False and layout["smallTargets"] == 0, layout
    mine = next(o for o in after if o["id"] == hooks[1]["id"])
    first = next(o for o in after if o["id"] == hooks[0]["id"])
    assert mine["rank"].startswith("Recommended · your pick"), after
    assert mine["current"] and mine["button"] == "Keep this opening", after
    assert not first["rank"].startswith("Recommended") and not first["current"], after
    assert sum(o["rank"].startswith("Recommended") for o in after) == 1, after
    Path(tmp_path / "own-pick-after.json").write_text(json.dumps(after, indent=2))
