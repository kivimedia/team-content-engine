"""In-memory, owner-only previews. No network, database, render or publication."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from tce.hooks.growth_creative import creative_kit

_TITLE = "Separating the extras in a proposal"
_SCENE = "The flower wall was in the same list as the chairs."
_QUESTION = "Which of these came with the room?"
_BODY = ["I moved the flower wall under extras.", "The chairs stayed in the package."]


def _packet():
    return {
        "status": "ready",
        "public_safety": {"checked": True, "status": "clean"},
        "script_phrases": [_SCENE, *_BODY],
        "hook_options": [
            {"id": "a", "opening_style": "Story", "text": _SCENE},
            {"id": "b", "opening_style": "Curiosity", "text": _QUESTION},
            {"id": "c", "opening_style": "Authority", "text": "My proposal rule."},
        ],
        "selected_hook_id": "a",
        "citations_private": [{"excerpt": "never expose this"}],
    }


def test_owner_must_be_explicit():
    kit = creative_kit(title=_TITLE, packet=_packet(), original_id="private-original")
    assert not kit["ready"] and not kit["visual_ready"]
    assert _TITLE not in str(kit) and "private-original" not in str(kit)


def test_approved_packet_is_untouched_and_the_alternate_is_separate():
    packet = _packet()
    before = deepcopy(packet)
    kit = creative_kit(owner=True, title=_TITLE, packet=packet, assigned_style="Story")
    assert packet == before
    assert kit["preview_only"] and kit["ready"] and kit["source"] == "packet"
    assert kit["openings"] == {"scene": _SCENE, "curiosity": _QUESTION}
    assert kit["actual_style"] == "" and kit["changed"] is None
    assert kit["variants"][0]["opening"] == _QUESTION
    assert kit["payoff"] == _BODY[-1]
    assert kit["story"]["paragraph"] == " ".join(packet["script_phrases"])
    assert " ".join(kit["carousel"][1:]) == kit["story"]["paragraph"]
    assert "never expose this" not in str(kit) and "My proposal rule" not in str(kit)


def test_the_edit_wins_over_a_previous_script_and_is_identifiable():
    cut = f"{_QUESTION} I checked each item. Only the tables were included."
    kit = creative_kit(
        owner=True, title=_TITLE, packet=SimpleNamespace(**_packet()), spoken_text=cut,
        assigned_style="scene", original_id="original", edit_id="revision-3",
    )
    assert kit["actual_style"] == "curiosity" and kit["changed"] is True
    assert kit["story"]["paragraph"] == cut
    assert kit["source"] == "final_edit" and _BODY[-1] not in str(kit)
    alternate, = kit["variants"]
    assert alternate["opening"] == _SCENE and alternate["preview_only"]
    assert alternate["edit_id"] == "revision-3" and alternate["original_id"] == "original"


def test_an_ambiguous_take_or_a_changed_first_line_cannot_inherit_a_result():
    packet = _packet()
    packet["hook_options"].append({"id": "d", "text": "The flower wall"})
    for cut in (_SCENE, "I rewrote this opening myself."):
        kit = creative_kit(
            owner=True, title=_TITLE, packet=packet, assigned_style="scene",
            spoken_text=f"{cut} I moved the wall to extras.",
        )
        assert not kit["actual_style"] and kit["changed"] and not kit["variants"]


@pytest.mark.parametrize("text", [
    "Follow me for more.",
    "Comment below for a guide.",
    "Book a strategy session.",
    "DM me your answer.",
    "This costs $500.",
    "Email person@example.com.",
    "The customer said something in private.",
    "Open https://example.invalid/card",
])
def test_bad_final_copy_does_not_use_old_script_or_echo_unsafe_text(text):
    kit = creative_kit(owner=True, title=_TITLE, packet=_packet(), spoken_text=f"{_SCENE} {text}")
    assert not kit["ready"] and kit["visual_ready"] and kit["source"] == "title"
    assert not kit["variants"] and not kit["story"] and not kit["carousel"]
    assert text not in str(kit) and _SCENE not in str(kit)


def test_public_title_only_has_useful_directions_without_inventing_remarks():
    kit = creative_kit(owner=True, title="Who owns the next follow-up?")
    assert "next-step" in kit["first_frame"]
    assert len(kit["shot_list"]) == 3 and "owner and date" in kit["shot_list"][2]
    assert not kit["ready"] and not any(kit["openings"].values())
    assert not creative_kit(owner=True, title="Write to person@example.com")["visual_ready"]
    assert not creative_kit(owner=True, title=_TITLE, packet={**_packet(), "status": "draft"})["ready"]
    unsafe = {**_packet(), "public_safety": {"status": "issues"}}
    assert not creative_kit(owner=True, title=_TITLE, packet=unsafe)["ready"]


def test_only_cleared_clips_for_this_lesson_remove_a_pickup():
    wide = {"source_id": "roll3", "approved": True, "framing": "wide", "start_s": 2.0,
            "end_s": 5.0, "original_id": "original", "private": "not for the preview"}
    kit = creative_kit(owner=True, title=_TITLE, original_id="original", footage=[
        wide, wide, {**wide, "framing": "demo", "approved": False},
        {**wide, "framing": "detail", "end_s": 1.5},
        {**wide, "framing": "demo", "original_id": "another"},
    ])
    assert len(kit["shot_list"]) == 2 and len(kit["reused"]) == 1
    assert kit["reused"][0]["start_s"] == 2.0 and "private" not in str(kit)
    assert "optional item" in kit["shot_list"][0]


def _long_lesson(sparse):
    # Two common ASR shapes for one long lesson. The example sits well inside it.
    before = [
        "I checked the room layout before the meeting",
        "The seating plan listed each item on its own row",
        "I needed the same detail in the estimate",
        "A first draft kept everything under one heading",
        "The first page showed how the room would look",
        "I opened the package description beside that page",
        "Furniture and decorations were mixed together",
        "I wanted each choice to stand on its own",
        "The layout was easy to read once I knew the room",
        "The confusing part was the decision on the page",
        "I went back to the version we use for planning",
        "It was easier to spot the difference there",
    ]
    example = [
        "For example, the flower wall sat beside the chairs",
        "I moved the flower wall under extras",
        "The chairs stayed in the package",
    ]
    after = [
        "I checked the hallway setup in the same way",
        "The next version kept the drawings together",
        "The floor plan still showed where the furniture went",
        "I checked the other pages against that first layout",
        "The first page now matched the planning sheet",
        "I went back to the printed version for a final check",
        "The practical test came at the end of the meeting",
        "I covered the illustrations with a blank page",
        "I read each choice aloud before sending the estimate",
        "I marked anything that still needed a decision",
        "The last page now showed only those decisions",
        "I kept that list beside the layout during the call",
    ]
    sep = ", " if sparse else ". "
    return sep.join(before + example) + ". " + sep.join(after) + "."


@pytest.mark.parametrize("sparse", [False, True])
def test_long_edit_selects_a_contiguous_example_without_rewriting(sparse):
    copy = _long_lesson(sparse)
    assert 1_000 < len(copy) < 2_100 and 185 <= len(copy.split()) <= 410
    kit = creative_kit(owner=True, title=_TITLE, spoken_text=copy)
    slides = kit["carousel"]
    assert 3 <= len(slides) <= 10
    assert slides[0] == _TITLE and all(len(card) <= 200 for card in slides)
    excerpt = " ".join(slides[1:])
    assert excerpt in copy and "I moved the flower wall under extras" in excerpt
    story = kit["story"]
    assert story["headline"] == _TITLE
    assert 0 < len(story["paragraph"]) <= 245 and story["paragraph"] in copy
    assert "flower wall" in story["paragraph"] and "chairs" in story["paragraph"]
    assert kit["preview_only"] and kit["ready"]


def test_do_not_extract_even_a_clean_example_from_an_unsafe_edit():
    copy = _long_lesson(False) + " Follow me for more."
    kit = creative_kit(owner=True, title=_TITLE, spoken_text=copy)
    assert not kit["ready"] and not kit["carousel"] and not kit["story"]


def test_fallback_openings_are_grounded_suggestions_without_false_delivery_credit():
    copy = f"{_SCENE} {_BODY[0]} {_BODY[1]}"
    kit = creative_kit(owner=True, title=_QUESTION, spoken_text=copy)
    assert kit["openings"] == {"scene": _SCENE, "curiosity": _QUESTION}
    assert kit["actual_style"] == "" and kit["changed"] is None
    other = creative_kit(owner=True, title=_TITLE, spoken_text=f"{_SCENE} {_QUESTION} {_BODY[0]}")
    assert other["openings"] == kit["openings"]
    assert not creative_kit(owner=True, title="Follow me for more.", spoken_text=copy)["openings"]["curiosity"]


def test_use_only_intact_spoken_clauses_for_the_opening_and_final_line():
    title = "Why the flower wall went under extras"
    copy = _long_lesson(True)
    kit = creative_kit(owner=True, title=title, spoken_text=copy)
    assert kit["openings"]["scene"] == "I checked the room layout before the meeting"
    assert kit["openings"]["curiosity"] == title
    assert kit["payoff"] == "I kept that list beside the layout during the call."
    assert copy.endswith(kit["payoff"]) and kit["actual_style"] == ""


def test_no_word_count_truncation_when_there_are_no_clear_boundaries():
    clause = "A scope of work with " + "a very long item " * 25 + "on the last line."
    kit = creative_kit(owner=True, title=_TITLE, spoken_text=f"{clause} {clause}")
    assert kit["preview_only"] and not kit["story"] and not kit["carousel"]
    assert "Review" in kit["reason"]
