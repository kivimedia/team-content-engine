"""Frame, marker and sound regressions using generated, non-customer inputs."""

from PIL import Image, ImageChops, ImageDraw
import pytest

from tce.hooks.catalog import BY_ID
from tce.hooks import edit_open
from tce.production.creatorz.engine.creatorz_reel import opening, replay

SIZE = (270, 480)
BASE = Image.new("RGBA", SIZE, "#345168")
PICTURES = [{"id": "photo"}]


def recipe(hid, line="Now count the COUNT!", starts=(0, 0.4, 0.8, 3.75), **inputs):
    words = [{"text": text, "s": s, "e": s + 0.23} for text, s in zip(line.split(), starts)]
    shots = [{"out_in": 0, "out_out": 8, "owords": words, "text": line}]
    return edit_open.recipe(BY_ID[hid], shots, PICTURES, inputs)


def mask(t):
    result = Image.new("L", SIZE)
    ImageDraw.Draw(result).rectangle((80, 55, 180, 375), fill=255)
    return result


def render(plan, read=lambda t: BASE):
    return opening.OpeningRenderer(plan, SIZE, read, mask, {"photo": Image.new("RGB", SIZE, "red")})


@pytest.mark.parametrize("hid", ["punch-in", "freeze-stamp", "bw-to-color", "background-jump"])
def test_late_occurrence_retimed_against_each_take(hid):
    for time in (3.75, 2.62):
        p = recipe(hid, starts=(0, 0.4, 0.8, time), keyword="count", keyword_occurrence=2)
        assert p["state"] == "ready"
        assert p["cue_s"] == time and p["end_s"] >= time + 0.75
    assert recipe(hid, keyword="count", keyword_occurrence=3)["state"] == "needs_input"
    assert recipe(hid, keyword="count")["state"] == "needs_input"
    assert recipe(hid, keyword="typo")["state"] == "needs_input"


def test_freeze_holds_once_then_returns_to_moving_frame_with_no_large_jump():
    seen = []

    def read(t):
        seen.append(t)
        return Image.new("RGBA", SIZE, (int(t * 40), 10, 100, 255))

    p = recipe("freeze-stamp", keyword="count", keyword_occurrence=2)
    renderer = render(p, read)
    values = []
    for i in range(31):
        t = 3.75 + i / 30
        values.append(renderer.draw(Image.new("RGB", SIZE, (int(t * 40), 10, 100)), t).getpixel((1, 1))[0])
    assert seen and seen[0] == 3.75
    assert len(set(values[:6])) == 1 and values[-1] == 190
    assert max(b - a for a, b in zip(values, values[1:])) <= 4


def test_comparison_preserves_edges_rejects_duplicate_and_reveals_full_after():
    p = recipe("split-screen", before_s=0, after_s=5)
    bad = render(p)
    bad.draw(BASE, 0.3)
    assert bad.receipt()["state"] == "needs_input"
    before, after = BASE.copy(), BASE.copy()
    ImageDraw.Draw(before).rectangle((0, 160, 15, 260), fill="lime")
    ImageDraw.Draw(after).rectangle((254, 160, 269, 260), fill="magenta")
    good = render(p, lambda t: before if t < 2 else after)
    pair = good.draw(BASE, 0.5)
    assert good.receipt()["state"] == "applied"
    def colors(box):
        return {pixel for _, pixel in pair.crop(box).getcolors(SIZE[0] * SIZE[1])}

    assert (0, 255, 0, 255) in colors((0, 0, 135, 480))
    assert (255, 0, 255, 255) in colors((135, 0, 270, 480))
    assert good.draw(BASE, 2.5).getpixel((261, 200)) == after.getpixel((261, 200))


def test_words_use_one_font_and_low_anchor_even_for_wide_words(monkeypatch):
    p = recipe("word-by-word", "Do absolutely extraordinary things", (0, 0.25, 0.5, 0.75))
    sizes, anchors = set(), set()
    original = ImageDraw.ImageDraw.text

    def inspect(self, xy, text, *args, **kwargs):
        sizes.add(kwargs["font"].size)
        anchors.add(round(xy[1]))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", inspect)
    r = render(p)
    for t in (0.12, 0.33, 0.62, 0.9):
        r.draw(BASE, t)
    assert len(sizes) == len(anchors) == 1 and 0.68 < anchors.pop() / SIZE[1] < 0.78


