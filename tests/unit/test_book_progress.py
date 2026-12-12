"""The Book describes chapter progress even when the editor has a backlog of reminders."""

from tests.unit.test_book_page_typed_chat import Editor, _everything, _open
from tests.unit.test_book_page_wait_less import READY_16, _view, sync_playwright


def test_open_cards_are_not_writing_or_chapter_progress():
    editor = Editor([_view(14), _view(16, **READY_16)])
    with sync_playwright() as pw:
        browser, page = _open(pw, editor)
        _everything(page)
        page.locator("#agentCatchup").wait_for()
        text = page.inner_text("#everythingElse")
        assert "The editor is working on" not in text
        assert "Writing episode 15" not in text
        assert "Ready for your review" in text
        assert "Ready for your next chapter." in text
        assert "Recently completed" not in text
        assert editor.count("KMBOT", "/kmbot-api/tasks") == 0
        assert page.locator("#agentList a[href='/book/16']").count() == 1
        page.locator("#agentList a[href='/book/16']").click()
        page.locator("#chapterTitle").wait_for()
        assert page.url.endswith("/book/16")
        browser.close()


def requested():
    return _view(15, phase="approved_unwritten", layout_status="approved", version=0,
                 write_requested_at="2026-12-12T22:00:00Z")


def test_only_a_live_chapter_write_counts_and_a_delivered_version_wins():
    editor = Editor([requested(), _view(16, **READY_16)])
    with sync_playwright() as pw:
        browser, page = _open(pw, editor)
        _everything(page)
        page.locator("#agentCatchup").wait_for()
        assert "Writing requested" in page.inner_text("#agentCatchup")
        assert "Currently writing" not in page.inner_text("#agentCatchup")
        editor.views[15]["writing"] = True
        page.reload()
        _everything(page)
        page.locator("#agentCatchup").get_by_text("Currently writing", exact=True).wait_for(timeout=10000)
        assert "Episode 15" in page.inner_text("#agentCatchup")
        editor.views[15].update(**READY_16, version=1, writing=False)
        page.locator("#agentList a[href='/book/15']").wait_for(timeout=25000)
        assert "Currently writing" not in page.inner_text("#agentCatchup")
        assert "Writing requested" not in page.inner_text("#agentCatchup")
        assert "Recently completed" in page.inner_text("#agentList")
        page.reload()
        _everything(page)
        page.locator("#agentList a[href='/book/15']").wait_for()
        assert "Recently completed" not in page.inner_text("#agentList")
        browser.close()


def test_recent_changes_require_new_work_and_do_not_need_chat_access():
    editor = Editor([_view(1, group="written", **READY_16), _view(15, **READY_16),
                     _view(16, **READY_16), _view(17, phase="approved_unwritten", layout_status="approved")])
    editor.signed_in = False
    with sync_playwright() as pw:
        browser, page = _open(pw, editor)
        _everything(page)
        page.locator("#agentList a[href='/book/15']").wait_for()
        assert "Recently completed" not in page.inner_text("#agentList")
        assert page.locator("#agentList a").count() == 2
        editor.views[15].update(version=2)
        editor.views[16].update(status="approved", phase="approved")
        page.reload()
        _everything(page)
        page.locator("#agentList a[href='/book/15']").wait_for()
        assert "Recently completed" in page.inner_text("#agentList")
        assert "version 2" in page.inner_text("#agentList")
        assert page.locator("#agentList a").count() == 1
        assert "Episode 16" not in page.inner_text("#agentList")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
