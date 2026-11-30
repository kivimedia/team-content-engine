"""Decode every production opening from an MP4 made with synthetic footage."""

import math
import shutil
import subprocess

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat

from tce.hooks import catalog, edit_open
from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer

SIZE = (180, 320)
WORDS = [
    {"text": text, "s": 0.15 + 0.22 * i, "e": 0.35 + 0.22 * i}
    for i, text in enumerate("Eighty percent of our guests return for this result".split())
]
SHOTS = [
    {
        "pick": 0,
        "out_in": 0.0,
        "out_out": 3.7,
        "text": " ".join(w["text"] for w in WORDS),
        "owords": WORDS,
    },
    {
        "pick": 1,
        "out_in": 3.7,
        "out_out": 7.2,
        "text": "It worked",
        "owords": [{"text": "worked", "s": 4.2, "e": 4.7}],
    },
]
INPUTS = {
    "result_s": 4.0,
    "a_s": 1.0,
    "b_s": 4.6,
    "winner": "B",
    "action_s": 0.0,
    "original_action_audio": True,
    "mistake_s": 0.2,
    "correction_s": 4.5,
    "challenge_start_s": 0.0,
    "challenge_end_s": 2.3,
    "comment": "How did you fix the queue?",
}


def frame_at(t):
    w, h = SIZE
    frame = Image.new("RGB", SIZE, (25 + int(t * 35) % 140, 44, 110))
    d = ImageDraw.Draw(frame)
    for x in range(-20, w + 20, 20):
        d.rectangle(
            (x + int(t * 6) % 10, 0, x + int(t * 6) % 10 + 9, h),
            fill=(41, 59 + int(t * 23) % 133, 162),
        )
    d.ellipse((w * 0.32, h * 0.24, w * 0.70, h * 0.50), fill="#d3a27e")
    d.rectangle((w * 0.33, h * 0.52, w * 0.69, h * 0.91), fill="#176a65")
    d.ellipse((int(t * 37) % w - 7, h * 0.60, int(t * 37) % w + 6, h * 0.65), fill="yellow")
    return frame


def mask_at(t):
    mask = Image.new("L", SIZE)
    d = ImageDraw.Draw(mask)
    d.ellipse((58, 77, 126, 160), fill=255)
    d.rectangle((59, 166, 124, 291), fill=255)
    return mask


@pytest.mark.parametrize("question", [
    "How do you make it spin?",
    "What would you change about each fold if the pinwheel stops turning after "
    "you move the pin, and how do you check that all four corners still turn together?",
])
def test_viewer_question_preserves_the_whole_shot_and_both_eyes(question):
    shot = Image.new("RGB", SIZE, "#448169")
    drawing = ImageDraw.Draw(shot)
    markers = [(12, 12, "#f58f33"), (167, 12, "#68179c"), (12, 307, "#ac3e10"),
               (167, 307, "#ec4499"), (74, 80, "#11ffcc"), (104, 80, "#ff11cc")]
    for x, y, color in markers:
        drawing.rectangle((x - 4, y - 4, x + 4, y + 4), fill=color)
    recipe = edit_open.recipe(catalog.BY_ID["comment-answer"], SHOTS, inputs={"comment": question})
    renderer = OpeningRenderer(recipe, SIZE, lambda _: shot, None, {})
    result = renderer.draw(shot, 0.5).convert("RGB")
    colors = {color for _, color in result.getcolors(maxcolors=SIZE[0] * SIZE[1])}
    for _, _, color in markers:
        expected = bytes.fromhex(color[1:])
        assert any(max(abs(a - b) for a, b in zip(expected, pixel)) <= 5 for pixel in colors), color
    assert renderer.receipt()["state"] == "applied"
    assert renderer.draw(shot, recipe["end_s"]).convert("RGB").tobytes() == shot.tobytes()


def test_blind_comparison_keeps_both_edges_in_each_encoded_panel(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    shot = Image.new("RGB", SIZE, "#1f3655")
    pen = ImageDraw.Draw(shot)
    # A screenshot or subtitled frame can carry its only evidence at either edge.
    pen.rectangle((1, 130, 19, 199), fill="#00ee00")
    pen.rectangle((160, 130, 178, 199), fill="#ff00ff")
    config = edit_open.recipe(catalog.BY_ID["blind-ab"], SHOTS, inputs=INPUTS)
    renderer = OpeningRenderer(config, SIZE, lambda _: shot, None, {})
    pair = renderer.draw(shot, .5).convert("RGB")
    reveal = renderer.draw(shot, 2.1).convert("RGB")
    encoded = tmp_path / "compare.mp4"
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", "180x320", "-r", "1", "-i", "-", "-c:v", "libx264",
         "-threads", "1", "-pix_fmt", "yuv420p", str(encoded)],
        input=pair.tobytes() + reveal.tobytes(), check=True, timeout=30,
    )
    raw = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(encoded), "-threads", "1",
                                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], timeout=30)
    length = math.prod(SIZE) * 3
    decoded_pair = Image.frombytes("RGB", SIZE, raw[:length])
    decoded_reveal = Image.frombytes("RGB", SIZE, raw[length:])
    for panel in (decoded_pair.crop((0, 0, 90, 320)), decoded_pair.crop((90, 0, 180, 320)), decoded_reveal):
        colors = {rgb for _, rgb in panel.getcolors(maxcolors=math.prod(panel.size))}
        assert any(g > 140 and r < 60 and b < 60 for r, g, b in colors), "left edge missing"
        assert any(r > 150 and b > 150 and g < 75 for r, g, b in colors), "right edge missing"


