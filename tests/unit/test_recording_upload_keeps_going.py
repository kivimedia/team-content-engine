"""A recorded take keeps leaving the phone, and says how far it got. Synthetic data.

10-Dec-2026, Ziv on a call (T-28425, T-28457): three videos recorded the day before
were still on his phone a day later. "I expect it to not need me to be on that page
... fix the uploading feature so that it goes in the background and that it actually
is finishing efficiently and doesn't take a full day." The bar on every TCE page said
"Saving your take in the background" with no number, so a take moving one piece every
ten seconds looked frozen; it stayed on that line for good when the video went out but
there was no take set to hand over; a piece the connection swallowed was never asked
again; and nothing sent once he left TCE.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from tests.unit.test_recording_studio_mobile import studio  # noqa: F401 - fixture

pytest.importorskip("playwright.sync_api")

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"

# What a TCE page finds on the phone after Stop (and Finish) on the studio: pieces in
# IndexedDB, and the note of what is owed in localStorage, exactly as recording.js and
# recording-resume.js write them.
SEED = """async ({ pieces, owed }) => {
  await new Promise((resolve, reject) => {
    const open = indexedDB.open('tce-recording-v1', 1);
    open.onupgradeneeded = () => {
      const store = open.result.createObjectStore('chunks', { keyPath: 'key' });
      store.createIndex('clip', 'clipId', { unique: false });
    };
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const tx = open.result.transaction('chunks', 'readwrite');
      for (const p of pieces) {
        tx.objectStore('chunks').put({ key: `${p.clip}:${p.seq}`, clipId: p.clip, sequence: p.seq,
          blob: new Blob(['piece ' + p.seq], { type: 'video/mp4' }), sha256: 'abc', uploaded: false });
      }
      tx.oncomplete = () => { open.result.close(); resolve(); };
      tx.onerror = () => reject(tx.error);
    };
  });
  localStorage.setItem('tce-recording-pending', JSON.stringify(owed));
}"""

# Every line the bar shows, in order, so a test can read the progress it went through.
WATCH_BAR = """
window.__barTexts = [];
new MutationObserver(() => {
  const bar = document.getElementById('tceSavingBar');
  const text = bar && !bar.hidden ? bar.textContent : '';
  if (text && text !== window.__barTexts[window.__barTexts.length - 1]) window.__barTexts.push(text);
}).observe(document, { subtree: true, childList: true, characterData: true, attributes: true });
"""


def _owed(clips: list[str], sessions: list[str] = ()) -> dict:
    return {
        "clips": {c: {"clipId": c, "sessionId": "s1", "stopped": True, "activeSeconds": 9, "takeMarkers": []}
                  for c in clips},
        "sessions": {s: {"sessionId": s, "candidateId": "k1", "title": "Walk"} for s in sessions},
    }


class FakeServer:
    """The production routes a drain calls, answered like the real ones."""

    def __init__(self, seconds: float = 9.0):
        self.seen: list[tuple[str, str]] = []
        self.seconds = seconds

    def __call__(self, route, request):
        path = request.url.split("/api/v1/production")[1]
        self.seen.append((request.method, path))
        if request.method == "PUT":
            route.fulfill(status=201, content_type="application/json", body='{"chunk": {}}')
        elif re.match(r"^/recording-clips/[^/]+/finish$", path):
            clip = path.split("/")[2]
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"clip": {
                "id": clip, "session_id": "s" + clip[1:], "status": "ready", "position": 0,
                "duration_s": self.seconds,
            }}))
        elif request.method == "GET" and path.startswith("/recording-sessions/"):
            session = path.split("/")[2]
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"session": {
                "id": session, "status": "recording",
                "clips": [{"id": "c" + session[1:], "status": "ready", "position": 0, "duration_s": self.seconds}],
            }}))
        elif path.endswith("/finish"):
            route.fulfill(status=202, content_type="application/json",
                          body='{"session": {"id": "s1"}, "started": true}')
        else:
            route.continue_()

    def puts(self) -> list[str]:
        return [path for method, path in self.seen if method == "PUT"]


def _today(pw, base, *init_scripts, seconds: float = 9.0):
    browser = pw.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 390, "height": 844})
    for script in init_scripts:
        context.add_init_script(script)
    server = FakeServer(seconds)
    context.route("**/api/v1/production/recording-*/**", server)
    page = context.new_page()
    page.goto(f"{base}/today")
    return browser, context, page, server


@pytest.fixture
def today_on(monkeypatch):
    from tce.api import dashboard

    async def enabled() -> bool:
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)


def _bar(page) -> str:
    return page.evaluate("() => document.getElementById('tceSavingBar')?.textContent || ''")


def test_the_bar_lets_go_when_the_video_is_out_and_nothing_waits_to_be_handed_over(studio, today_on):  # noqa: F811
    """Stop pressed, Finish not: the clip goes out, and the bar must not keep saying it is saving."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"])
        page.evaluate(SEED, {"pieces": [{"clip": "c1", "seq": 0}], "owed": _owed(["c1"])})
        page.reload()
        page.wait_for_function(
            "() => (document.getElementById('tceSavingBar')?.textContent || '').startsWith('Your video is on the server.')",
            timeout=10000,
        )
        assert server.seen == [("PUT", "/recording-clips/c1/chunks/0"), ("POST", "/recording-clips/c1/finish")]
        assert page.evaluate("() => localStorage.getItem('tce-recording-pending')") == '{"clips":{},"sessions":{}}'
        context.close()
        browser.close()