def test_number_keeps_selected_currency_and_stays_clear_of_face_and_controls():
    p = recipe("big-number", "Only $42 or $12,345", (0, 0.25, 0.5, 0.75), number="$12,345")
    assert p["number"] == "$12,345" and p["cue_s"] == 0.75
    result = render(p).draw(BASE, 1.1)
    left, top, right, bottom = ImageChops.difference(result.convert("RGB"), BASE.convert("RGB")).getbbox()
    assert 0 < left < right < SIZE[0]
    assert SIZE[1] * 0.6 < top < bottom < SIZE[1] * 0.81


def test_background_eases_both_edges_without_ghosting_foreground():
    p = recipe("background-jump", keyword="count", keyword_occurrence=1)
    r = render(p)
    values = []
    for t in (0.1, 0.45, 1.25, p["end_s"] - 0.05, p["end_s"]):
        frame = r.draw(BASE, t)
        assert frame.getpixel((120, 100)) == BASE.getpixel((120, 100))
        values.append(frame.getpixel((4, 10))[0])
    assert values[0] < values[1] < values[2] > values[3] > values[4] == values[0]


def test_outline_title_removes_only_matching_spoken_prefix():
    p = recipe("outline-behind-title", "The answer is yes")
    r = render(p)
    frame = r.draw(BASE, 0.62)
    assert frame.crop((0, 300, 270, 440)).tobytes() == BASE.crop((0, 300, 270, 440)).tobytes()
    cues = [{"text": "The answer is", "t0": 0.0, "t1": 1.25},
            {"text": "the answer", "t0": 1.3, "t1": 2.3}]
    kept = opening.title_captions(p, cues)
    assert kept == [{"text": "is", "t0": 0.8, "t1": 1.25}, cues[1]]
    assert opening.title_captions(dict(p, title="New story"), cues) == cues


def test_rewind_is_bounded_and_lands_once_on_setup_then_keeps_the_whole_first_step():
    p = recipe("payoff-rewind", setup_s=0.25, result_s=7.91)
    assert p["state"] == "ready" and p["setup_s"] == 0.25
    assert recipe("payoff-rewind", setup_s=4, result_s=4)["state"] == "needs_input"
    seen = []
    r = render(p, lambda t: seen.append(t) or BASE)
    for i in range(36):
        r.draw(BASE, i / 30)
    assert max(seen) < 8 and min(seen) >= 0.25
    assert seen[-1] < 0.5 and seen[-1] < seen[-3] < seen[-5]
    assert replay.captions(p, replay.output_duration(p), [(0.25, 0.8, "First")]) == [(1.2, 1.75, "First")]
    assert replay.source_time(p, 1.2) == pytest.approx(0.25)
    assert replay.source_time(p, replay.output_duration(p) - 0.05) == pytest.approx(7.95)


@pytest.mark.parametrize("correction", [1, 3.1, 5.9])
def test_replay_captions_match_audible_deliveries_only(correction):
    p = recipe("mistake-replay", "", mistake_s=0.15, correction_s=correction)
    cues = [(0.16, 0.42, "Oops"), (correction + 0.09, correction + 0.34, "Right"),
            (correction + 0.55, correction + 0.77, "Right"), (7.5, 7.9, "End")]
    assert [line for _, _, line in replay.captions(p, replay.output_duration(p), cues)] == [
        "Oops", "Oops", "Right", "Right", "End",
    ]
    assert replay.source_time(p, 0.83) is None


@pytest.mark.parametrize("deadline", [1.4, 6.7])
def test_clock_names_the_real_task_shows_zero_then_gets_out_of_the_way(deadline, monkeypatch):
    p = recipe("beat-the-clock", challenge_start_s=0, challenge_end_s=deadline, target="Tie a knot")
    assert p["end_s"] > deadline and p["target"] == "Tie a knot"
    labels = []
    monkeypatch.setattr(opening, "_text", lambda frame, text, *a, **kw: labels.append(text))
    r = render(p)
    r.draw(BASE, 0.1)
    assert "Tie a knot" in labels
    labels.clear()
    result = r.draw(BASE, deadline)
    assert any(str(x).startswith("0") for x in labels)
    assert result.getpixel((135, 240)) == BASE.getpixel((135, 240))
    assert r.draw(BASE, p["end_s"]).tobytes() == BASE.tobytes()

