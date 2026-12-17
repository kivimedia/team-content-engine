"""Choose an owner video length independently of origin on desktop and mobile."""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.unit.test_workspace_press_in_place import DESKTOP, PHONE, _page, browser  # noqa: F401


def _shot(page, path, name):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not page.errors
    root = Path(os.environ.get("TCE_LENGTH_SHOTS", str(path)))
    root.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(root / f"{name}-{page.viewport_size['width']}.png"), scale="css")


@pytest.mark.parametrize("size", [PHONE, DESKTOP])
def test_owner_filters_and_edits_length(browser, size, tmp_path):
    page = _page(browser, size)
    page.set_default_timeout(10000)
    base = "http://tce.test"
    assets = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"

    def serve(route):
        path = urlsplit(route.request.url).path
        if path.startswith("/api/"):
            route.fulfill(json={})
        elif "." in path:
            file = assets / Path(path).name
            if file.exists():
                route.fulfill(path=file)
            else:
                route.fulfill(status=404)
        else:
            route.fulfill(path=assets / ("recording.html" if path == "/record" else "workspace.html"))

    page.route("**/*", serve)
    page.route("**/api/v1/news/workflow", lambda route: route.fulfill(json={"enabled": False}))
    topic_id = str(uuid.uuid4())
    revised_packet = str(uuid.uuid4())
    saved = {"video_length": "medium", "video_length_suggested": True}

    def topics(route):
        query = parse_qs(urlsplit(route.request.url).query)
        source = query["filter"][0]
        filters = [{"key": k, "label": v} for k, v in
                   (("all", "All ideas"), ("calls", "From my calls"), ("builds", "From my builds"),
                    ("news", "From the news"), ("best", "Needs review"))]
        row = dict(saved, title="Which follow-up email gets a reply?", candidate_id=topic_id,
                   assigned_visual_hook_name="Proof Pop", assigned_trend_name="Never again",
                   big_idea="Show two subject lines and explain what changed.")
        route.fulfill(json={"filters": filters, "filter": source, "filter_label": "Needs review",
                            "topics": [row], "total": 1, "research_counts": {}, "has_more": False})

    def set_length(route):
        saved.update(video_length=route.request.post_data_json["video_format"], video_length_suggested=False)
        route.fulfill(json=saved)

    def workshop(route):
        route.fulfill(json={"video_length": "medium", "estimated_seconds": 49, "candidate_id": topic_id,
                            "packet_id": revised_packet, "version": 2, "outline": ["Show both examples"],
                            "script": ["One"]})

    page.route("**/api/v1/editorial/topics?*", topics)
    page.route("**/api/v1/editorial/topics/*/length", set_length)
    page.route("**/api/v1/editorial/topics/*/room", lambda route: route.fulfill(
        json=dict(saved, title="One idea", candidate_id=topic_id, brief={"blocks": []})))
    page.route("**/editorial/packets/*/workshop", workshop)
    page.goto(f"{base}/topics")
    page.get_by_role("button", name="Needs review", exact=True).wait_for()
    assert page.locator("[data-length-filter=short]").count() == 1
    assert page.locator("article .length-editor").count() > 0
    page.locator("[data-filter=builds]").click()
    with page.expect_request("**/editorial/topics?*video_formats=short") as req:
        page.locator("[data-length-filter=short]").click()
    assert parse_qs(urlsplit(req.value.url).query)["filter"] == ["builds"]
    page.locator("[data-length-filter=medium]").click()
    page.locator("[data-length-filter=medium][aria-pressed=true]").wait_for()
    assert page.locator("[data-filter=builds]").get_attribute("aria-pressed") == "true"
    page.reload()
    page.locator("[data-length-filter=short][aria-pressed=true]").wait_for()
    assert page.locator("[data-length-filter=medium]").get_attribute("aria-pressed") == "true"
    page.locator('[data-length-filter=""]').click()
    page.locator("[data-filter=best]").click()
    editor = page.locator("article .length-editor").filter(has=page.locator("[data-save-length]:not([data-resize])")).first
    editor.locator("summary").click()
    editor.locator("select").select_option("short")
    topic = editor.locator("button").get_attribute("data-save-length")
    assert editor.locator("button").evaluate("""button => {
      let box = button.getBoundingClientRect();
      return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === button;
    }""")
    _shot(page, tmp_path, "topics")
    if size == DESKTOP:
        _annotate(page, tmp_path, ".length-filters", "Filter ideas by one or more lengths")
    with page.expect_response(f"**/editorial/topics/{topic}/length") as changed:
        editor.get_by_text("Save length", exact=True).click()
    assert changed.value.request.post_data_json == {"video_format": "short", "expect_video_format": "auto"}
    assert changed.value.ok, changed.value.text()[:300]
    page.reload()
    editor = page.locator(".length-editor").filter(has=page.locator(f'[data-save-length="{topic}"]'))
    editor.locator("summary").wait_for()
    assert "10–20 sec" in editor.locator("summary").inner_text()
    assert "Suggested" not in editor.locator("summary").inner_text()

    # Reading and editing the week must leave already recorded or pending takes untouched.
    weekly = dict(week_start="2026-12-13", ready_count=0, primary_slots=3, revision=1,
                  format_targets={"short": 1, "medium": 1, "regular": 1}, reserve=[],
                  primary=[{"title": key.title() + " pitch", "candidate_id": str(uuid.uuid4()),
                            "video_length": key, "video_format": key, "script_state": "none",
                            "source_category": "builds", "source_category_label": "From my builds",
                            "filmed": key == "medium", "on_the_way": key == "regular"}
                           for key in ["short", "medium", "regular"]])
    page.route("**/editorial/weeks/current/lineup", lambda route: route.fulfill(json=weekly))
    page.goto(f"{base}/week")
    page.locator(".week-card .length-editor").first.wait_for()
    assert page.locator(".week-card .length-editor").count() == 1
    page.locator("[data-length-filter=short]").click()
    assert page.locator(".week-card").count() == 1
    assert all("Short" in card for card in page.locator(".week-card .video-length").all_inner_texts())
    page.locator('[data-length-filter=""]').click()
    page.locator(".week-card .length-editor").first.locator("summary").click()
    _shot(page, tmp_path, "week")
    page.route("**/editorial/candidates/*/packet", lambda route: route.fulfill(json={"said": "Request received"}))
    with page.expect_request("**/editorial/candidates/*/packet") as suggested:
        page.locator("[data-ask-script]").first.click()
    assert suggested.value.post_data_json == {"video_format": "short", "replace": False}
    page.goto(f"{base}/topics/{topic}")
    page.locator(".length-editor summary").click()
    page.locator(".length-editor select").select_option("medium")
    with page.expect_request("**/editorial/candidates/*/packet") as asked:
        page.locator("[data-ask-script]").click()
    assert asked.value.post_data_json == {"video_format": "medium", "replace": False}

    page.goto(f"{base}/scripts/{revised_packet}")
    page.locator(".length-editor summary").click()
    page.locator(".length-editor select").select_option("regular")
    _shot(page, tmp_path, "rewrite")
    with page.expect_request("**/editorial/candidates/*/packet") as replaced:
        page.get_by_text("Rewrite script for this length", exact=True).click()
    assert replaced.value.post_data_json == {
        "video_format": "regular", "replace": True, "expected_packet_id": revised_packet
    }

    # A frozen take still shows the target and the estimated reading time. No action can relabel the script.
    def frozen(route):
        route.fulfill(json={"video_length": "short", "estimated_seconds": 49, "length_locked": True,
                            "candidate_id": topic, "packet_id": revised_packet, "version": 2, "outline": [],
                            "script": ["One"], "frozen_reason": "Already recorded"})

    page.route("**/editorial/packets/*/workshop", frozen)
    page.reload()
    page.get_by_text("Already recorded").wait_for()
    assert "Short" in page.locator(".video-length").inner_text()
    assert "49 sec" in page.locator(".video-estimate").inner_text()
    assert not page.locator("[data-save-length]").count()
    page.goto(f"{base}/topics")
    page.route("**/editorial/spoken-idea", lambda route: route.fulfill(json={"run_id": "add"}))
    page.route("**/editorial/idea-research", lambda route: route.fulfill(json={"run_id": "find"}))
    page.route("**/editorial/idea-runs/*", lambda route: route.fulfill(
        json={"state": "done", "said": "Checked", "result": {"saved": True, "candidate_id": topic_id,
              "title": "New pitch", "ideas": [{"candidate_id": topic_id, "title": "Found idea"}]}}))
    page.get_by_text("Add my idea", exact=True).click()
    page.locator("textarea[name=idea]").fill("Explain a strong opening")
    page.locator("select[name=lengthChoice]").select_option("regular")
    page.locator("input[name=script]").check()
    with page.expect_request("**/editorial/spoken-idea") as add:
        page.get_by_text("Check my idea", exact=True).click()
    assert add.value.post_data_json["video_format"] == "regular" and add.value.post_data_json["write_script"]
    page.get_by_text("New pitch", exact=True).wait_for()
    page.get_by_text("Find new ideas", exact=True).click()
    for length in ["short", "medium"]:
        page.locator(f"input[name=lengths][value={length}]").check()
    _shot(page, tmp_path, "find")
    with page.expect_request("**/editorial/idea-research") as hunt:
        page.get_by_text("Find 3 ideas", exact=True).click()
    assert hunt.value.post_data_json["video_formats"] == ["short", "medium"]
    page.get_by_text("Found idea", exact=True).wait_for()
    continuing = {"title": "Continue my story", "continue_upload_id": "resume", "video_length": "regular",
                  "estimated_seconds": 129, "candidate_id": str(uuid.uuid4())}
    new = {"candidate_id": topic_id, "video_length": "short", "title": "New example", "script_state": "ready"}
    page.route("**/editorial/today", lambda route: route.fulfill(
        json={"continuing": [continuing], "week": {"primary": [new]}}))
    page.goto(f"{base}/today")
    page.get_by_text("Record a batch", exact=True).click()
    assert "Regular · 2–3 min" in page.locator("#creatorScript > .recording-length").inner_text()
    rows = page.locator(".batch-picker .recording-length").all_inner_texts()
    assert "129 sec" in rows[0] and "Short · 10–20 sec" in rows[1]
    _shot(page, tmp_path, "today")

    page.route("**/recording-queue*", lambda route: route.fulfill(json={"ideas": [
        dict(row, estimated_seconds=estimate, assigned_visual_hook_name="Proof Pop",
             assigned_trend_name="Never again") for row, estimate in zip(weekly["primary"], [19, 40, 124], strict=True)
    ]}))
    page.goto(f"{base}/record")
    page.locator("#queue .record-length").first.wait_for()
    visible = page.locator("#queue .record-facts").all_inner_texts()
    assert all(word in visible[0] for word in ["Super short", "10–20 sec", "19 sec", "Proof Pop", "Never again"])
    assert "Medium" in visible[1] and "30–60 sec" in visible[1]
    assert "Regular" in visible[2] and "2–3 min" in visible[2]
    _shot(page, tmp_path, "record")
    page.context.close()


def _annotate(page, path, selector, text):
    box = page.locator(selector)
    box.evaluate("""(el, msg) => {
      const mark = document.createElement('div');
      mark.dataset.fpAnno = '1';
      mark.style.cssText = "padding: 6px; color: #075f38; font: 700 15px system-ui;";
      mark.textContent = '↑ ' + msg;
      el.append(mark);
      el.style.outline = '3px solid #008947';
      el.style.outlineOffset = '3px';
    }""", text)
    try:
        _shot(page, path, "length-guide")
    finally:
        box.evaluate("""el => {
          el.style.outline = el.style.outlineOffset = '';
          el.querySelector('[data-fp-anno]').remove();
        }""")
