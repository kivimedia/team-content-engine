"""Every hook and trend comes with the exact words to say, never a gesture to work
out (T-28622, 11 Dec 2026). Ziv rejected "do something with your hand so you know
which is before and which is after": a Split screen opening is a Before line and an
After line he reads word for word, and a script with no real before and after keeps
its opening and gets other hooks suggested. The writer is stubbed; synthetic values."""

from __future__ import annotations

import asyncio
import re
import types
import uuid

import pytest

from tce.editorial.packets import PacketOutcome, build_more_hooks_prompt
from tce.hooks import catalog, format_script, formats, library, script_fit, trend_idea
from tce.settings import settings

WS = uuid.UUID("00000000-0000-4000-8000-000000028622")
WEEK = "2026-12-14"
CID = "22222222-3333-4444-8555-666666666666"
LINEUP = {"primary": [{"candidate_id": CID, "title": "Approving a post used to take seven sections", "filmed": False}], "reserve": []}
EXAMPLE = ("Before: seven sections and three questions, just to approve one post. "
           "After: the caption, the photos, a time, and one word. Approve.")
GESTURE = re.compile(r"\b(gesture|use your hands?|raise (your|one|a) hand|point (at|to|down)|face or)\b", re.I)
SPLIT = catalog.BY_ID["split-screen"]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def test_no_hook_or_trend_asks_for_a_gesture():
    for hook in catalog.HOOKS:
        for line in (hook.what, hook.record, *hook.coach, hook.script_need):
            assert not GESTURE.search(line), (hook.id, line)
    for fmt in formats.FORMATS:
        for step in fmt.steps:
            for line in (*step.coach, step.does):
                assert not GESTURE.search(line), (fmt.id, step.id, line)
        assert not GESTURE.search(fmt.what), fmt.id


def test_split_screen_asks_for_the_before_and_after_words():
    assert "Before: " in SPLIT.script_need and "After: " in SPLIT.script_need
    assert any("Before line" in line and "After line" in line for line in SPLIT.coach)
    assert "hand" not in " ".join(SPLIT.coach).lower()


def test_the_example_reads_as_a_before_and_an_after():
    before, after = catalog.before_after(EXAMPLE)
    assert before == "seven sections and three questions, just to approve one post."
    assert after.startswith("the caption, the photos") and after.endswith("Approve.")
    assert catalog.words_problem(SPLIT, EXAMPLE) is None
    assert catalog.before_after("Avant : sept sections. Après : un mot.") == ("sept sections.", "un mot.")


@pytest.mark.parametrize("line", [
    "Seven sections used to be the way to approve a post. Now it is one word.",
    "Here is the thing: one word.",
    "Before: seven sections. Before: one word.",
])
def test_no_real_before_and_after_is_refused_with_other_hooks(line):
    problem = catalog.words_problem(SPLIT, line)
    assert problem and "no real before and after" in problem
    assert "Hooks that fit it:" in problem and "Split screen" not in problem.split("Hooks that fit it:")[1]


@pytest.mark.parametrize("line", [
    "Before: seven sections (use your hand). After: one word.",
    "[point at the screen] Eighty percent of my clients rebook.",
    "*clap* Eighty percent.",
    "Point at the camera: eighty percent.",
])
def test_a_direction_instead_of_words_is_refused(line):
    hook = SPLIT if line.startswith("Before") else catalog.BY_ID["big-number"]
    assert "direction in it" in catalog.words_problem(hook, line)


@pytest.mark.parametrize("line", [
    "Eighty percent of my clients rebook. Hold up: here is why.",
    "These numbers point to one thing.",
])
def test_ordinary_spoken_words_pass(line):
    assert catalog.words_problem(catalog.BY_ID["big-number"], line) is None


def test_the_writer_is_told_words_only_and_given_the_split_shape():
    packet = types.SimpleNamespace(hook_options=[], script_phrases=["Old opening.", "Payoff."])
    cand = types.SimpleNamespace(title="Approving a post", lesson="L", citations_private=[])
    split = build_more_hooks_prompt(packet, cand, 1, SPLIT)
    assert catalog.SPOKEN_ONLY in split and catalog.SPLIT_EXAMPLE in split
    other = build_more_hooks_prompt(packet, cand, 1, catalog.BY_ID["big-number"])
    assert catalog.SPOKEN_ONLY in other and catalog.SPLIT_EXAMPLE not in other
    assert "stage directions" in format_script.SYSTEM and "never a gesture" in trend_idea.SYSTEM


def _stub(monkeypatch, opening):
    calls = {}
    packet = types.SimpleNamespace(id=uuid.uuid4(), hook_options=[{"id": "h1", "text": "Old opening."}],
                                   citations_private=[])

    async def current(_sm, _ws, _cid):
        return packet

    async def more(_sm, ws, packet_id, *, wanted, visual_hook, number=None):
        return PacketOutcome(status="ok", packet={"id": "p2", "hook_options": [
            {"id": "h1", "text": "Old opening."}, {"id": "h2", "text": opening}]})

    async def choose(_sm, ws, packet_id, hook_id):
        calls["choose"] = (packet_id, hook_id)
        return PacketOutcome(status="ok", detail="")

    monkeypatch.setattr(script_fit, "_current_packet", current)
    monkeypatch.setattr(script_fit, "more_hook_options", more)
    monkeypatch.setattr(script_fit, "choose_hook_with_script", choose)
    return calls


def test_split_screen_with_the_words_goes_into_the_script(monkeypatch, store):
    calls = _stub(monkeypatch, EXAMPLE)
    run(library.pick(WS, WEEK, "split-screen", LINEUP))
    got = run(script_fit.fit_script(None, WS, WEEK, CID, "split-screen"))
    assert got["state"] == "fitted" and EXAMPLE in got["detail"]
    assert calls["choose"] == ("p2", "h2")


def test_split_screen_without_a_before_and_after_keeps_the_script(monkeypatch, store):
    calls = _stub(monkeypatch, "Approving a post used to be slow and now it is fast.")
    run(library.pick(WS, WEEK, "split-screen", LINEUP))
    got = run(script_fit.fit_script(None, WS, WEEK, CID, "split-screen"))
    assert got["state"] == "kept" and "no real before and after" in got["detail"]
    assert "Hooks that fit it:" in got["detail"] and "choose" not in calls
