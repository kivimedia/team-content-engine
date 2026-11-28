"""Window grows to full screen (T-26347, 28-Nov-2026).

An opening from a reel Ziv sent: the take plays in a small rounded window on black under a
two-line title, the window grows a step on each word and fills the screen as the title
leaves. It needs no special performance, so its proof clip was rendered from his existing
take 524a7dfe and passed the frame check (every step within 0.02 s of its word, full screen
on the last word, the title never on the window and gone when it lands). It is therefore a
proved hook: in the library, pickable, with its preview, and not in the waiting list.
"""

from __future__ import annotations

from tce.hooks import catalog, library
from tests.unit.test_hook_library import LINEUP, WEEK, WS, run, store  # noqa: F401 - the shared fixture


def test_window_grow_is_proved_not_waiting():
    hook = catalog.BY_ID["window-grow"]
    assert hook in catalog.HOOKS
    assert "window-grow" not in {h.id for h in catalog.WAITING}
    assert hook.name == "Window grows to full screen"


def test_window_grow_has_its_preview_and_coach_lines():
    hook = catalog.BY_ID["window-grow"]
    assert hook.preview.is_file() and hook.preview.stat().st_size > 50_000
    assert len(hook.coach) == 3
    assert "beat on each word" in hook.coach[2]
    assert hook.script_need and "two-line title" in hook.script_need
    for text in (hook.name, hook.what, hook.record, hook.script_need, *hook.coach):
        assert "\u2014" not in text and "\u2013" not in text and "--" not in text


def test_window_grow_can_be_picked_for_the_week(store):  # noqa: F811
    entry = run(library.pick(WS, WEEK, "window-grow", LINEUP))
    assert entry["candidate_id"] and entry["chosen_by"] == "tce"
    data = run(library.library(WS, WEEK, LINEUP, lambda i: f"hooks/{i}/preview"))
    ids = [h["id"] for h in data["hooks"]]
    assert "window-grow" in ids
    assert "window-grow" not in [w["id"] for w in data["waiting"]]