def test_word_behind_keeps_the_word_readable_on_a_closeup():
    from tce.production.creatorz.engine.creatorz_reel.opening import _text

    frame = Image.new("RGBA", SIZE, "#224433")
    mask = Image.new("L", SIZE)
    ImageDraw.Draw(mask).ellipse((30, 4, 151, 180), fill=255)
    plan = dict(edit_open.recipe(catalog.BY_ID["word-behind"], SHOTS), keyword="flight")
    renderer = OpeningRenderer(plan, SIZE, lambda _: frame, lambda _: mask, {}, "#ffff00")
    layout = renderer.draw(frame, 0.6).convert("RGB")
    reference = frame.copy()
    _text(reference, "FLIGHT", (SIZE[0] / 2, SIZE[1] / 2), SIZE[0] * 0.175, "#ffff00", stroke=3)
    def yellow(image):
        return sum(n for n, (r, g, b) in image.convert("RGB").getcolors(SIZE[0] * SIZE[1])
                   if r > 170 and g > 170 and b < 90)
    assert yellow(layout) >= yellow(reference) * 0.65
    assert ImageChops.difference(layout, frame.convert("RGB")).getbbox() is not None
    if renderer.word_headroom:
        from PIL import ImageOps
        space = round(SIZE[1] * 0.115)
        image = ImageOps.contain(frame, (SIZE[0], SIZE[1] - space))
        pos = ((SIZE[0] - image.width) // 2, space)
        framed_mask = Image.new("L", SIZE)
        framed_mask.paste(mask.resize(image.size), pos)
        mask = framed_mask
    # Isolated foreground pixels may never acquire the yellow title.
    protected = Image.composite(layout, Image.new("RGB", SIZE), mask.point(lambda p: 255 if p > 248 else 0))
    assert yellow(protected) == 0


@pytest.mark.parametrize("hook", catalog.HOOKS, ids=lambda h: h.id)
def test_opening_survives_mp4_encode_and_decode(hook, tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    config = edit_open.recipe(hook, SHOTS, [{"id": "proof"}], INPUTS)
    assert config["state"] == "ready", config
    picture = Image.new("RGB", (170, 90), "#c33629")
    compositor = OpeningRenderer(config, SIZE, frame_at, mask_at, {"proof": picture})
    frames = [compositor.draw(frame_at(i / 10), i / 10).convert("RGB") for i in range(26)]
    assert compositor.receipt()["state"] == "applied" and compositor.receipt()["frames"] > 0
    target = tmp_path / (hook.id + ".mp4")
    cmd = [
        ffmpeg,
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "180x320",
        "-r",
        "10",
        "-i",
        "-",
        "-threads",
        "1",
        "-c:v",
        "libx264",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(target),
    ]
    subprocess.run(
        cmd,
        input=b"".join(f.tobytes() for f in frames),
        check=True,
        capture_output=True,
        timeout=30,
    )
    data = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(target),
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout
    size = math.prod(SIZE) * 3
    assert len(data) == size * len(frames)
    deltas = []
    for i, frame in enumerate(frames):
        decoded = Image.frombytes("RGB", SIZE, data[i * size : (i + 1) * size])
        expected = ImageStat.Stat(ImageChops.difference(decoded, frame)).mean
        assert sum(expected) / 3 < 12
        baseline = ImageStat.Stat(ImageChops.difference(frame_at(i / 10), decoded)).mean
        deltas.append(sum(baseline) / 3)
    assert max(deltas) > 4, (hook.id, max(deltas))


def test_missing_assets_and_mask_are_actionable():
    missing = edit_open.recipe(catalog.BY_ID["proof-pop"], SHOTS, [])
    assert missing["state"] == "needs_input" and "picture" in missing["reason"]
    amb = edit_open.recipe(catalog.BY_ID["proof-pop"], SHOTS, [{"id": "a"}, {"id": "b"}])
    assert amb["state"] == "needs_input"
    selected = edit_open.recipe(
        catalog.BY_ID["proof-pop"], SHOTS, [{"id": "a"}, {"id": "b"}], {"proof_picture": "b"}
    )
    assert selected["picture"] == "b"
    config = edit_open.recipe(catalog.BY_ID["word-behind"], SHOTS)
    compositor = OpeningRenderer(config, SIZE, frame_at, lambda t: None, {})
    compositor.draw(frame_at(0.2), 0.2)
    assert compositor.receipt()["state"] == "needs_input"


def test_silent_montage_export_keeps_music_and_draws_the_selected_hook(tmp_path):
    import asyncio
    import json
    from tce.hooks import montage
    from tce.production.creatorz import reels
    from tce.production.creatorz.engine.creatorz_reel.opening import overlay_encoded

    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg and ffprobe are required")
    src, out = tmp_path / "camera.mp4", tmp_path / "cut.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=180x320:rate=30",
            "-t",
            "6",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            str(src),
        ],
        check=True,
        capture_output=True,
    )
    keep = montage.spans([], 6)
    asyncio.run(montage.render(src, out, keep))

    def read_audio():
        return subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(out),
                "-map",
                "0:a:0",
                "-c:a",
                "copy",
                "-f",
                "adts",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout

    def frame():
        return subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                "0.7",
                "-i",
                str(out),
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout

    audio, before = read_audio(), frame()
    selection = edit_open.recipe(
        catalog.BY_ID["comment-answer"],
        reels.shots_for(keep, []),
        [],
        {"comment": "Why this setup?"},
    )
    receipt = overlay_encoded(out, SIZE, selection, {})
    assert receipt["state"] == "applied" and receipt["frames"] > 0
    assert audio and audio == read_audio()
    decoded = Image.frombytes("RGB", SIZE, frame())
    before_img = Image.frombytes("RGB", SIZE, before)
    assert sum(ImageStat.Stat(ImageChops.difference(decoded, before_img)).mean) > 10
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(out)],
        capture_output=True,
        check=True,
    )
    assert {s["codec_name"] for s in json.loads(probe.stdout)["streams"]} == {"h264", "aac"}


