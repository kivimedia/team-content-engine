"""Exercise the actual guided edit, including streaming camera files without duration metadata."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tce.hooks import story_boards as boards, story_edit as editor
from tce.hooks.story_catalog import formats


def _fmt(name):
    return next(fmt for fmt in formats() if fmt["id"] == name)


def _clips(fmt, path=Path("camera.webm")):
    return {s["id"]: editor.Clip(path, 0, 1.0, True) for s in fmt["steps"] if s["kind"] != "action"}


def test_every_camera_step_has_a_place_in_the_final_story():
    for fmt in formats():
        clips = _clips(fmt)
        scenes = editor._timeline(fmt, clips)
        assert [s.line for s in scenes if s.mode == "line"] == list(range(len(fmt["lines"])))
        graph = editor._graph(fmt["id"], clips, scenes)
        for n, (key, clip) in enumerate(clips.items()):
            assert f"[{n}:" in graph, (fmt["id"], key)
        for i, line in enumerate(fmt["lines"]):
            b = boards.draw(fmt, i, 0.8, line)
            assert b.size == boards.SIZE
        assert all(s.frames > 0 for s in scenes)


def test_roles_record_in_blocks_but_cut_in_dialogue_order():
    fmt = _fmt("two-role-sale")
    clips = _clips(fmt)
    scenes = editor._timeline(fmt, clips)
    assert list(clips).index("line-3") < list(clips).index("line-2")
    assert [part.voice for part in scenes] == ["line-1", "line-2", "line-3", "line-4", ""]
    assert scenes[-1].views == ("reaction",)
    trio = _fmt("three-roles")
    roles = editor._timeline(trio, _clips(trio))
    assert [s.active for s in roles] == [1, 0, 1, 2]
    assert all(s.voice == s.views[s.active] for s in roles)
    assert all(len(s.views) == 3 for s in roles)


def test_doorway_captions_narration_then_holds_clear_view():
    fmt = _fmt("doorway")
    clips = _clips(fmt)
    reveal = editor._timeline(fmt, clips)[-1]
    assert reveal.voice == "line-4"
    assert reveal.seconds - clips[reveal.voice].duration >= 0.8
    for fraction, phrase in boards.caption_pages(fmt["lines"][reveal.line]):
        frame = boards.draw(fmt, reveal.line, fraction, phrase)
        bounds = frame.getbbox()
        assert bounds and bounds[1] > frame.height // 2, phrase
    assert boards.draw(fmt, reveal.line, 1.0, "").getbbox() is None


def test_guess_a_b_hold_gives_neither_option_away():
    fmt = _fmt("guess-a-b")
    speaking = boards.draw(fmt, 2, 0.5, "B.")
    hold = boards.draw(fmt, 2, 1.0, "")
    reveal = boards.draw(fmt, 3, 0, "I choose B.")
    # Check the fill of both headers and answers, away from the glyphs.
    for y in (198, 288):
        left, right = (85, y), (565, y)
        assert speaking.getpixel(left) != speaking.getpixel(right)
        assert hold.getpixel(left) == hold.getpixel(right) == speaking.getpixel(left)
        assert reveal.getpixel(right) == speaking.getpixel(right)
    assert hold.getpixel((700, 337))[3] == 0
    assert reveal.getpixel((700, 337))[3] > 0


def test_actual_sound_before_every_answer_and_no_music():
    fmt = _fmt("guess-by-sound")
    scenes = editor._timeline(fmt, _clips(fmt))
    for n in range(1, 4):
        question, answer = scenes[n * 2 - 1 : n * 2 + 1]
        assert question.mode == "sound" and question.voice == f"shot-{n}"
        assert not question.views and answer.views == (question.voice,)
        assert answer.voice == f"line-{n + 1}"
        mask = boards.draw(fmt, n, 0.5, fmt["lines"][n], mode="sound")
        assert mask.getextrema()[3] == (255, 255)


def test_list_rejects_missing_and_repeated_script_items_before_encode():
    lines = _fmt("numbered-list")["lines"]
    labels = boards.checklist(lines)
    assert len(labels) == 25
    with pytest.raises(ValueError, match="five"):
        boards.checklist([*lines[:-1], "Only, four, items, left."])
    with pytest.raises(ValueError, match="repeats"):
        boards.checklist([*lines[:-1], lines[1]])


def test_malformed_or_missing_take_keeps_previous_export(tmp_path):
    target = tmp_path / "finished.mp4"
    target.write_bytes(b"prior")
    with pytest.raises(ValueError, match="Finish"):
        editor.render_story(_fmt("handshake"), {}, target, lambda *_: None)
    assert target.read_bytes() == b"prior"


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg required"
)
def test_streaming_capture_to_real_portrait_video(tmp_path, monkeypatch):
    monkeypatch.setattr(editor, "SIZE", (180, 320))
    fmt = _fmt("two-role-sale")
    takes = {}
    for n, key in enumerate(("line-1", "line-2", "line-3", "line-4", "reaction")):
        path = tmp_path / f"{key}.webm"
        color = ["red", "green", "blue", "yellow", "white"][n]
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color={color}:size=90x160:r=30:d=0.6",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={440 + n * 100}:duration=0.6",
                "-c:v",
                "libvpx",
                "-c:a",
                "libopus",
                "-f",
                "webm",
                "-live",
                "1",
                str(path),
            ],
            check=True,
        )
        takes[key] = path
    out = tmp_path / "my story.mp4"
    log = []
    warnings = editor.render_story(fmt, takes, out, lambda n, text: log.append(n))
    assert log == sorted(log) and log[-1] >= 95
    assert warnings and out.stat().st_size > 1000
    pixels = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(out),
            "-vf",
            "fps=30,crop=4:4:80:160,scale=1:1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-an",
            "-",
        ]
    )

    def lit(i):
        return tuple(x > 90 for x in pixels[i * 3 : i * 3 + 3])

    # Use the center of each take, outside both graphics bands.
    assert [lit(n) for n in [8, 26, 44, 62, 80]] == [
        (1, 0, 0),
        (0, 1, 0),
        (0, 0, 1),
        (1, 1, 0),
        (1, 1, 1),
    ]
    assert not list(tmp_path.glob(".story-*"))


def test_custom_speech_replaces_example_role_and_prop_text(monkeypatch):
    labels = []

    def capture(self, x, y, w, h, text, *args, **kwargs):
        labels.append(text)

    monkeypatch.setattr(boards.Board, "card", capture)
    for key in [
        "two-role-sale",
        "three-roles",
        "guess-by-sound",
        "tournament",
        "grade-and-defend",
        "show-the-kit",
        "mystery-pockets",
        "three-tests",
        "parallel-race",
        "good-better-best",
        "missing-letters",
        "imaginary-brief",
    ]:
        fmt = _fmt(key)
        fmt["lines"] = ["Tell me what this package includes."] * len(fmt["lines"])
        for i in range(len(fmt["lines"])):
            boards.draw(fmt, i, 0.9)
    assert "Expert" in labels and "Buyer" in labels
    assert not {
        "DJ",
        "Seller",
        "Host",
        "Playlist",
        "Stand + lamp",
        "Grinder",
        "Steam",
        "Cup",
        "Sliders",
        "Cookie",
        "First photo",
        "CROISSANT",
        "Window menu",
        "Counter",
        "Backdrop",
        "Host’s emergency kit",
        "Search",
        "Scan",
    }.intersection(labels)
