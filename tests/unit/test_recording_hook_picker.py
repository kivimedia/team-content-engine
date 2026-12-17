"""T-28929 (13-Dec): "No hook assigned" on the list opens a hook picker, not the recording.

The picker shows the hook TCE recommends for that video first, then the whole hook
library without repeating it. Tapping the label must not open the studio; the rest
of the card still does.
"""

from pathlib import Path

from tests.unit.test_recording_studio_js import run_js

ROOT = Path(__file__).resolve().parents[2]
JS = (ROOT / "src/tce/api/recording.js").read_text(encoding="utf-8")
HTML = (ROOT / "src/tce/api/recording.html").read_text(encoding="utf-8")
LIBRARY = [
    {"id": "word-behind", "name": "Word behind you", "what": "A big word behind your head."},
    {"id": "punch-in", "name": "Punch in", "what": "The frame jumps closer."},
    {"id": "word-by-word", "name": "Word by word", "what": ""},
    {"id": "punch-in", "name": "Punch in", "what": "a duplicate row"},
    {"id": "", "name": "No id"},
]
HELPERS = ("visualHookOfferModel", "hookPickerModel")


def test_recommended_hook_comes_first_and_is_not_repeated_in_the_library():
    idea = {
        "candidate_id": "c1",
        "title": "Open your proposal on a phone",
        "visual_hook_offer": {"id": "word-behind", "name": "Word behind you", "what": "W", "why": "Y"},
    }
    data = run_js("hookPickerModel(idea, library)", helpers=HELPERS, idea=idea, library=LIBRARY)
    assert data["title"] == "Open your proposal on a phone"
    assert data["top"]["id"] == "word-behind" and data["top"]["why"] == "Y"
    assert data["top"]["clip"] == "/api/v1/hooks/word-behind/preview"
    assert [row["id"] for row in data["library"]] == ["punch-in", "word-by-word"]


def test_no_recommendation_still_offers_the_whole_library():
    idea = {"candidate_id": "c1", "title": "T"}
    data = run_js("hookPickerModel(idea, library)", helpers=HELPERS, idea=idea, library=LIBRARY)
    assert data["top"] is None
    assert [row["id"] for row in data["library"]] == ["word-behind", "punch-in", "word-by-word"]


def test_the_label_opens_the_picker_and_never_the_recording():
    start = JS.index('if (facts.status === "No hook assigned" && hookPickerAllowed(idea))')
    block = JS[start:JS.index("} else if (facts.status)", start)]
    assert "event.stopPropagation()" in block and "openHookPicker(idea)" in block
    assert "chooseIdea" not in block
    for element in ("hookPickSheet", "hookPickClose", "hookPickTitle", "hookPickTop", "hookPickList", "hookPickState"):
        assert f'id="{element}"' in HTML


def test_picker_is_not_offered_on_a_take_in_progress_or_to_a_client():
    start = JS.index("function hookPickerAllowed(idea)")
    body = JS[start:JS.index("}", start)]
    for guard in ("hookOfferAllowed(idea)", "on_the_way", "active_session_id", "continue_upload_id", "finalizing"):
        assert guard in body
