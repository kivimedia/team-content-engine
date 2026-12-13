"""Book editor prepares privately, then asks one question and hands off the mic."""

from urllib.parse import urlsplit

from tests.unit.test_book_page_one_mic import Mic, _said
from tests.unit.test_book_page_typed_chat import _open
from tests.unit.test_book_page_wait_less import READY_16, _until, _view, sync_playwright


class Prepared(Mic):
    def __init__(self):
        super().__init__([_view(12, **READY_16), _view(14)])
        self.views[12]["next_question"] = "Beat 2, the market: what changed, and where is it now?"
        self.saves = []

    def __call__(self, route):
        if urlsplit(route.request.url).path.endswith("/resume"):
            self.saves.append(route.request.post_data_json)
            self.views[12]["resume"] = self.saves[-1]
            return route.fulfill(json={"ok": True})
        return super().__call__(route)


def test_prepared_before_talk_then_one_question_and_an_explicit_handoff():
    editor = Prepared()
    with sync_playwright() as pw:
        browser, page = _open(pw, editor, path="/book/12", wait=False)
        page.wait_for_selector("#talkReady[data-ready=yes]", timeout=3000)
        assert "what changed?" in page.inner_text("#talkReady").lower()
        assert "where is it now" not in page.inner_text("#talkReady").lower()
        assert page.evaluate("() => !window.__voice?.starts.length")
        page.locator("#bookMic").click()
        line = _said(page, 1)
        assert "what changed?" in line.lower() and "Do not recap" in line
        assert "start with Episode" not in line
        page.evaluate("() => window.__voiceOn('said', {text: window.__voice.sent[0]})")
        page.evaluate("() => window.__voiceOn('turn_end', {text: 'What changed?'})")
        assert "Your turn" in page.inner_text("#editorState")
        assert not editor.saves
        page.evaluate("() => window.__voiceOn('said', {text: 'We moved everything online.'})")
        page.evaluate("() => window.__voiceOn('turn_end', {text: 'What did the students say?'})")
        _until(page, lambda: any(s["question"] == "What did the students say?" for s in editor.saves))
        page.evaluate("() => window.__voiceOn('said', {text: 'Goodbye.'})")
        page.evaluate("() => window.__voiceOn('turn_end', {text: 'See you soon.'})")
        page.locator("#editorEnd").click()
        browser.close()
        browser, page = _open(pw, editor, path="/book/12", wait=False)
        page.wait_for_selector("#talkReady[data-ready=yes]", timeout=3000)
        assert "What did the students say?" in page.inner_text("#talkReady")
        page.locator("#bookMic").click()
        line = _said(page, 1)
        assert "We moved everything online." in line and "What did the students say?" in line
        assert "what changed" not in line.lower()
        browser.close()


def test_stop_after_answer_and_return_without_a_reply_or_a_second_tab():
    editor = Prepared()
    with sync_playwright() as pw:
        browser, page = _open(pw, editor, path="/book/12", wait=False)
        page.wait_for_selector("#talkReady[data-ready=yes]", timeout=4000)
        page.click("#bookMic")
        _said(page, 1)
        page.evaluate("() => window.__voiceOn('said', {text: 'We closed the second branch.'})")
        _until(page, lambda: len(editor.saves) == 1)
        page.click("#editorEnd")
        page.click("#editorClose")
        assert "We closed the second branch." in page.inner_text("#talkReady")
        page.click("#bookMic")
        line = _said(page, 2)
        assert "short follow-up" in line and "We closed the second branch." in line
        assert "what changed" not in line.lower()
        browser.close()


def test_newer_draft_and_different_chapter_do_not_get_another_calls_answer():
    editor = Prepared()
    with sync_playwright() as pw:
        browser, page = _open(pw, editor, path="/book/12", wait=False)
        page.wait_for_selector("#talkReady[data-ready=yes]", timeout=4000)
        page.click("#bookMic")
        _said(page, 1)
        page.evaluate("() => window.__voiceOn('said', {text: 'Only for version one.'})")
        _until(page, lambda: len(editor.saves) == 1)
        page.click("#editorEnd")
        page.click("#editorClose")
        editor.views[12].update(version=2, resume=None, next_question="What is different?")
        for path in ("/book/14", "/book/12"):
            page.goto("https://book.test" + path)
            page.wait_for_selector("#talkReady[data-ready=yes]", timeout=4000)
            assert "Only for version one" not in page.inner_text("#talkReady")
            page.click("#bookMic")
            line = _said(page, 1)
            assert "Only for version one" not in line
            if path.endswith("12"):
                assert "What is different?" in line
            page.click("#editorEnd")
            page.click("#editorClose")
        browser.close()


def test_audible_handoff_does_not_wait_for_an_end_of_call_transcript():
    # The actual Live browser call produced the transcript only on hangup.
    editor = Prepared()
    with sync_playwright() as pw:
        browser, page = _open(pw, editor, path="/book/12", wait=False)
        page.wait_for_selector("#talkReady[data-ready=yes]", timeout=4000)
        page.evaluate("""() => {
            const start = window.KmVoice.start;
            window.KmVoice.start = (opts) => {
                const audio = new AudioContext(), dest = audio.createMediaStreamDestination();
                const tone = audio.createOscillator();
                tone.connect(dest);
                tone.start();
                window.pauseVoice = () => tone.disconnect();
                window.resumeVoice = () => tone.connect(dest);
                return {...start(opts), agentStream: dest.stream};
            };
        }""")
        page.click("#bookMic")
        _said(page, 1)
        page.wait_for_function("document.getElementById('editorState').textContent.includes('speaking')", timeout=3000)
        page.evaluate("() => window.pauseVoice()")
        page.wait_for_timeout(530)
        assert "Your turn" not in page.inner_text("#editorState")
        page.evaluate("""() => {
            window.__voiceOn('said', {text: "We bought the school."});
            window.__voiceOn('partial', {text: "Which decision"});
            window.__voiceOn('partial', {text: " came first?"});
            window.resumeVoice();
        }""")
        page.wait_for_timeout(400)
        page.evaluate("() => window.pauseVoice()")
        page.wait_for_function("document.getElementById('editorState').dataset.turn === 'you'", timeout=2000)
        assert page.inner_text("#editorOpening") == "Which decision came first?"
        _until(page, lambda: any(s["question"] == "Which decision came first?" for s in editor.saves))
        page.click("#bookMic")
        assert "Unmute" in page.inner_text("#editorState")
        page.click("#editorEnd")
        assert len(editor.saves) == 2
        browser.close()
