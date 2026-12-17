"""Regression checks for the 12 December Hooks recording review."""

import asyncio
import uuid

import pytest

from tce.hooks import edit_open, library

WEEK = "2026-12-07"


@pytest.fixture()
def owner(tmp_path, monkeypatch):
    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    return uuid.uuid4()


def test_twelve_accepted_recommendations_survive_a_reload(owner):
    ids = [str(uuid.uuid4()) for _ in range(12)]
    lineup = {"primary": [{"candidate_id": cid, "title": "I sent a quick quote."} for cid in ids]}
    chosen = {}
    for cid in ids:
        offer = library.recommend(owner, cid, "I sent a quick quote.")
        chosen[cid] = offer["id"]
        asyncio.run(library.pick(owner, WEEK, offer["id"], lineup, cid))
    page = asyncio.run(library.library(owner, WEEK, lineup, lambda h: h))
    assert page["picked"] == len(ids)
    assert {cid: edit_open.selected(owner, cid) for cid in ids} == chosen
    assert {cid: library.for_video(owner, WEEK, cid)[0]["id"] for cid in ids} == chosen


def test_new_recording_defaults_to_full_script():
    from pathlib import Path

    js = (Path(__file__).parents[2] / "src/tce/api/recording.js").read_text(encoding="utf-8")
    assert 'setMode(idea.continue_upload_id ? "script" : "points")' not in js
    assert "setMode(initialReaderMode(idea" in js


def test_reused_hook_can_be_moved_or_removed_independently(owner):
    a, b, c = [str(uuid.uuid4()) for _ in range(3)]
    lineup = {"primary": [{"candidate_id": i, "title": i} for i in [a, b, c]]}
    for i in [a, b]:
        asyncio.run(library.pick(owner, WEEK, "big-number", lineup, i, inputs={"number": "9"}))
    page = asyncio.run(library.library(owner, WEEK, lineup, lambda h: h))
    row = next(h for h in page["hooks"] if h["id"] == "big-number")
    assert page["featured_hook_id"] == row["id"]
    assert {p["candidate_id"] for p in row["picks"]} == {a, b}
    with pytest.raises(library.HookError, match="Choose which"):
        asyncio.run(library.unpick(owner, WEEK, "big-number"))
    asyncio.run(library.pick(owner, WEEK, "big-number", lineup, c, move_from=b))
    assert edit_open.selected(owner, b) is None
    assert edit_open.binding(owner, c, None)["inputs"] == {}
    assert edit_open.binding(owner, a, None)["inputs"] == {"number": "9"}
    asyncio.run(library.unpick(owner, WEEK, "big-number", c))
    assert edit_open.selected(owner, a) == "big-number"
    assert edit_open.selected(owner, c) is None
    with pytest.raises(library.HookError, match="changed"):
        asyncio.run(library.pick(owner, WEEK, "big-number", lineup, c, move_from=b))


def test_approved_evidence_precedes_generic_effects_and_learning_breaks_ties(owner, monkeypatch):
    from tce.hooks import auto_inputs, hook_learning

    cid = str(uuid.uuid4())
    monkeypatch.setattr(hook_learning, "ranking", lambda ws: {"punch-in": 0.8, "word-behind": 0.1})
    assert library.recommend(owner, cid, "Try this.")["id"] == "punch-in"
    monkeypatch.setattr(auto_inputs, "for_candidate", lambda ws, cid, text: {"comment": "How much?", "_cues": {}})
    monkeypatch.setattr(auto_inputs, "preferred", lambda prepared: ["comment-answer"])
    monkeypatch.setattr(auto_inputs, "can_prepare", lambda hid, prepared: hid == "comment-answer")
    offer = library.recommend(owner, cid, "A customer asked how much this costs.")
    assert offer["id"] == "comment-answer"
    assert offer["inputs"] == {"comment": "How much?"}
    assert "_cues" not in str(offer)
    asyncio.run(library.set_opening_list(owner, cid, ["whip-in"]))
    assert library.recommend(owner, cid, "Try this.")["id"] == "whip-in"
    asyncio.run(library.set_no_visual(owner, cid, True))
    assert library.recommend(owner, cid, "Try this.") is None
    page = asyncio.run(library.library(owner, WEEK, {"primary": [{"candidate_id": cid}]}, lambda h: h))
    assert page["featured_hook_id"] is None


def test_prepared_pick_never_replaces_opt_out_or_an_existing_visual(owner):
    cid = str(uuid.uuid4())
    lineup = {"primary": [{"candidate_id": cid}]}
    asyncio.run(library.set_no_visual(owner, cid, True))
    with pytest.raises(library.HookError, match="changed"):
        asyncio.run(library.pick(owner, WEEK, "whip-in", lineup, cid, keep_words=True))
    assert library.no_visual(owner, cid)
    asyncio.run(library.set_no_visual(owner, cid, False))
    asyncio.run(library.pick(owner, WEEK, "comment-answer", lineup, cid,
                             inputs={"comment": "How much?"}, keep_words=True))
    with pytest.raises(library.HookError, match="changed"):
        asyncio.run(library.pick(owner, WEEK, "whip-in", lineup, cid, keep_words=True))
    active = library.for_video(owner, WEEK, cid)[0]
    assert active["inputs"] == {"comment": "How much?"}
    assert active["coach"] == [active["record"]]
    assert "Read the opening" in active["record"]
