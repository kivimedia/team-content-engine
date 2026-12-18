"""Opening regression checks on drawn frames, timed words and saved cuts."""

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw
import pytest

from tce.hooks.catalog import BY_ID
from tce.hooks import edit_open
from tce.production.creatorz import reels
from tce.production.creatorz.engine.creatorz_reel import opening


def make(hid, line, **inputs):
    words = [{"text": t, "s": i * .35, "e": i * .35 + .3} for i, t in enumerate(line.split())]
    return edit_open.recipe(BY_ID[hid], [{"out_in": 0, "out_out": 6, "owords": words, "text": line}], [], inputs)


def test_punch_does_not_target_question_filler():
    line = "What if everything you knew about success was wrong?"
    p = make("punch-in", line)
    assert p["keyword"] == "success"
    assert p["cue_s"] == pytest.approx(2.1)
    assert make("punch-in", line, keyword="What")["keyword"] == "What"


def test_growing_window_does_not_invent_a_partial_title():
    p = make("window-grow", "Stop. Watch. Listen. This could change everything.")
    assert p["title"] == ""
    assert make("window-grow", "Stop. Watch.", title="Two signals")["title"] == "Two signals"


@pytest.mark.parametrize("hid", ["window-grow", "punch-in", "big-number", "comment-answer"])
def test_headline_cannot_swallow_following_speech_or_leave_dangling_strike(hid):
    p = make(hid, "Give yourself 30 days to build a better habit", comment="Why?")
    moments = [{"type": "headline", "at": {"pick": 0, "word": "better"}, "text": "BETTER"},
               {"type": "strike", "at": {"pick": 0, "word": "habit"}, "target": 0},
               {"type": "headline", "at": {"pick": 1, "word": "Later"}, "text": "LATER"},
               {"type": "strike", "at": {"pick": 1, "word": "change"}, "target": 2}]
    r = reels.reel_plan(src=Path("x"), words_path=Path("w"), work=Path("work"), keep=[[0, 3], [5, 12]],
                        lang="en", moments=moments, punchline=None, bed=None, studio_opening=p)
    assert r["moments"] == [moments[2], dict(moments[3], target=0)]
    assert moments[3]["target"] == 2


@pytest.mark.parametrize("hid", ["payoff-rewind", "outline-behind-title", "beat-the-clock"])
def test_openings_leave_close_up_eyes_and_mouth_clear(hid):
    size = (270, 480)
    img = Image.new("RGBA", size, "#465563")
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).ellipse((42, 0, 230, 340), fill=255)
    p = make(hid, "Big ideas start small", result_s=0.6, setup_s=1.8,
             challenge_start_s=0, challenge_end_s=5, target="Tie the knot")
    assert p["state"] == "ready"
    view = opening.OpeningRenderer(p, size, lambda t: img, lambda t: mask, {})
    frame = view.draw(img, .1)
    diff = ImageChops.difference(frame.convert("RGB"), img.convert("RGB"))
    assert diff.getbbox()
    assert diff.crop((60, 65, 210, 285)).getbbox() is None


def test_only_one_camera_punch_during_the_selected_opening():
    from tce.production.creatorz.engine.creatorz_reel import cut

    shots = [{"src_in": j * 2, "src_out": j * 2 + 1.5, "out_in": j * 1.5} for j in range(3)]
    cut.frame_shots(shots, [None] * 3, [1.2, 1.3, 1.2], 30,
                    {"studio_opening": {"id": "punch-in", "state": "ready", "end_s": 3}}, 120)
    assert [s["scale"] for s in shots] == [1.0, 1.0, 1.2]
    assert shots[0]["push"] == shots[1]["push"] == 0


def test_one_punch_leaves_the_zooms_after_the_opening_on_shots_as_the_engine_hands_them():
    # T-29966: cut.run frames the shots BEFORE timeline() stamps out_in, so a rule that
    # read out_in saw 0 for every shot and flattened the zoom and push of the whole film.
    from tce.production.creatorz.engine.creatorz_reel import cut

    shots = [{"src_in": 0.0, "src_out": 2.0}, {"src_in": 5.0, "src_out": 7.5}, {"src_in": 20.0, "src_out": 23.0}]
    assert not any("out_in" in s for s in shots)
    cut.frame_shots(shots, [None] * 3, [1.0, 1.18, 1.35], 30,
                    {"studio_opening": {"id": "punch-in", "state": "ready", "end_s": 3.0}}, 120)
    # The second shot starts at 2.0 s, inside the opening; the third at 4.5 s, after it.
    assert [s["scale"] for s in shots] == [1.0, 1.0, 1.35]
    assert shots[0]["push"] == shots[1]["push"] == 0
    assert shots[2]["push"] > 0


def test_window_grow_keeps_the_last_word_of_a_split_delivery():
    p = make("window-grow", "Then everything.")
    last = {"t0": 2.47, "t1": 2.83, "text": "everything."}
    p.update(duration=3.567)
    shown = opening.title_captions(p, [last])
    assert shown[-1]["t1"] == 3.567
    assert last["t1"] == 2.83
    assert opening.title_captions(dict(p, duration=9), [last]) == [last]
