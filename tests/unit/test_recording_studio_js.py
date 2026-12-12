"""Recorder hook-chooser helpers, run in Node straight from recording.js. Synthetic values.

The helpers are top-level functions ahead of the studio closure so they can be
loaded without a DOM. They decide when the chooser shows, which option is
recommended and current, and how a choose-hook response rebinds the idea.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"
JS = API / "recording.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed")

HELPERS = ("payoffPhrase", "hookChooserModel", "packetToIdea")
CONSTS = ()


def _function(source: str, name: str) -> str:
    m = re.search(rf"^function {name}\(.*?^\}}\r?$", source, re.M | re.S)
    assert m, name
    return m.group(0)


def _const_block(source: str, name: str) -> str:
    """The top-level `const NAME = { ... };` block, lifted verbatim."""
    start = source.index(f"const {name} = {{")
    end = source.index("\n};", start) + len("\n};")
    return source[start:end]


def run_js(expr: str, *, helpers=HELPERS, consts=CONSTS, **bindings):
    source = JS.read_text(encoding="utf-8")
    script = "\n".join(_const_block(source, n) for n in consts)
    script += "\n" + "\n".join(_function(source, n) for n in helpers)
    for name, value in bindings.items():
        script += f"\nconst {name} = {json.dumps(value)};"
    script += f"\nprocess.stdout.write(JSON.stringify({expr}));"
    out = subprocess.run(
        [NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30
    ).stdout
    return json.loads(out)


def idea(**over) -> dict:
    base = {
        "candidate_id": "c1",
        "packet_id": "p1",
        "packet_version": 1,
        "title": "Plan the course from the problems",
        "big_idea": "Start from the outcome.",
        "bullets": ["one", "two", "three", "four", "five"],
        "script_phrases": ["Opening one.", "Second line.", "Third line.", "Payoff line."],
        "hook_options": [
            {
                "id": "h1",
                "text": "Opening one.",
                "question": "Q1",
                "payoff_phrase_id": "p004",
                "rationale": "R1",
            },
            {
                "id": "h2",
                "text": "Opening two.",
                "question": "Q2",
                "payoff_phrase_id": "p002",
                "rationale": "R2",
            },
            {
                "id": "h3",
                "text": "Opening three.",
                "question": "Q3",
                "payoff_phrase_id": "p009",
                "rationale": "R3",
            },
        ],
        "selected_hook_id": "h1",
        "beats": [
            {
                "id": "b1",
                "label": "one",
                "bullet_index": 0,
                "start_phrase_id": "p001",
                "end_phrase_id": "p002",
            }
        ],
        "interviewer_prompt": "Ask about outcomes.",
        "packet_format": "v2",
        "active_session_id": None,
        "active_session_status": None,
    }
    base.update(over)
    return base


def test_recording_js_and_html_parse():
    subprocess.run([NODE, "--check", str(JS)], check=True, timeout=30)
    html = (API / "recording.html").read_text(encoding="utf-8")
    for element_id in (
        "hookChooser",
        "hookChooserTitle",
        "hookChooserHint",
        "hookOptions",
        "hookPanel",
        # The opening is its own step before the studio (Ziv, 20-Sep), with a
        # way to ask for more, and the timer lives on the camera.
        "hookView",
        "hookViewOptions",
        "moreHooksButton",
        "moreHooksState",
        "timer",
        # The same five destinations as the rest of the workspace: choosing what
        # to record must not feel like leaving the app.
        "bottomNav",
    ):
        assert f'id="{element_id}"' in html
    assert 'class="camera-timer"' in html
    # The strip that said "Phone copy is safe" and counted clips is gone.
    assert "Phone copy is safe" not in html
    # And the record page is the studio now, nothing else. The ideas inbox, the
    # engine-state line, Produce now, Recorded and Put away all live in the
    # workspace; a second copy here showed him seventeen undecided ideas
    # immediately after he had chosen one.
    for gone in ("ideasSection", "ideasList", "moreIdeasButton", "produceNowButton",
                 "recordedSection", "awaySection", "engineState"):
        assert f'id="{gone}"' not in html, f"{gone} is still on the record page"


def test_model_ranks_recommended_first_and_marks_the_current_opening():
    model = run_js("hookChooserModel(idea)", idea=idea(selected_hook_id="h2"))
    assert model["show"] is True and model["locked"] is False
    assert [o["rank"] for o in model["options"]] == [1, 2, 3]
    assert [o["recommended"] for o in model["options"]] == [True, False, False]
    assert [o["current"] for o in model["options"]] == [False, True, False]
    assert model["currentId"] == "h2"
    # Payoff phrases resolve by phrase id; an out-of-range id degrades to empty.
    assert [o["payoff"] for o in model["options"]] == ["Payoff line.", "Second line.", ""]
    assert all(o["question"] and o["rationale"] for o in model["options"])


def test_model_recommends_the_opening_he_picked_himself():
    # T-27290: he picked opening two by hand on an earlier take; on his next
    # Record press it is the recommended one and already the current one.
    data = idea(selected_hook_id="h2")
    data["hook_options"][1]["chosen_by"] = "owner"
    model = run_js("hookChooserModel(idea)", idea=data)
    assert [o["recommended"] for o in model["options"]] == [False, True, False]
    assert [o["ownPick"] for o in model["options"]] == [False, True, False]
    assert model["currentId"] == "h2"
    # With no pick of his, the first one written stays the recommendation.
    model = run_js("hookChooserModel(idea)", idea=idea(selected_hook_id="h2"))
    assert [o["recommended"] for o in model["options"]] == [True, False, False]


def test_model_marks_the_opening_he_wrote_himself():
    # T-27344: his own line is on the list as his, and once chosen it is the
    # recommended and current one on the next Record press.
    data = idea(selected_hook_id="h3")
    data["hook_options"][2].update({"written_by": "owner", "chosen_by": "owner"})
    model = run_js("hookChooserModel(idea)", idea=data)
    assert [o["own"] for o in model["options"]] == [False, False, True]
    assert [o["recommended"] for o in model["options"]] == [False, False, True]
    assert model["currentId"] == "h3"


def test_model_falls_back_to_the_first_option_when_nothing_is_selected():
    model = run_js("hookChooserModel(idea)", idea=idea(selected_hook_id=None))
    assert model["currentId"] == "h1"
    assert model["options"][0]["current"] is True


@pytest.mark.parametrize(
    "context, queue_status",
    [
        ({"sessionStatus": "recording"}, None),
        ({"sessionStatus": "finalizing"}, None),
        ({"clipCount": 1}, None),
        ({"recorderActive": True}, None),
        ({}, "recording"),
    ],
)
def test_model_locks_once_a_take_set_holds_clips(context, queue_status):
    model = run_js(
        "hookChooserModel(idea, context)",
        idea=idea(active_session_status=queue_status, packet_version=3),
        context=context,
    )
    assert model["show"] is False and model["locked"] is True
    assert "locked" in model["reason"] and "v3" in model["reason"]


def test_model_does_not_lock_on_a_draft_session():
    model = run_js(
        "hookChooserModel(idea, context)",
        idea=idea(active_session_id="s1", active_session_status="draft"),
        context={"sessionStatus": "draft", "clipCount": 0},
    )
    assert model["show"] is True and model["locked"] is False


def test_model_hides_for_legacy_packets_and_single_options():
    legacy = run_js(
        "hookChooserModel(idea)",
        idea=idea(packet_format="legacy", hook_options=[], selected_hook_id=None),
    )
    assert legacy["show"] is False and legacy["locked"] is False and legacy["options"] == []
    single = run_js("hookChooserModel(idea)", idea=idea(hook_options=[idea()["hook_options"][0]]))
    assert single["show"] is False and len(single["options"]) == 1


def test_choose_hook_response_rebinds_the_idea_to_the_new_version():
    packet = {
        "id": "p2",
        "candidate_id": "c1",
        "version": 2,
        "bullets": ["one", "two", "three", "four", "five"],
        "script_phrases": ["Opening two.", "Second line.", "Third line.", "Payoff line."],
        "hook_options": idea()["hook_options"],
        "selected_hook_id": "h2",
        "beats": idea()["beats"],
        "interviewer_prompt": None,
        "packet_format": "v2",
        "status": "ready",
    }
    merged = run_js(
        "packetToIdea(idea, packet)",
        idea=idea(active_session_id="s-old", active_session_status="draft"),
        packet=packet,
    )
    assert merged["packet_id"] == "p2" and merged["packet_version"] == 2
    assert merged["selected_hook_id"] == "h2"
    assert merged["script_phrases"][0] == "Opening two."
    # Queue-only fields survive; the old draft session is not carried over.
    assert merged["title"] == "Plan the course from the problems"
    assert merged["candidate_id"] == "c1"
    assert merged["interviewer_prompt"] == "Ask about outcomes."
    assert merged["active_session_id"] is None and merged["active_session_status"] is None


# 28-Sep review: a new opening is scanned on its own, so a choice can come back a
# draft. packetToIdea dropped status and public_safety, and the studio opened a
# take set on a version the scan had just flagged.
VERDICT = ("flaggedLines", "ideaVerdict", "rebindIdeas")
FLAGGED = {
    "checked": True,
    "status": "issues",
    "issues": [
        {
            "field": "script_phrases[0]",
            "kind": "absolute_guarantee",
            "match": "works every time, guaranteed",
        },
        # The same promise matched a second time: still one line to read.
        {"field": "script_phrases[0]", "kind": "absolute_guarantee", "match": "time, guaranteed."},
        {"field": "bullets[2]", "kind": "participant_name", "match": "Dana"},
    ],
}


def verdict_js(expr: str, **bindings):
    return run_js(expr, helpers=HELPERS + VERDICT, consts=("FLAG_WORDS",), **bindings)


def test_a_choice_that_came_back_draft_carries_its_verdict_into_the_studio():
    packet = {
        "id": "p2",
        "version": 2,
        "script_phrases": ["This works every time, guaranteed.", "Second line."],
        "hook_options": idea()["hook_options"],
        "selected_hook_id": "h2",
        "beats": idea()["beats"],
        "packet_format": "v2",
        "status": "draft",
        "public_safety": FLAGGED,
    }
    merged = run_js("packetToIdea(idea, packet)", idea=idea(), packet=packet)
    assert merged["packet_status"] == "draft"
    assert merged["public_safety"] == FLAGGED

    verdict = verdict_js("ideaVerdict(packetToIdea(idea, packet))", idea=idea(), packet=packet)
    assert verdict["recordable"] is False
    # Where and what, in his words, with the words that were flagged.
    assert verdict["lines"] == [
        'Line 1 makes a promise: "works every time, guaranteed"',
        'Point 3 names someone from a call: "Dana"',
    ]
    assert "version 2" in verdict["summary"] and "not ready to record" in verdict["summary"]


@pytest.mark.parametrize(
    "status, recordable",
    [(None, True), ("ready", True), ("exported", True), ("draft", False), ("superseded", False)],
)
def test_only_a_version_the_scan_passed_is_recordable(status, recordable):
    # A queue idea carries no status of its own: the list only holds ready scripts.
    over = {} if status is None else {"packet_status": status}
    verdict = verdict_js("ideaVerdict(idea)", idea=idea(**over))
    assert verdict["recordable"] is recordable
    assert bool(verdict["summary"]) is not recordable


def test_a_draft_the_check_could_not_scan_still_says_why():
    unchecked = {"checked": False, "status": "unevaluated", "issues": []}
    verdict = verdict_js(
        "ideaVerdict(idea)", idea=idea(packet_status="draft", public_safety=unchecked)
    )
    assert verdict["recordable"] is False and verdict["lines"] == []
    assert "check" in verdict["summary"]


def test_a_flagged_version_leaves_the_list_and_a_fixed_one_comes_back():
    first = idea()
    other = idea(candidate_id="c2", packet_id="q1", title="Another idea")
    flagged = idea(packet_id="p2", packet_version=2, packet_status="draft", public_safety=FLAGGED)
    fixed = idea(packet_id="p3", packet_version=3, packet_status="ready")
    out = verdict_js(
        "[rebindIdeas(ideas, flagged), rebindIdeas(rebindIdeas(ideas, flagged), fixed),"
        " rebindIdeas(ideas, fixed)].map((list) => list.map((item) => item.packet_id))",
        ideas=[first, other],
        flagged=flagged,
        fixed=fixed,
    )
    assert out == [["q1"], ["q1", "p3"], ["p3", "q1"]]


# The ideas inbox, the engine-state line, the "Produce now" run words and the
# recorded list were all removed from the recorder on 22-Sep: every one of them
# now lives in the workspace (Topics, Today, Library), and keeping a second copy
# on the record page meant being shown seventeen undecided ideas straight after
# choosing one. Their tests went with them rather than being left to describe a
# flow that no longer exists.


def test_a_landscape_camera_is_cropped_to_a_vertical_video():
    """22-Sep: every clip this phone recorded was 2288x1288. Upright, but framed
    landscape, cutting off the top of his head and unpostable as a vertical."""
    js = JS.read_text(encoding="utf-8")
    assert "function portraitStream(" in js
    assert "aspectRatio" in js, "the portrait camera is not even asked for"
    # The canvas is what gets recorded AND previewed, or he cannot see the crop.
    assert "canvas.captureStream" in js
    assert "state.stream = portraitStream(camera);" in js
    assert 'srcObject = state.stream;' in js
    # Measured from real frames: a camera that reports nothing is not portrait.
    assert "function measure(stream)" in js
    assert "element.videoWidth" in js
    body = js[js.index("function portraitStream("):]
    body = body[: body.index("\n  async function requestWakeLock")]
    # Only a frame that is already 9:16 and encodable passes through; a 3:4
    # portrait (his 3000x4000) is cropped to 9:16 and scaled to full HD.
    assert "Math.abs(width / height - TARGET) < 0.01 && height <= 1920) return raw" in body
    assert "9 / 16" in body


def test_the_right_rail_is_text_size_not_a_scroll_slider():
    """The slider was "very un intuitive, first too slow then too fast" (23-Sep);
    plus and minus for the text size is what he adjusts mid-take."""
    html = (API / "recording.html").read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for gone in ("scrollPosition", "scrollUp", "scrollDown", "textSizeButton"):
        assert f'id="{gone}"' not in html, f"{gone} is still on the page"
        assert f'$("{gone}")' not in js, f"{gone} is still wired in the script"
    assert 'id="textBigger"' in html and 'id="textSmaller"' in html
    assert 'changeTextSize(.1)' in js and 'changeTextSize(-.1)' in js
    # Bounded, not cycling: one tap too many must never throw the words back to
    # their smallest mid-take, which the old single button did.
    body = js[js.index("function changeTextSize(") :][:400]
    assert "Math.min(TEXT_MAX, Math.max(TEXT_MIN" in body
    assert 'localStorage.setItem("tce-reader-size"' in body


def test_the_phone_camera_mode_is_gone_and_the_browser_asks_for_full_resolution():
    """23-Sep: "remove native camera mode its not usefull." And the browser camera
    asks for the sensor's largest mode, so the vertical crop reaches 1080x1920."""
    html = (API / "recording.html").read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert "nativeCamera" not in html and "nativeCamera" not in js
    assert "requestPictureInPicture" not in js
    assert "{ width: { ideal: 4096 }, height: { ideal: 3072 }, aspectRatio: { ideal: 4 / 3 } }" in js
    assert "canvas.height = Math.round(Math.min(1920, cropHeight) / 2) * 2;" in js

