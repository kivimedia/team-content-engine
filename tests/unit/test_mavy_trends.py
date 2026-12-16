"""Reproductions for Mavy's pilot Trend sample and export pass."""

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest

from tce.hooks import format_edit, formats, montage
from tce.production.creatorz import reels
from tce.production.creatorz.engine.creatorz_reel import compose_plan, layout


def test_lower_captions_keep_the_platform_controls_clear():
    y = layout.caption_lines([None])[0]
    assert 0.72 * layout.H <= y <= layout.BOTTOM_SAFE - 66


def test_montage_needs_material_for_distinct_shots_and_keeps_the_reveal():
    with pytest.raises(ValueError, match="shot"):
        montage.spans([], 1.1)
    with pytest.raises(ValueError, match="shot"):
        montage.spans([[0, 1], [1, 2]], 3)
    keep = montage.spans([[i, i+1] for i in range(14)], 14)
    assert keep[-1][1] == 14
    assert all(abs((b - a) % montage.BEAT) < 0.001 for a, b in keep)


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
async def test_montage_rejects_three_copies_of_one_view_and_preserves_spoken_words(tmp_path):
    src = tmp_path / "angles.mp4"
    for colors in (("red", "red", "red"), ("red", "lime", "blue")):
        sources = [opt for color in colors for opt in
                   ("-f", "lavfi", "-i", f"color={color}:s=90x160:r=30:d=3")]
        subprocess.run(["ffmpeg", "-v", "error", "-y", *sources, "-filter_complex",
                        "[0:v][1:v][2:v]concat=n=3:v=1:a=0", "-c:v", "libx264", str(src)], check=True)
        if len(set(colors)) == 1:
            with pytest.raises(ValueError, match="shot"):
                await montage.select_spans(src, [], 9)
        else:
            words = [{"start_s": t+0.1, "end_s": t+2.8} for t in (0, 3, 6)]
            keep = await montage.select_spans(src, [[0, 3], [3, 6], [6, 9]], 9, words=words)
            assert keep == [[0, 3], [3, 6], [6, 9]]
            keep = await montage.select_spans(src, [], 9)
            assert len(keep) == 3 and keep[-1][1] == 9


def _shots(*phrases):
    words = [{"text": w, "start_s": n * 0.4, "end_s": n * 0.4 + 0.38}
             for n, w in enumerate(" ".join(phrases).split())]
    spans = []
    for phrase in phrases:
        start = spans[-1][1] if spans else 0
        spans.append([start, round(start + len(phrase.split()) * 0.4, 3)])
    return reels.shots_for(spans, words)


@pytest.mark.parametrize("recording", [
    "A for Atomic Habits.", "A for Atomic Habits. B for Bad Blood.", "B for Big Magic. A for Atomic Habits.",
    "A for Atomic Habits. B for Big Magic. B for Big Magic.",
])
def test_a_partial_or_repeated_alphabet_cannot_approve_itself(recording):
    fmt = replace(formats.BY_ID["book-alphabet"],
                  approved_lines=(("first", "A for Atomic Habits."), ("middle", "B for Big Magic.")))
    shots = _shots(recording)
    moments, _, _ = format_edit.ensure_beats([], shots, fmt)
    receipt = format_edit.receipt(fmt, shots, moments)
    assert receipt["state"] == "needs_input"
    assert "B" in receipt["detail"]


def test_long_book_title_survives_real_validation_and_wraps_across_shots():
    title = "Alexander and the Terrible Horrible No Good Very Bad Day"
    fmt = replace(formats.BY_ID["book-alphabet"], approved_lines=(("first", f"A for {title}."),))
    shots = _shots("A for Alexander and the", "Terrible Horrible No Good Very Bad Day.")
    moments, _, _ = format_edit.ensure_beats([], shots, fmt)
    checked, reasons = reels.clean_moments(moments, shots, "en")
    assert [m["text"] for m in checked] == ["A: " + title], reasons
    spec = compose_plan.build({"moments": checked}, {"shots": shots, "duration": shots[-1]["out_out"]})
    assert spec["hide_cap"][0][1] >= shots[-1]["out_out"] - 0.05


@pytest.mark.asyncio
async def test_source_survives_separate_takes_and_only_a_unique_approved_image_is_used():
    fmt = replace(formats.BY_ID["sourced-reaction"], asset_mode="owned", source_credit="Studio tests")
    shots = _shots("Source. A freshly fired cup.", "Take a closer look at the shade of the rim.")
    pics = [{"id": "other", "note": "Not the source"}, {"id": "correct", "note": "Studio tests"}]

    async def malicious_writer(*_):
        return {"moments": [{"type": "insert", "picture": "other", "at": 0, "source_credit": "Oops"}]}

    result = await reels.get_moments(shots, "en", malicious_writer, pictures=pics, fmt=fmt)
    inserts = [m for m in result["moments"] if m["type"] == "insert"]
    assert [m["picture"] for m in inserts] == ["correct"]
    assert result["format_receipt"]["state"] == "applied", result
    spec = compose_plan.build({"moments": inserts}, {"shots": shots, "duration": shots[-1]["out_out"]})
    assert spec["items"][0]["windows"] == [(0.0, shots[-1]["out_out"])]
    pics[0]["note"] = "Studio tests"
    result = await reels.get_moments(shots, "en", malicious_writer, pictures=pics, fmt=fmt)
    assert not any(m["type"] == "insert" for m in result["moments"])
    assert result["format_receipt"]["state"] == "needs_input"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="ffprobe required")