def test_clock_suggests_duration_from_speech_and_never_changes_an_explicit_deadline():
    words = "Can I tie a knot in just seven seconds?"
    times = [i * 0.3 for i in range(9)]
    p = recipe("beat-the-clock", words, times)
    assert p["challenge_end_s"] == 7 and p["target"] == "Tie a knot"
    bad = recipe("beat-the-clock", words, times, challenge_end_s=30)
    assert bad["state"] == "needs_input" and bad["clock_suggestion"]["challenge_end_s"] == 7
    assert recipe("beat-the-clock", words, times, challenge_end_s=8)["state"] == "ready"


def test_rewind_accepts_a_result_filmed_first_and_a_later_setup():
    p = recipe("payoff-rewind", setup_s=1.85, result_s=0.6)
    assert p["state"] == "ready"
    assert replay.source_time(p, 1.2) == pytest.approx(1.85)


def test_big_number_preserves_spoken_unit_and_every_adjacent_caption():
    from tce.production.creatorz.engine.creatorz_reel import compose_plan

    line = "Give it thirty days to build the habit"
    p = recipe("big-number", line, [i * 0.33 for i in range(8)])
    assert p["number"] == "30" and p["number_label"] == "30 days"
    shots = [{"out_in": 0, "out_out": 3, "owords": p["words"]}]
    caps = compose_plan.captions(opening.number_caption_shots(p, shots), gap_s=0.25)
    assert " ".join(c["text"] for c in caps) == "Give it to build the habit"
    assert caps[0]["t1"] <= p["cue_s"] and caps[1]["t0"] == pytest.approx(1.32)
    assert p["words"][3]["text"] == "days"


def test_chosen_second_number_keeps_other_spoken_figure_and_following_noun():
    from tce.production.creatorz.engine.creatorz_reel import compose_plan

    p = recipe("big-number", "Spend $300 for 50 gifts", [0, 0.2, 0.4, 0.7, 1.1], number="50")
    assert p["number_label"] == "50"
    shots = [{"out_in": 0, "out_out": 2, "owords": p["words"]}]
    caps = compose_plan.captions(opening.number_caption_shots(p, shots), gap_s=0.25)
    assert " ".join(c["text"] for c in caps) == "Spend $300 for gifts"



def test_late_number_sound_and_audition_follow_selected_figure():
    from tce.production import studio_preview

    p = recipe("big-number", "Spend $300 for 50 gifts", [0, 0.2, 0.4, 3.7, 3.9], number="50")
    assert studio_preview._opening_audio(BY_ID["big-number"], p, [], 5) == [
        (3.7, "flash", -8), (3.7, "ding", -5),
    ]
    assert studio_preview._audition_windows(p, 8)[0][1] >= 4.9


def test_clock_visibly_reaches_zero_on_last_sample_and_previews_a_long_ending(monkeypatch):
    from tce.production import studio_preview

    p = recipe("beat-the-clock", challenge_start_s=0, challenge_end_s=8, target="Wrap it")
    labels = []
    monkeypatch.setattr(opening, "_text", lambda frame, text, *a, **kw: labels.append(text))
    r = render(p)
    r.draw(BASE, 7.8)
    assert "0 s" not in labels
    r.draw(BASE, 8 - 1/30)
    assert "0 s" in labels
    long = dict(p, challenge_end_s=45, end_s=45.75, duration=50)
    windows = studio_preview._audition_windows(long, 50)
    assert windows[0][0] == 0 and windows[-1][0] < 45 < windows[-1][1]
    ranges = studio_preview._audition_ranges([[2, 40], [60, 72]], windows)
    assert ranges[0] == (2, 5) and ranges[1][0] < 67 < ranges[1][1]


def test_silent_title_understands_an_explicit_word_but_never_invents_one():
    assert "word-behind" in edit_open.SPEECH_OPTIONAL
    assert recipe("word-behind", "", title="STYLE")["state"] == "ready"
    assert recipe("word-behind", "")["state"] == "needs_input"


def test_replay_never_groups_mistake_and_correction_in_one_subtitle():
    from tce.production.creatorz.engine.creatorz_reel import compose_plan

    p = recipe("mistake-replay", "This knot slips Now tighten here",
               [0, 0.25, 0.5, 0.75, 1.0, 1.25], mistake_s=0, correction_s=0.75)
    shots = [{"out_in": 0, "out_out": 2, "owords": p["words"]}]
    caps = compose_plan.captions(replay.split_shots(p, shots), gap_s=0.25)
    result = replay.captions(p, replay.output_duration(p), [(x["t0"], x["t1"], x["text"]) for x in caps])
    text = " ".join(line for _, _, line in result)
    assert text == "This knot slips This knot slips Now tighten here"
    assert not any(a < replay.hold_end(p) and b > replay.mistake_end(p) for a, b, _ in result)