def test_the_camera_asks_for_the_full_hd_4_3_mode_before_the_12_megapixel_one():
    """19-Nov-2026: the sensor's largest mode (3000x4000) is redrawn at 12 megapixels a frame and
    his walks from it came out at 13 to 25 pictures a second. Asked as 1920x1440, Chrome on
    Android gives a portrait 1440x1920 that crops to exactly 1080x1920, same framing."""
    js = JS.read_text(encoding="utf-8")
    ladder = js.split("const CAMERA_ATTEMPTS = [", 1)[1].split("];", 1)[0]
    entries = [line.strip().rstrip(",") for line in ladder.splitlines() if line.strip() and not line.strip().startswith("//")]
    assert (
        "const FULL_HD_4_3 = { width: { ideal: 1920 }, height: { ideal: 1440 }, aspectRatio: { ideal: 4 / 3 } };" in js
    )
    big = "{ width: { ideal: 4096 }, height: { ideal: 3072 }, aspectRatio: { ideal: 4 / 3 } }"
    assert entries.index("FULL_HD_4_3") < entries.index(big)
    # Taken only when tall enough to crop full HD from; a smaller portrait answer moves on.
    loop = js[js.index("async function openCamera(") :][:2500]
    assert "attempt === FULL_HD_4_3 && opened.height < 1920" in loop
    assert loop.index("attempt === FULL_HD_4_3 && opened.height < 1920") < loop.index("if (portrait) {")