@pytest.mark.parametrize("audio", [False, True])
def test_edit_original_footage_keeps_optional_source_audio(tmp_path, audio):
    import asyncio
    from tce.hooks import original_footage

    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg and ffprobe are required")
    source, out = tmp_path / "source.mp4", tmp_path / "edit.mp4"
    inputs = ["-f", "lavfi", "-i", "sine=frequency=230"] if audio else []
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=180x320:rate=30",
            *inputs,
            "-t",
            "2",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            str(source),
        ],
        capture_output=True,
        check=True,
    )
    asyncio.run(original_footage.render(source, out, [[0.1, 0.7], [1.0, 1.8]], audio))
    codecs = (
        subprocess.check_output(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(out),
            ]
        )
        .decode()
        .split()
    )
    assert "video" in codecs and ("audio" in codecs) == audio


def test_separate_foreground_worker_handles_missing_interpreter(tmp_path, monkeypatch):
    from tce.production.creatorz.engine.creatorz_reel.foreground import ForegroundMasks
    from tce.settings import settings

    monkeypatch.setattr(settings, "production_creatorz_python", str(tmp_path / "missing-python"))
    with ForegroundMasks() as masks:
        assert masks.read(frame_at(0.4)) is None


def test_foreground_with_configured_renderer_on_real_subject(monkeypatch):
    import os
    from tce.production.creatorz.engine.creatorz_reel.foreground import ForegroundMasks
    from tce.settings import settings

    worker = os.environ.get("TCE_TEST_STUDIO_MASK_WORKER")
    if not worker:
        pytest.skip("Enable on a renderer with a locally installed human segmentation model.")
    monkeypatch.setattr(settings, "production_creatorz_python", worker)
    path = catalog.BY_ID["punch-in"].preview
    command = [
        shutil.which("ffmpeg"),
        "-v",
        "error",
        "-ss",
        "1.0",
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        "scale=180:320",
        "-pix_fmt",
        "rgb24",
        "-threads",
        "1",
        "-f",
        "rawvideo",
        "-",
    ]
    frame = Image.frombytes("RGB", SIZE, subprocess.check_output(command))
    with ForegroundMasks() as worker_masks:
        for _ in range(2):
            m = worker_masks.read(frame)
            assert m is not None and min(m.getextrema()) < 10 and max(m.getextrema()) > 245
            bins = m.histogram()
            assert 0.01 < sum(bins[130:]) / sum(bins) < 0.99


def test_proof_and_person_share_the_encoded_frame():
    config = edit_open.recipe(catalog.BY_ID["proof-pop"], SHOTS, [{"id": "proof"}])
    r = OpeningRenderer(config, SIZE, frame_at, mask_at, {"proof": Image.new("RGB", SIZE, "red")})
    image = r.draw(frame_at(0.8), 0.8).convert("RGB")
    assert image.getpixel((90, 235)) == (255, 0, 0)
    assert image.getpixel((90, 75)) != (255, 0, 0)
