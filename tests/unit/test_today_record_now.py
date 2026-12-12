"""Today's Record card says "Record this now" and what kind of job it is.

2-Dec-2026 (call with Doni), Ziv: "it should tell me, hey, record this now, and it
should mention somehow that this is a completion of a task I already did ... am I
recording something from scratch or am I continuing something ... the priority is
complete stuff." Rendered on a 390 wide phone with every request answered in this
process, so it runs where loopback is closed as well as in CI.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.test_hook_waiting import _in_process_page

FINISH = {
    "continue_upload_id": "11111111-1111-1111-1111-111111111111",
    "candidate_id": "22222222-2222-2222-2222-222222222222",
    "title": "Make your question the last thing you say",
    "repeat_line": "A question with a 'by the way' after it gets the easy answer.",
    "recorded_s": 42.4,
    "first_recorded_at": "2026-12-01T09:30:00+00:00",
    "resume_index": 3,
    "lines_total": 9,
    "building": False,
}
NEW = {
    "candidate_id": "33333333-3333-3333-3333-333333333333",
    "title": "After a pilot that worked, don't offer another pilot",
    "script_state": "ready",
}

MEASURE = """() => {
  const q = (s) => document.querySelector(s);
  const box = (s) => { const e = q(s); if (!e) return null; const r = e.getBoundingClientRect();
    return {top: r.top, bottom: r.bottom, left: r.left, right: r.right}; };
  const type = q('.task-type');
  return {
    head: q('.record-now') && q('.record-now').textContent,
    type: type && type.dataset.taskType,
    typeText: type && type.innerText,
    title: q('#creatorScript h2') && q('#creatorScript h2').textContent,
    after: q('.record-after') && q('.record-after').textContent,
    button: q('#creatorScript .creator-primary') && q('#creatorScript .creator-primary').textContent.trim(),
    href: q('#creatorScript .creator-primary') && q('#creatorScript .creator-primary').getAttribute('href'),
    typeBox: box('.task-type'), headBox: box('.record-now'), titleBox: box('#creatorScript h2'),
    typeFont: type && parseFloat(getComputedStyle(type.querySelector('span')).fontSize),
    overflow: document.documentElement.scrollWidth - window.innerWidth,
  };
}"""


def _render(monkeypatch, tmp_path, today, shot):
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from tce.api import dashboard

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    app = FastAPI()
    app.include_router(dashboard.router)
    client = TestClient(app)
    out = Path(os.environ.get("TCE_PROOF_DIR") or tmp_path)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser, page = _in_process_page(pw, client)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/v1/editorial/today", lambda r: r.fulfill(
            status=200, content_type="application/json", body=json.dumps(today)))
        page.goto("http://tce.test/today")
        page.wait_for_selector("#creatorScript .creator-primary")
        m = page.evaluate(MEASURE)
        page.screenshot(path=str(out / shot))
        browser.close()
    assert errors == []
    return m


def test_a_video_to_finish_says_record_this_now_and_that_it_is_a_finish(monkeypatch, tmp_path):
    m = _render(monkeypatch, tmp_path, {
        "week": {"primary": [NEW]}, "attention": {},
        "continuing": [FINISH, dict(FINISH, continue_upload_id="4" * 8 + "-4444-4444-4444-" + "4" * 12,
                                    title="Second one to finish")],
    }, "today-record-now-finish-390.png")
    assert m["head"] == "Record this now"
    assert m["type"] == "finish"
    assert "Finishing a video you started" in m["typeText"]
    assert "You already recorded the first 0:42 on Dec 1." in m["typeText"]
    assert "You pick up at line 4 of 9." in m["typeText"]
    assert m["title"] == FINISH["title"], "unfinished work comes first"
    assert m["after"] == "After this: 1 more to finish, then 1 new script."
    assert m["button"] == "Finish recording"
    assert m["href"].endswith("/record?continue=" + FINISH["continue_upload_id"])
    # Read in order on the phone, nothing on top of anything, nothing off the edge.
    assert m["headBox"]["bottom"] <= m["typeBox"]["top"] <= m["typeBox"]["bottom"] <= m["titleBox"]["top"]
    assert m["overflow"] <= 0 and m["typeFont"] >= 16


def test_a_new_script_says_it_starts_from_scratch(monkeypatch, tmp_path):
    m = _render(monkeypatch, tmp_path, {
        "week": {"primary": [NEW, dict(NEW, candidate_id="5" * 8 + "-5555-5555-5555-" + "5" * 12, title="Two")]},
        "attention": {}, "continuing": [],
    }, "today-record-now-new-390.png")
    assert m["head"] == "Record this now"
    assert m["type"] == "new"
    assert "New video, from scratch" in m["typeText"]
    assert "Nothing recorded for this one yet" in m["typeText"]
    assert m["after"] == "After this: 1 new script."
    assert m["button"] == "Record this script"
    assert m["overflow"] <= 0


def test_a_full_retake_says_it_starts_again_from_the_top(monkeypatch, tmp_path):
    m = _render(monkeypatch, tmp_path, {
        "week": {"primary": []}, "attention": {},
        "continuing": [dict(FINISH, full_retake=True, repeat_line=None)],
    }, "today-record-now-retake-390.png")
    assert m["type"] == "finish"
    assert "full retake from the top" in m["typeText"]
    assert "pick up at line" not in m["typeText"]
    assert m["after"] is None