def test_replay_measurement_follows_final_voice_and_actual_duration():
    from tce.production.creatorz.engine.creatorz_reel import measure

    p = recipe("mistake-replay", "", mistake_s=0.15, correction_s=4.75)
    emitted = replay.output_duration(p)
    events = {"duration": emitted, "studio_opening": {"state": "applied", "id": p["id"]}}
    duration, voice = measure.voice_timeline(p, events, 8)
    assert duration == emitted and duration != 8
    assert "atrim=start=4.75000000" in voice
    assert measure.voice_timeline(p, {}, 8) == (8, "")


def test_automatic_freeze_uses_a_settled_frame_inside_the_spoken_word():
    auto = recipe("freeze-stamp", "Balance the light", (0.1, 0.35, 0.65))
    explicit = recipe("freeze-stamp", "Balance the light", (0.1, 0.35, 0.65), keyword="balance")
    assert 0.1 < auto["cue_s"] < auto["words"][0]["e"]
    assert auto["cue_s"] - 0.1 <= 0.181
    assert explicit["cue_s"] == 0.1


@pytest.mark.parametrize("marker", [0.55, 1.0])
def test_replay_reanchors_mid_word_and_pause_without_repeating_the_explanation(marker):
    from tce.production.creatorz.engine.creatorz_reel import compose_plan

    # A short spoken reaction, a pause, the cause, then the actual fix.
    # Old cuts left two saved markers inside the pause and a later word.
    text = "Ah! The lid leaks. Instead, close it slowly."
    words = [
        {"text": word, "s": start, "e": end}
        for word, (start, end) in zip(text.split(), [
            (0.21, 0.86), (1.5, 1.75), (1.75, 2), (2, 2.7),
            (4, 4.35), (4.7, 4.9), (4.9, 5.4), (5.4, 6),
        ])
    ]
    shots = [{"out_in": 0, "out_out": 7, "owords": words, "text": text}]
    p = edit_open.recipe(BY_ID["mistake-replay"], shots, inputs={"mistake_s": marker, "correction_s": 5})
    assert p["mistake_s"] == 0
    assert 1 <= p["mistake_length"] <= 1.10
    assert 1.3 <= p["correction_s"] <= 1.4
    caps = compose_plan.captions(replay.split_shots(p, shots), gap_s=0.25)
    mapped = replay.captions(p, replay.output_duration(p), [(c["t0"], c["t1"], c["text"]) for c in caps])
    assert " ".join(t for _, _, t in mapped) == "Ah! " + text
    assert replay.source_time(p, replay.prefix_end(p)) == p["correction_s"]


def test_mux_keeps_terminal_countdown_frames_and_recorded_tail(tmp_path):
    """A 79-frame H.264 overlay and 126398 samples used to lose two frames at AAC mux."""
    import json
    import shutil
    import subprocess
    from tce.production.creatorz.engine.creatorz_reel import mix

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and ffprobe required")

    def run(*args):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", *map(str, args)])

    overlay = tmp_path / "overlay.mp4"
    voice = tmp_path / "mix.wav"
    final = tmp_path / "final.mp4"
    run("-f", "lavfi", "-i", "testsrc2=size=96x160:rate=30",
        "-vf", "drawbox=0:0:96:50:color=white:t=fill:enable='gte(n,77)'",
        "-frames:v", 79, "-c:v", "libx264", "-threads", 1, "-pix_fmt", "yuv420p", overlay)
    run("-f", "lavfi", "-i", "sine=frequency=410:sample_rate=48000",
        "-af", "atrim=end_sample=126398", "-c:a", "pcm_s16le", voice)
    subprocess.run(mix.final_cmd(str(overlay), str(voice), str(final)), check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)

    def raw(file):
        return run("-i", file, "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "-threads", 1, "-")

    before, after = raw(overlay), raw(final)
    assert len(after) == len(before) == 79 * 96 * 160 * 3
    assert before == after
    streams = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(final)
    ]))["streams"]
    assert {s["codec_type"] for s in streams} == {"audio", "video"}
    assert all(abs(float(s["duration"]) - 79/30) < 0.003 for s in streams)
