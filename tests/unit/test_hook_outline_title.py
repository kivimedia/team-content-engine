"""Outline title behind you (T-26347, 29-Nov-2026).

An opening from a reel Ziv sent: a two-word title drawn twice, a filled yellow copy behind
the speaker (the cut-out covers it) and a pink outline-only copy on top, so the word reads
where he covers the fill, with small one-word captions below. Word behind you has no outline
layer on top, so this is its own entry. It needs no special performance, so its proof clip
was rendered from his existing take 445b0c26 ("it's not done") and passed the frame check
(fill partly behind him, outline on top over him and in the open, captions on their word,
title above his eyes). Ziv, 29-Nov: it floated above his head, so it now sits mid-frame just
under his chin like the reel (picture lifted, top line tucked behind his chin). It is therefore a proved hook: pickable, with its preview, not waiting.
"""

from __future__ import annotations

from tce.hooks import catalog, library
from tests.unit.test_hook_library import LINEUP, WEEK, WS, run, store  # noqa: F401 - the shared fixture


def test_outline_title_is_proved_not_waiting():
    hook = catalog.BY_ID["outline-behind-title"]
    assert hook in catalog.HOOKS
    assert "outline-behind-title" not in {h.id for h in catalog.WAITING}
    assert hook.name == "Outline title behind you"
    assert "word-behind" in catalog.BY_ID


def test_outline_title_has_its_preview_and_coach_lines():
    hook = catalog.BY_ID["outline-behind-title"]
    assert hook.preview.is_file() and hook.preview.stat().st_size > 50_000
    assert len(hook.coach) == 3
    assert "under your chin" in hook.coach[1] and "hand" not in hook.coach[1].replace("Hands low", "")  # T-28622: no gesture
    assert "under your chin" in hook.what and "above your head" not in hook.record
    assert hook.script_need and "two-word title" in hook.script_need
    for text in (hook.name, hook.what, hook.record, hook.script_need, *hook.coach):
        assert "\u2014" not in text and "\u2013" not in text and "--" not in text


def test_outline_title_can_be_picked_for_the_week(store):  # noqa: F811
    entry = run(library.pick(WS, WEEK, "outline-behind-title", LINEUP))
    assert entry["candidate_id"] and entry["chosen_by"] == "tce"
    data = run(library.library(WS, WEEK, LINEUP, lambda i: f"hooks/{i}/preview"))
    ids = [h["id"] for h in data["hooks"]]
    assert "outline-behind-title" in ids
    assert "outline-behind-title" not in [w["id"] for w in data["waiting"]]
