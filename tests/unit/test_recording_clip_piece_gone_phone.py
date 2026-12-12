"""The phone stops asking for a clip the server refuses for good (T-28628). Synthetic data.

11-Dec-2026: a clip whose first piece was not on the server crashed the finish (500),
which the phone reads as a passing failure, so it asked again on every TCE page open,
320 times that day. The server now answers 422 naming the missing piece. This pins the
phone's half: on that answer it asks once, says once that the clip could not be saved,
and never asks again, on this page or the next one.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.unit.test_recording_studio_mobile import studio  # noqa: F401 - fixture
from tests.unit.test_recording_upload_keeps_going import SEED, WATCH_BAR, FakeServer, _owed, today_on  # noqa: F401

pytest.importorskip("playwright.sync_api")

GONE = "piece 1 of 21 of this clip is not on the server, so this clip cannot be put together"


class PieceGoneServer(FakeServer):
    """Answers each finish with the next status in `answers` (the last one repeats)."""

    def __init__(self, answers: list[tuple[int, str]]):
        super().__init__()
        self.answers = answers

    def __call__(self, route, request):
        path = request.url.split("/api/v1/production")[1]
        if re.match(r"^/recording-clips/[^/]+/finish$", path):
            self.seen.append((request.method, path))
            status, detail = self.answers[min(self.finishes() - 1, len(self.answers) - 1)]
            if status == 200:
                route.fulfill(status=200, content_type="application/json", body=json.dumps({"clip": {
                    "id": "c1", "session_id": "s1", "status": "ready", "position": 0, "duration_s": 9}}))
            else:
                route.fulfill(status=status, content_type="application/json", body=json.dumps({"detail": detail}))
            return
        super().__call__(route, request)

    def finishes(self) -> int:
        return sum(1 for method, path in self.seen if method == "POST" and path.endswith("/c1/finish"))


def _run(pw, base, answers):
    browser = pw.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 390, "height": 844})
    context.add_init_script("delete window.SyncManager;")  # this page does the sending
    context.add_init_script(WATCH_BAR)
    server = PieceGoneServer(answers)
    context.route("**/api/v1/production/recording-*/**", server)
    page = context.new_page()
    page.goto(f"{base}/today")
    page.evaluate(SEED, {"pieces": [{"clip": "c1", "seq": 19}, {"clip": "c1", "seq": 20}],
                         "owed": _owed(["c1"])})
    page.reload()
    return browser, context, page, server


def _settle_and_reopen(page):
    page.wait_for_timeout(12000)  # past two 5-second retries
    page.reload()  # a fresh TCE page open, which is what asked 320 times
    page.wait_for_timeout(3000)


def _left_on_phone(page):
    owed = json.loads(page.evaluate("() => localStorage.getItem('tce-recording-pending')"))
    keys = page.evaluate("""() => new Promise((resolve) => {
      const open = indexedDB.open('tce-recording-v1', 1);
      open.onsuccess = () => { const r = open.result.transaction('chunks').objectStore('chunks').getAllKeys();
        r.onsuccess = () => { open.result.close(); resolve(r.result); }; };
    })""")
    return owed["clips"], keys


def test_a_lost_piece_is_sent_once_more_then_the_clip_is_let_go_and_said_once(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _run(pw, studio["base"], [(422, GONE)])
        page.wait_for_function(
            "() => (document.getElementById('tceSavingBar')?.textContent || '').startsWith('A clip did not arrive')",
            timeout=20000,
        )
        _settle_and_reopen(page)
        # Its pieces went twice (the retry carries every piece it holds), finish asked twice, then never again.
        assert server.puts() == [f"/recording-clips/c1/chunks/{n}" for n in (19, 20, 19, 20)], server.seen
        assert server.finishes() == 2, server.seen
        assert _left_on_phone(page) == ({}, [])
        texts = page.evaluate("() => window.__barTexts")
        assert sum(1 for t in texts if t.startswith("A clip did not arrive")) <= 1, texts
        context.close()
        browser.close()


def test_a_lost_piece_the_phone_still_holds_saves_the_clip(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _run(pw, studio["base"], [(422, GONE), (200, "")])
        page.wait_for_function(
            "() => (document.getElementById('tceSavingBar')?.textContent || '').startsWith('Your video is on the server.')",
            timeout=20000,
        )
        assert server.finishes() == 2, server.seen
        assert _left_on_phone(page) == ({}, [])
        context.close()
        browser.close()


def test_any_other_lasting_refusal_is_asked_once_and_never_again(studio, today_on):  # noqa: F811
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _run(pw, studio["base"], [(422, "assembled clip has no audible track")])
        _settle_and_reopen(page)
        assert server.finishes() == 1, server.seen
        assert _left_on_phone(page) == ({}, [])
        context.close()
        browser.close()


def test_the_old_crash_answer_kept_the_phone_asking(studio, today_on):  # noqa: F811
    """Control: the 500 the server gave before this fix is a passing failure to the phone."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _run(pw, studio["base"], [(500, "Internal Server Error")])
        _settle_and_reopen(page)
        assert server.finishes() >= 2, server.seen
        assert "c1" in _left_on_phone(page)[0]
        context.close()
        browser.close()


def test_retries_keep_one_steady_warning_until_upload_recovers(studio, today_on):  # noqa: F811
    """T-28628: each retry repainted Sending and then a red failure on Today."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page, server = _run(pw, studio["base"], [(503, "offline")])
        try:
            page.wait_for_function("() => window.__barTexts.some(t => t.includes('not arrived'))")
            page.evaluate("() => window.TCEResume.drain()")
            page.evaluate("() => window.TCEResume.drain()")
            assert server.finishes() >= 3
            assert "c1" in _left_on_phone(page)[0]
            texts = page.evaluate("() => window.__barTexts")
            waiting = next(i for i, text in enumerate(texts) if "not arrived" in text)
            assert len(texts[waiting:]) == 1, texts[waiting:]
            server.answers = [(200, "")]
            page.evaluate("() => window.TCEResume.drain()")
            assert page.locator("#tceSavingBar").inner_text().startswith("Your video is on the server.")
            assert _left_on_phone(page) == ({}, [])
        finally:
            context.close()
            browser.close()