@pytest.mark.parametrize("name, close", [("recording-solo.js", "stop"), ("book.js", "close")])
def test_record_without_a_script_and_the_book_ask_for_the_full_hd_4_3_mode_first(name, close):
    """20-Nov-2026, Ziv said "solo": his take on Record without a script came from the 3000x4000
    mode at 22 pictures a second. Same change as the studio, same guard."""
    js = (API / name).read_text(encoding="utf-8")
    assert (
        "const FULL_HD_4_3 = { width: { ideal: 1920 }, height: { ideal: 1440 }, aspectRatio: { ideal: 4 / 3 } };" in js
    )
    ladder = js.split("const CAMERA_ATTEMPTS = [", 1)[1].split("];", 1)[0]
    entries = [line.strip().rstrip(",") for line in ladder.splitlines() if line.strip() and not line.strip().startswith("//")]
    big = "{ width: { ideal: 4096 }, height: { ideal: 3072 }, aspectRatio: { ideal: 4 / 3 } }"
    assert entries.index("FULL_HD_4_3") < entries.index(big)
    guard = f"if (attempt === FULL_HD_4_3 && opened.height >= opened.width && opened.height < 1920) {{ {close}(opened); continue; }}"
    loop = js[js.index("async function openCamera(") :][:2500]
    assert guard in loop and loop.index(guard) < loop.index("{ chosen = opened; break; }")


