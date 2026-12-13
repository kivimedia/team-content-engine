"""Open the actual writing sequence without depending on a live editor or generating prose."""
from urllib.parse import urlsplit

import json

import pytest

from tests.unit.test_book_page_one_mic import Mic, _said
from tests.unit.test_book_page_typed_chat import _open
from tests.unit.test_book_page_wait_less import READY_16, _summary, _view, sync_playwright


class Desk(Mic):
    def __init__(self):
        super().__init__([
            _view(11, **{**READY_16, "group": "written", "phased": False, "status": "approved", "phase": ""}),
            _view(12, **READY_16),
            _view(21, **READY_16),
            _view(22, phase="approved_unwritten", layout_status="approved"),
            _view(23),
        ])
        self.views[11]["recap"] = "Two real examples of a turnaround."
        self.views[21]["recap"] = "Check the market before you interpret your score."
        self.views[22]["layout"]["question"] = "One score or a pattern?"
        self.views[22]["layout"]["covers"] = ["Compare the answers", "Choose one step"]
        self.views[22]["layout"]["big_idea"] = "Read the pattern across your answers."
        self.views[22]["title"] = "How to read your answers"
        self.views[12]["layout"]["question"] = "What moved your business?"
        self.turns = []
        self.requests = []

    def __call__(self, route):
        path = urlsplit(route.request.url).path
        if path.endswith("/write"):
            self.requests.append(json.loads(route.request.post_data))
        if path == "/api/v1/book/chapters":
            self.calls.append(("LIST", None))
            rows = [{**_summary(c), "recap": c.get("recap", ""), "layout": c["layout"]}
                    for c in self.views.values()]
            return route.fulfill(json={"chapters": rows, "narration": {"on": False},
                                       "catch_up": {"overview": "Five parts", "chapters": {}}})
        if path == "/api/v1/book/catch-up":
            self.calls.append(("CATCHUP", None))
            return None  # a missing auxiliary service cannot delay the call
        return super().__call__(route)


@pytest.mark.parametrize("width", [390, 1440])
def test_review_and_writing_have_their_own_context_and_follow_the_draft(width):
    editor = Desk()
    with sync_playwright() as pw:
        browser, page = _open(pw, editor)
        page.set_viewport_size({"width": width, "height": 860})
        page.set_default_timeout(4500)
        page.locator("#reviewNext").wait_for()
        assert "Two real examples" in page.inner_text("#listView")
        assert "What moved your business?" in page.inner_text("#listView")
        assert page.get_attribute("#reviewNext", "href") == "/book/12"
        assert editor.kinds().count("GET") == 0
        assert not page.is_visible("#writeButton")
        page.click("#bookMic")
        line = _said(page, 1)
        assert "Two real examples" in line and "What moved your business?" in line
        assert "How to read your answers" not in line
        page.click("#editorEnd")
        page.click("#editorClose")
        page.click("#writingNext")
        page.wait_for_url("**/book/22")
        assert "Check the market" in page.inner_text("#chapterView")
        assert "Compare the answers" in page.inner_text("#chapterView")
        assert page.is_visible("#writeButton")
        assert "WRITE" not in editor.kinds()
        page.click("#bookMic")
        line = _said(page, 2)
        assert all(term in line for term in ("Check the market", "One score or a pattern?", "Compare the answers"))
        assert "What moved your business?" not in line
        assert "CATCHUP" not in editor.kinds()
        page.click("#editorEnd")
        page.click("#editorClose")
        page.click("#listTalk")
        page.fill("#editorText", "Use the shop example on the last page.")
        page.click("#editorForm button[type=submit]")
        page.wait_for_function("document.getElementById('editorText').value === ''")
        page.click("#editorClose")
        page.click("#writeButton")
        page.locator("#writeAskedLine").wait_for()
        assert not page.is_visible("#writeButton")
        assert "Use the shop example" in editor.requests[0]["discussion"]
        assert "What moved your business?" not in editor.requests[0]["discussion"]
        assert not page.is_visible("#player")
        editor.views[22].update(READY_16)
        page.locator("#player").wait_for(timeout=10000)
        assert page.inner_text("#paragraphs p:first-child") == "First paragraph."
        assert editor.kinds().count("WRITE") == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


def test_revision_requests_stay_with_the_version_being_discussed():
    editor = Desk()
    editor.views[12]["next_question"] = "Beat 2, the market: what changed?"
    with sync_playwright() as pw:
        browser, page = _open(pw, editor)
        page.set_default_timeout(5000)
        page.locator("#reviseChapter").wait_for()
        assert editor.messages == []
        page.click("#listTalk")
        page.fill("#editorText", "Start with my school.")
        page.click("#editorForm button[type=submit]")
        page.wait_for_function("document.getElementById('editorText').value === ''")
        page.click("#editorClose")
        page.click("#reviseChapter")
        page.locator("#versionProgress").wait_for()
        assert page.is_disabled("#reviseChapter")
        assert len(editor.messages) == 2
        message = editor.messages[-1]
        assert 'Start with my school.' in message['text']
        assert message["agent"] == "book-editor" and message["queue"]
        assert "Write a new draft of chapter 12" in message["text"]
        assert "version 1" in message["text"] and "Two real examples" in message["text"]
        assert "WRITE" not in editor.kinds()
        editor.views[12]["version"] = 2
        page.wait_for_function("document.getElementById('reviewContext').textContent.includes('Draft 2')", timeout=9000)
        assert page.is_enabled("#reviseChapter")
        assert len(editor.messages) == 2
        browser.close()


def test_typed_discussion_uses_the_same_brief_without_starting_a_call():
    editor = Desk()
    with sync_playwright() as pw:
        browser, page = _open(pw, editor)
        page.set_default_timeout(5000)
        page.click("#listTalk")
        page.fill("#editorText", "Let's talk about this story.")
        page.click("#editorForm button[type=submit]")
        page.wait_for_function("document.getElementById('editorText').value === ''")
        line = editor.messages[0]["text"]
        for term in ("Two real examples", "What moved your business?", "A concrete story"):
            assert term in line
        assert "How to read your answers" not in line
        assert page.evaluate("!window.__voice || !window.__voice.starts.length")
        assert not any(kind in ("WRITE", "LAYOUT", "STATUS") for kind in editor.kinds())
        browser.close()