def test_all_twelve_demos_have_portrait_frames_and_motion_framerates():
    folder = Path(formats.__file__).parent / "studio_demos/formats"
    files = list(folder.glob("*.mp4"))
    assert len(files) == 12
    for movie in files:
        width, height, fps = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate", "-of", "csv=p=0", str(movie)], text=True
        ).strip().split(",")
        assert int(width) * 16 == int(height) * 9 and int(width) >= 360, movie.name
        n, d = map(int, fps.split("/"))
        assert n / d >= 24


def test_book_manifest_keeps_interior_punctuation_when_asr_drops_it():
    fmt = replace(formats.BY_ID["book-alphabet"], approved_lines=(
        ("first", "A for Alexander and the Terrible, Horrible, No Good, Very Bad Day. My favorite."),
        ("middle", "B for Big Magic. I recommend it."),
    ))
    shots = _shots("A for Alexander and the terrible", "horrible no good very bad day my favorite",
                   "B for Big Magic I recommend it")
    moments, _, labels = format_edit.ensure_beats([], shots, fmt)
    assert labels == ["A: Alexander and the Terrible, Horrible, No Good, Very Bad Day", "B: Big Magic"]
    assert format_edit.receipt(fmt, shots, moments)["state"] == "applied"


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
async def test_spoken_montage_has_an_original_loop_and_no_metronome(tmp_path):
    import wave

    fmt = formats.BY_ID["beat-montage"]
    shots = _shots("Before here.", "Change now.", "After here.")
    moments, _, _ = format_edit.ensure_beats([], shots, fmt)
    extra, _ = format_edit.finishing(fmt, shots, [], moments)
    checked, reasons = reels.clean_moments([*moments, *extra], shots, "en")
    assert not reasons and all(m.get("beat_grid") == 120 for m in checked)
    assert not any(m.get("sound") == "tick" or m.get("name") == "tick" for m in checked)
    path = await montage.beat_bed(tmp_path)
    with wave.open(str(path)) as beat:
        assert beat.getnframes() == 4 * beat.getframerate()
        for _ in range(8):
            segment = beat.readframes(beat.getframerate() // 2)
            assert any(segment[:1200]) and not any(segment[-1200:])


def test_short_or_missing_source_credit_requires_another_take():
    fmt = replace(formats.BY_ID["sourced-reaction"], asset_mode="owned",
                  source_credit="A very long studio credit with a publication, a photographer and a specific date")
    shots = _shots("Source now.", "Take it.")
    moments, _, _ = format_edit.ensure_beats([], shots, fmt)
    extra, instruction = format_edit.finishing(fmt, shots, [{"id": "cleared"}], moments)
    assert not extra and "credit" in instruction
    assert format_edit.receipt(fmt, shots, moments)["state"] == "needs_input"


def test_credited_reaction_keeps_a_short_tail_through_the_last_caption():
    fmt = replace(formats.BY_ID["sourced-reaction"], asset_mode="owned", source_credit="Studio test")
    shots = _shots("Source. A fired sample.", "Take a closer look.")
    shots[-1]["out_out"] += 0.8  # phone stops after the final phrase
    beats, _, _ = format_edit.ensure_beats([], shots, fmt)
    inserts, _ = format_edit.finishing(fmt, shots, [{"id": "credited"}], beats)
    spec = compose_plan.build({"moments": inserts, "caption_gap_s": 0.75},
                              {"shots": shots, "duration": shots[-1]["out_out"]})
    assert spec["items"][0]["windows"] == [(0, shots[-1]["out_out"])]
    assert spec["captions"][-1]["t1"] == shots[-1]["out_out"]


@pytest.mark.parametrize(("slug", "speech", "phrase"), [
    ("progress-series", "Day one. Choose a cup finish.", "DAY one."),
    ("comment-test", "Test the glaze on a sample.", "TEST the glaze"),
    ("search-demo", "Try two fired test tiles.", "TRY two fired"),
    ("never-again", "Three. Choosing before I see the cup.", "THREE"),
])
def test_a_spoken_cue_keeps_its_phrase_and_does_not_swallow_the_next_chunk(slug, speech, phrase):
    shots = _shots(speech)
    beats, _, _ = format_edit.ensure_beats([], shots, formats.BY_ID[slug])
    checked, reasons = reels.clean_moments(beats, shots, "en")
    assert not reasons
    spec = compose_plan.build({"moments": checked}, {"shots": shots, "duration": shots[-1]["out_out"]})
    first = spec["items"][0]
    assert first["m"]["text"] == phrase
    assert first["t1"] <= spec["captions"][1]["t0"]
    assert not any(a <= spec["captions"][1]["t0"] < b for a, b in spec["hide_cap"])


@pytest.mark.parametrize(("slug", "speech", "remaining"), [
    ("blind-comparison", "A. The dark cup has a satin finish.", "The dark cup"),
    ("day-in-the-life", "At 8:30 am we shape the first cup.", "we shape"),
])
def test_short_label_and_time_leave_the_following_caption_visible(slug, speech, remaining):
    shots = _shots(speech)
    if slug == "day-in-the-life":
        for w in shots[0]["owords"]:
            w["s"] *= 0.7
            w["e"] *= 0.7
    moments, _, _ = format_edit.ensure_beats([], shots, formats.BY_ID[slug])
    spec = compose_plan.build({"moments": moments}, {"shots": shots, "duration": shots[-1]["out_out"]})
    cap = next(c for c in spec["captions"] if remaining in c["text"])
    active = [it for it in spec["items"] if it["t0"] <= cap["t0"] < it["t1"]]
    assert not active or any(remaining in item["m"]["text"] for item in active)