def test_the_bar_counts_what_is_sent_and_says_to_keep_tce_open(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    slow_puts = """
    (() => { const real = window.fetch;
      window.fetch = async (url, options = {}) => {
        if (options.method === 'PUT') await new Promise((r) => setTimeout(r, 700));
        return real(url, options);
      }; })();
    """
    no_worker = "delete window.SyncManager;"  # an iPhone: no background sending at all
    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"], WATCH_BAR, slow_puts, no_worker)
        page.evaluate(SEED, {"pieces": [{"clip": "c1", "seq": n} for n in range(3)],
                             "owed": _owed(["c1"], ["s1"])})
        page.reload()
        page.wait_for_function(
            "() => (document.getElementById('tceSavingBar')?.textContent || '')"
            ".startsWith('Your take is saved and on its way to editing.')",
            timeout=15000,
        )
        texts = page.evaluate("() => window.__barTexts")
        sending = [t for t in texts if t.startswith("Sending your take from this phone")]
        counts = [re.search(r"(\d) of 3 pieces sent", t).group(1) for t in sending if "pieces sent" in t]
        assert counts[:3] == ["0", "1", "2"], texts
        assert any("under a minute left" in t for t in sending), texts
        # This browser has no worker to carry on in the background, so it says to stay.
        assert all("Keep TCE open on this phone until it says saved." in t for t in sending), texts
        assert server.puts() == [f"/recording-clips/c1/chunks/{n}" for n in range(3)]
        context.close()
        browser.close()


def test_a_piece_that_never_gets_an_answer_is_sent_again(studio, today_on):  # noqa: F811
    """The connection swallows the first piece: no answer, no error. It is asked again."""
    from playwright.sync_api import sync_playwright

    swallow_first = """
    window.__tceSendTimeoutMs = 1500;
    (() => { const real = window.fetch; let first = true;
      window.fetch = (url, options = {}) => {
        if (options.method === 'PUT' && first) {
          first = false;
          return new Promise((_, reject) => options.signal && options.signal.addEventListener('abort',
            () => reject(new DOMException('The user aborted a request.', 'AbortError'))));
        }
        return real(url, options);
      }; })();
    """
    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"], swallow_first)
        page.evaluate(SEED, {"pieces": [{"clip": "c1", "seq": 0}], "owed": _owed(["c1"], ["s1"])})
        page.reload()
        page.wait_for_function(
            "() => (document.getElementById('tceSavingBar')?.textContent || '')"
            ".startsWith('Your take is saved and on its way to editing.')",
            timeout=20000,
        )
        # The swallowed one never reached the server; the second try did.
        assert server.puts() == ["/recording-clips/c1/chunks/0"]
        context.close()
        browser.close()


def test_with_no_tce_page_open_the_phone_still_sends_the_take(studio, today_on):  # noqa: F811
    """He records, presses Finish and leaves TCE. The phone's worker sends the rest,
    closes the clip and hands the take set over for editing, with no TCE page open."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"])
        registration = page.evaluate(
            "async () => { const r = await navigator.serviceWorker.getRegistration(); return !!(r && r.sync); }"
        )
        assert registration is False, "nothing owed: no worker is set up"
        cdp = context.new_cdp_session(page)
        registrations: list[dict] = []
        cdp.on("ServiceWorker.workerRegistrationUpdated", lambda e: registrations.extend(e["registrations"]))
        cdp.send("ServiceWorker.enable")
        page.evaluate(SEED, {"pieces": [{"clip": "c1", "seq": n} for n in range(2)], "owed": {"clips": {}, "sessions": {}}})
        # Owed the way the studio writes it: the clip at Stop, the take set at Finish.
        page.evaluate(
            "() => { TCEResume.rememberClip({ clipId: 'c1', sessionId: 's1', stopped: true, activeSeconds: 6, takeMarkers: [] });"
            " TCEResume.rememberFinish({ sessionId: 's1', candidateId: 'k1', title: 'Walk' }); }"
        )
        page.wait_for_function(
            "async () => { const r = await navigator.serviceWorker.getRegistration(); return !!(r && r.active && r.sync); }",
            timeout=10000,
        )
        scope = [r for r in registrations if r["scopeURL"].startswith(studio["base"]) and not r.get("isDeleted")][-1]

        def wake_the_worker():
            cdp.send("ServiceWorker.dispatchSyncEvent", {
                "origin": studio["base"], "registrationId": scope["registrationId"],
                "tag": "tce-upload", "lastChance": False,
            })

        # While a TCE page is open and showing, the page is in charge: the worker sends nothing.
        wake_the_worker()
        page.wait_for_timeout(1500)
        assert server.seen == [], "nothing is sent twice while a TCE page is in charge of it"

        def finished() -> bool:
            return ("POST", "/recording-sessions/s1/finish") in server.seen

        page.goto("about:blank")
        # Leaving asks the worker to carry on by itself; a browser that has not fired it
        # yet is woken the way Chrome wakes it when the signal comes back.
        for _ in range(30):
            if finished():
                break
            page.wait_for_timeout(100)
        if not finished():
            wake_the_worker()
        for _ in range(100):
            if finished():
                break
            page.wait_for_timeout(100)
        assert server.seen == [
            ("PUT", "/recording-clips/c1/chunks/0"),
            ("PUT", "/recording-clips/c1/chunks/1"),
            ("POST", "/recording-clips/c1/finish"),
            ("GET", "/recording-sessions/s1"),
            ("POST", "/recording-sessions/s1/finish"),
        ]
        # Back in TCE, nothing is sent twice and the page knows the worker did it.
        page.goto(f"{studio['base']}/today")
        page.wait_for_timeout(1500)
        assert page.evaluate("() => localStorage.getItem('tce-recording-pending')") == '{"clips":{},"sessions":{}}'
        assert len(server.puts()) == 2
        context.close()
        browser.close()


def test_leaving_tce_with_a_take_still_on_the_phone_asks_the_worker_to_carry_on(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"])
        page.evaluate(
            "() => { window.__tags = [];"
            " const real = SyncManager.prototype.register;"
            " SyncManager.prototype.register = function (tag) { window.__tags.push(tag); return real.call(this, tag); }; }"
        )
        page.evaluate(SEED, {"pieces": [{"clip": "c1", "seq": 0}], "owed": {"clips": {}, "sessions": {}}})
        page.evaluate(
            "() => TCEResume.rememberClip({ clipId: 'c1', sessionId: 's1', stopped: true, activeSeconds: 3, takeMarkers: [] })"
        )
        page.wait_for_function(
            "async () => { const r = await navigator.serviceWorker.getRegistration(); return !!(r && r.active); }",
            timeout=10000,
        )
        page.evaluate(
            "() => { Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });"
            " document.dispatchEvent(new Event('visibilitychange')); }"
        )
        page.wait_for_function("() => window.__tags.includes('tce-upload')", timeout=5000)
        context.close()
        browser.close()


DAY_MS = 24 * 3600 * 1000


def _now_ms() -> int:
    return int(time.time() * 1000)


@pytest.mark.parametrize("note", ["left two days ago", "no note at all"])
def test_a_take_left_mid_recording_is_sent_closed_and_handed_for_editing(studio, today_on, note):  # noqa: F811
    """11-Dec (T-28457), Ziv: "still trying to send the videos from 2 days ago! and suggesting
    me to record them again". His 9-Dec video 3: the page closed while it recorded, so Stop was
    never pressed, and nothing ever sent a clip whose Stop was not pressed. Its pieces sat on
    the phone. Opening any TCE page now sends it, closes it and hands it for editing."""
    from playwright.sync_api import sync_playwright

    owed = ({"clips": {"c3": {"clipId": "c3", "sessionId": "s3", "stopped": False, "at": _now_ms() - 2 * DAY_MS}},
             "sessions": {}} if note == "left two days ago" else {"clips": {}, "sessions": {}})
    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"], seconds=300.0)
        page.evaluate(SEED, {"pieces": [{"clip": "c3", "seq": n} for n in range(2)], "owed": owed})
        page.reload()
        page.wait_for_function(
            "() => (document.getElementById('tceSavingBar')?.textContent || '')"
            ".startsWith('Your take is saved and on its way to editing.')",
            timeout=15000,
        )
        assert server.seen == [
            ("PUT", "/recording-clips/c3/chunks/0"),
            ("PUT", "/recording-clips/c3/chunks/1"),
            ("POST", "/recording-clips/c3/finish"),
            ("GET", "/recording-sessions/s3"),
            ("POST", "/recording-sessions/s3/finish"),
        ]
        assert page.evaluate("() => localStorage.getItem('tce-recording-pending')") == '{"clips":{},"sessions":{}}'
        context.close()
        browser.close()


def test_a_take_being_recorded_now_is_never_closed_from_another_page(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    owed = {"clips": {"c3": {"clipId": "c3", "sessionId": "s3", "stopped": False, "at": _now_ms() - 60_000}},
            "sessions": {}}
    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"])
        page.evaluate(SEED, {"pieces": [{"clip": "c3", "seq": 0}], "owed": owed})
        page.reload()
        page.wait_for_timeout(2500)
        assert server.seen == [], "a take started a minute ago may still be recording in another tab"
        context.close()
        browser.close()


def test_a_false_start_left_mid_recording_is_closed_but_not_sent_for_editing(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    owed = {"clips": {"c3": {"clipId": "c3", "sessionId": "s3", "stopped": False, "at": _now_ms() - 2 * DAY_MS}},
            "sessions": {}}
    with sync_playwright() as pw:
        browser, context, page, server = _today(pw, studio["base"], WATCH_BAR, seconds=6.0)
        page.evaluate(SEED, {"pieces": [{"clip": "c3", "seq": 0}], "owed": owed})
        page.reload()
        page.wait_for_function("() => window.__barTexts.some((t) => t.startsWith('Your video is on the server.'))",
                               timeout=15000)
        assert ("POST", "/recording-sessions/s3/finish") not in server.seen
        assert not any("Nothing was recorded" in t for t in page.evaluate("() => window.__barTexts"))
        context.close()
        browser.close()


def test_today_never_offers_to_record_a_take_still_coming_from_his_phone(studio, today_on):  # noqa: F811
    """The server marked it on_the_way on 10-Dec; the Today page never read the mark and its
    card said "Record this one" for a walk he had recorded two days before."""
    import asyncio
    import uuid as _uuid

    from playwright.sync_api import sync_playwright

    from tce.models.recording_session import RecordingChunk, RecordingClip, RecordingSession
    from tests.unit.test_recording_studio_mobile import WS

    async def recorded_not_arrived():
        async with studio["sessionmaker"]() as s:
            take_set = RecordingSession(
                workspace_id=WS, candidate_id=_uuid.UUID(studio["candidate_id"]),
                packet_id=_uuid.UUID(studio["packet_id"]), packet_version=1, status="recording",
            )
            s.add(take_set)
            await s.flush()
            clip = RecordingClip(
                workspace_id=WS, session_id=take_set.id, local_clip_id="walk", position=0,
                mime_type="video/mp4", file_extension="mp4", chunk_count=1,
            )
            s.add(clip)
            await s.flush()
            s.add(RecordingChunk(workspace_id=WS, clip_id=clip.id, sequence=0, sha256="0" * 64,
                                 size_bytes=10, storage_path="/tmp/piece.part"))
            await s.commit()

    from tce.editorial import today as today_service

    async def today_payload():
        async with studio["sessionmaker"]() as s:
            data = await today_service.build(s, WS, sessionmaker=studio["sessionmaker"])
            await s.commit()
            return data

    asyncio.run(recorded_not_arrived())
    # What /editorial/today answers for this phone (the real service on the test database).
    payload = json.loads(json.dumps(asyncio.run(today_payload()), default=str))
    assert [row["on_the_way"] for row in payload["week"]["primary"]] == [True]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844})
        context.route("**/api/v1/editorial/today", lambda route, _request: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(payload)))
        page = context.new_page()
        page.goto(f"{studio['base']}/today")
        # His Today: "Record a video" on top, the week's cards folded under Production details.
        page.wait_for_function(
            "() => !(document.getElementById('creatorScript')?.querySelector('.working, [aria-busy]'))"
            " && (document.getElementById('creatorScript')?.textContent || '').trim().length > 0"
            " && !/Finding your next script/.test(document.getElementById('creatorScript').textContent)",
            timeout=20000,
        )
        page.click("#productionDetails > summary")
        page.wait_for_function("() => document.querySelectorAll('.week-card').length > 0", timeout=20000)
        offers = page.evaluate(
            "(id) => [...document.querySelectorAll('a[href*=\"/record?candidate=\"]')]"
            ".filter((a) => a.href.includes(id)).map((a) => a.textContent.trim())",
            studio["candidate_id"],
        )
        top = page.locator("#creatorScript").inner_text()
        card = page.locator(".week-card").first.inner_text()
        context.close()
        browser.close()
    assert offers == [], f"Today still offers to record it again: {offers} (top of Today: {top!r})"
    assert "Recorded" in card and "on its way from your phone" in card, card


def test_every_recorder_asks_for_a_video_small_enough_to_send_from_a_phone():
    """His phone wrote about 4.2 MB per 3 s piece (11 Mbps) when asked for 8 Mbps and sent
    at about 3.4 Mbps, so a take took three and a half times its length to send."""
    for name in ("recording.js", "recording-solo.js", "book.js"):
        asked = [int(n) for n in re.findall(r"videoBitsPerSecond: ?(\d+)", (API / name).read_text("utf-8"))]
        assert asked and all(n <= 4_000_000 for n in asked), (name, asked)
