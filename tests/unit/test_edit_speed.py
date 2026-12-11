"""T-27469 (Ziv, 3-Dec): every new edit plays at 1.25x by default; a note picks another
speed for one video. The edit keeps the recording's clock; the copy that leaves TCE and
the player run at the speed."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tce.production import autoedit, media, publishing

WORDS = [{"text": t, "start_s": k * 0.5, "end_s": k * 0.5 + 0.4} for k, t in enumerate("a b c d".split())]


def note(n, **kw):
    base = {"note": n, "reply": "ok", "needs_you": False, "question": "", "corrections": [],
            "cut": [], "restore": [], "hold": [], "trim": [], "denoise": "unchanged"}
    return {**base, **kw}


def test_the_default_is_one_and_a_quarter():
    assert autoedit.DEFAULT_SPEED == 1.25
    assert autoedit.speed_of(None) == 1.25
    assert autoedit.speed_of({}) == 1.25
    assert autoedit.speed_of({"speed": 1.0}) == 1.0
    assert autoedit.speed_of({"speed": 9}) == 1.25  # out of range never renders


def test_the_editor_is_told_the_speed_and_must_answer_it():
    assert "speed" in autoedit.EDIT_REQUEST_SCHEMA["required"]
    assert "1.25 by default" in autoedit.EDIT_REQUEST_SYSTEM
    text = autoedit.edit_request_prompt(WORDS, [[0.0, 2.0]], "ctx", "make it 1x", scope="whole",
                                        start_s=None, end_s=None)
    assert "Playback speed of this video now: 1.25x (the default)." in text
    batch = autoedit.edit_batch_prompt(WORDS, [[0.0, 2.0]], "ctx", [{"said": "x", "edit_s": 0.1, "source_s": 0.1}],
                                       speed_now=1.5)
    assert "Playback speed of this video now: 1.5x." in batch


@pytest.mark.parametrize(("now", "asked", "want"), [
    (1.25, 1, 1.0),
    (1.25, 1.2, 1.2),
    (1.25, 1.5, 1.5),
    (1.25, 0, None),        # 0 = leave it
    (1.25, 1.25, None),     # already so
    (1.0, 1.25, 1.25),      # back to the default
    (1.25, 3, None),        # out of range
    (1.25, "fast", None),
    (None, 1.33, 1.35),     # rounded to 0.05
])
def test_speed_change(now, asked, want):
    assert autoedit.speed_change(now, asked) == want


def test_a_note_sets_the_speed_and_later_notes_keep_it():
    out = autoedit.apply_batch(WORDS, None, {"notes": [note(1, speed=1)]}, 1)
    assert out["changed"] and out["notes"][0]["outcome"] == "change"
    assert out["notes"][0]["speed"] == 1.0
    assert out["overrides"]["speed"] == 1.0
    later = autoedit.merge_overrides(out["overrides"], [[0.0, 0.4]], [])
    assert later["speed"] == 1.0
    back = autoedit.merge_overrides(later, [], [], speed=1.25)
    assert "speed" not in back and autoedit.speed_of(back) == 1.25


def test_a_note_without_a_speed_changes_nothing():
    out = autoedit.apply_batch(WORDS, {"cut": [], "restore": [], "speed": 1.5},
                               {"notes": [note(1, speed=0), note(2)]}, 2)
    assert not out["changed"]
    assert [n["outcome"] for n in out["notes"]] == ["answer", "answer"]


def test_the_posted_copy_plays_at_the_speed():
    args = publishing.social_encode_args(Path("in.mp4"), Path("out.mp4"), 1.25)
    assert "setpts=PTS/1.25" in args and "atempo=1.25" in args
    plain = publishing.social_encode_args(Path("in.mp4"), Path("out.mp4"))
    assert not any("atempo" in a for a in plain)
    assert media.speed_args(1.0) == [] and media.speed_args(None) == []


def test_speed_copy_name_and_old_copies_go(tmp_path):
    edited = tmp_path / "walk-edited.mp4"
    edited.write_bytes(b"x")
    assert media.speed_path(edited, 1.25).name == "walk-edited-x1.25.mp4"
    assert media.speed_path(edited, None).name == "walk-edited-x1.mp4"
    old = media.speed_path(edited, 1.5)
    old.write_bytes(b"old")
    keep = media.speed_path(edited, 1.25)
    keep.write_bytes(b"new")
    media.clear_speed_copies(edited, keep=keep)
    assert keep.exists() and not old.exists() and edited.exists()


@pytest.mark.skipif(media.ffmpeg_path() is None, reason="needs ffmpeg")
async def test_make_speed_copy_plays_faster_and_keeps_sound(tmp_path):
    src = tmp_path / "walk-edited.mp4"
    subprocess.run(
        [media.ffmpeg_path(), "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=5",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-shortest",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)],
        check=True, capture_output=True,
    )
    said: list[str] = []

    async def status(text):
        said.append(text)

    out = await media.make_speed_copy(src, 1.25, status)
    assert out == media.speed_path(src, 1.25) and out.is_file()
    info = await media.probe_media(out)
    duration = await media.probe_duration(out)
    assert duration is not None and abs(duration - 4.0) < 0.2, duration
    assert info.get("has_audio")
    assert said == ["Making the 1.25x copy that gets downloaded and posted"]
    # The picture is the edit's own frames, retimed, never encoded again, and the
    # sound ends with the picture.
    probe = str(Path(media.ffmpeg_path()).with_name("ffprobe"))

    def stream(path, kind, entry):
        return subprocess.run(
            [probe, "-v", "error", "-select_streams", kind, "-show_entries", f"stream={entry}",
             "-of", "csv=p=0", str(path)],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    assert stream(out, "v:0", "nb_frames") == stream(src, "v:0", "nb_frames") == "150"
    v_end, a_end = float(stream(out, "v:0", "duration")), float(stream(out, "a:0", "duration"))
    assert abs(v_end - a_end) < 0.1, (v_end, a_end)
    # 1x: no copy, and an older one goes.
    assert await media.make_speed_copy(src, 1.0, status) is None
    assert not out.exists()