def test_the_opening_and_a_first_point_that_repeat_it_are_one_line():
    """Choosing the recommended opening usually gives back the first bullet almost
    word for word ("...back on the phone." / "...back on the phone after the
    event"), and the reader printed both."""
    js = JS.read_text(encoding="utf-8")
    assert "function sameLine(" in js
    body = js[js.index("function sameLine(") : js.index("function openingLine(")]
    # Unicode aware, or a Hebrew script compares as two empty strings and every
    # line merges with every other one.
    assert r"\p{L}" in body and "/gu" in body
    assert "startsWith" in body
    # One id per line: a standalone opening must not answer to point 1's jump.
    assert 'openingLine(idea, hook.text, "points-opening")' in js
    assert 'openingLine(idea, text, "points-0")' in js


def test_while_recording_the_right_hand_button_finishes_for_real():
    """"I cant finish! its not working": the only finish button on screen while
    recording was Finish clip, which closes the clip and sends nothing."""
    css = (API / "recording.css").read_text(encoding="utf-8")
    assert ".studio-view.is-recording #finishSessionButton small { display: none; }" in css
    # And beside it, Stop: keeps the take without sending it (23-Sep, "I am stuck").
    assert ".studio-view.is-recording #finishClipButton { display: block; }" in css
    # Above the video, which covered them in a split-screen half.
    assert ".studio-view.is-recording .controls { z-index: 30; }" in css
    js = JS.read_text(encoding="utf-8")
    # And it is never the greyed-out one.
    assert '$("finishSessionButton").disabled = false;' in js
    # The message about unsent video must never send him to a button. Since 15-Oct
    # (T-11436) nothing is pressed again: it is sent again by itself, from any page.
    assert "It is sent again in a few seconds, from any TCE page." in js
    assert "press Finish clip again" not in js
