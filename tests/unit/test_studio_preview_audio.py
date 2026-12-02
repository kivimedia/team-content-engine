"""Decode the actual preview audio beside an untouched source audition."""

from array import array
import math
import statistics
import subprocess
from pathlib import Path

import pytest

from tce.hooks.catalog import BY_ID
from tce.production import media, studio_preview
from tce.production.creatorz.engine.creatorz_reel.mix import SFX_DIR


@pytest.mark.parametrize("hook", ["whip-in", "big-number", "hands-sound-first"])
def test_opening_mix_matches_exporter_cues_and_keeps_baseline(tmp_path, monkeypatch, hook):
    ff = media.ffmpeg_path()
    if not ff or not media.ffprobe_path():
        pytest.skip("ffmpeg and ffprobe required")
    monkeypatch.setattr(studio_preview, "SIZE", (180, 320))
    source = tmp_path / "source.mp4"
    output, baseline = tmp_path / "after.mp4", tmp_path / "before.mp4"

    def run(*args):
        return subprocess.check_output([ff, "-nostdin", "-v", "error", *args])

    run(
        "-f",
        "lavfi",
        "-i",
        "color=c=blue:s=180x320:r=15:d=1.6",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=350:sample_rate=48000:duration=1.6",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        str(source),
    )
    words = [] if hook == "hands-sound-first" else [{"start": 0.6, "end": 0.88, "text": "42"}]
    studio_preview.make_preview(
        source,
        output,
        1.6,
        BY_ID[hook],
        {"action_s": 0, "original_action_audio": True},
        {"keep": [[0, 0.4], [0.4, 1.6]], "words": words},
        [],
        [],
        baseline,
    )

    def audio(path):
        raw = run("-i", str(path), "-map", "0:a", "-ac", "1", "-ar", "48000", "-f", "f32le", "-")
        return array("f", raw)[:75000]

    before, after = audio(baseline), audio(output)
    assert statistics.correlation(before, audio(source)) > 0.99
    if hook == "hands-sound-first":
        assert before == after
        return
    # These are the gain and offset produced by compose_plan.build, compose.run and mix.run.
    effects = (
        [(0.27, "whoosh", -7)] if hook == "whip-in" else [(0.6, "flash", -12), (0.6, "ding", -9)]
    )
    expected = [0.0] * len(before)
    for time, name, db in effects:
        cue = audio(Path(SFX_DIR) / (name + ".mp3"))
        offset = int(time * 48000)
        span = min(len(cue), len(expected) - offset)
        for i in range(span):
            expected[offset + i] += cue[i] * 10 ** (db / 20)
    difference = [a - b for a, b in zip(after, before)]
    assert statistics.correlation(expected, difference) > 0.95
    assert math.hypot(*difference) / math.hypot(*expected) == pytest.approx(1, abs=0.15)


def test_mistake_replay_uses_selected_voice_in_preview_and_finished_mix(tmp_path, monkeypatch):
    import json
    from tce.hooks.edit_open import recipe
    from tce.production.creatorz import reels
    from tce.production.creatorz.engine.creatorz_reel import mix

    ff = media.ffmpeg_path()
    if not ff or not media.ffprobe_path():
        pytest.skip("ffmpeg and ffprobe required")
    monkeypatch.setattr(studio_preview, "SIZE", (96, 160))
    hook = BY_ID["mistake-replay"]
    source = tmp_path / "take.mp4"
    raw_audio = tmp_path / "voice.f32"
    sample_rate = 8000
    tones = array("f")
    for stop, frequency in [(1, 210), (2.5, 480), (3.5, 740), (5, 980), (6.5, 1150)]:
        for i in range(len(tones), int(stop * sample_rate)):
            tones.append(0.2 * math.sin(2 * math.pi * frequency * i / sample_rate))
    raw_audio.write_bytes(tones.tobytes())

    def run(*args):
        return subprocess.check_output([ff, "-nostdin", "-v", "error", *map(str, args)])

    run(
        "-f",
        "lavfi",
        "-i",
        "color=c=blue:s=96x160:r=15:d=6.5",
        "-f",
        "f32le",
        "-ar",
        sample_rate,
        "-ac",
        1,
        "-i",
        raw_audio,
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        source,
    )
    keep, marks = [(0, 1), (1.5, 6.5)], {"mistake_s": 1.0, "correction_s": 3.0}
    baseline, preview = tmp_path / "original.mp4", tmp_path / "audition.mp4"
    studio_preview.make_preview(source, preview, 6.5, hook, marks, {"keep": keep}, [], [], baseline)

    def tone(path, at):
        raw = run(
            "-ss",
            at,
            "-i",
            path,
            "-t",
            0.1,
            "-vn",
            "-ac",
            1,
            "-ar",
            sample_rate,
            "-f",
            "f32le",
            "-",
        )
        values = array("f", raw)
        if max(map(abs, values)) < 0.012:
            return 0
        crossings = sum(a * b < 0 for a, b in zip(values, values[1:]))
        return crossings * sample_rate / (2 * len(values))

    def check_replay(file):
        for at, expected in [(0.2, 480), (0.8, 0), (1.32, 480), (2.2, 980)]:
            assert tone(file, at) == pytest.approx(expected, abs=12)

    assert tone(baseline, 0.2) == pytest.approx(210, abs=12)
    check_replay(preview)

    seconds = 6.0
    run(
        "-i",
        source,
        "-filter_complex",
        "[0:a]atrim=0:1,asetpts=PTS-STARTPTS[a];[0:a]atrim=1.5:6.5,asetpts=PTS-STARTPTS[b];"
        "[a][b]concat=n=2:v=0:a=1",
        "-ar",
        48000,
        tmp_path / "voice.wav",
    )
    run("-i", source, "-an", "-t", seconds, "-c:v", "copy", tmp_path / "overlay.mp4")
    (tmp_path / "events.json").write_text(
        json.dumps({"studio_opening": {"id": hook.id, "state": "applied"}, "sfx": []})
    )
    (tmp_path / "edit.json").write_text(json.dumps({"duration": seconds}))
    exported = tmp_path / "finished.mp4"
    mix.run(
        {
            "work": str(tmp_path),
            "out": str(exported),
            "studio_opening": recipe(hook, reels.shots_for(keep, []), [], marks),
        }
    )
    check_replay(exported)
    assert tone(exported, 5.1) == pytest.approx(1150, abs=12)

    from tce.production.creatorz.engine.creatorz_reel import opening, replay

    no_captions = tmp_path / "without-captions.mp4"
    run(
        "-i",
        tmp_path / "overlay.mp4",
        "-i",
        tmp_path / "voice.wav",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        no_captions,
    )
    resolved = recipe(hook, reels.shots_for(keep, []), [], marks)
    receipt = opening.overlay_encoded(
        no_captions, (96, 160), resolved, {}, fps=15, replay_source_audio=True
    )
    assert receipt["state"] == "applied"
    check_replay(no_captions)
    assert replay.captions(
        resolved, seconds, [(0.1, 0.4, "intro"), (1.0, 1.25, "mistake"), (3.15, 3.4, "fixed")]
    ) == [
        (0.0, 0.25, "mistake"),
        (1.1, 1.35, "mistake"),
        (1.85, 2.1, "fixed"),
        (3.15, 3.4, "fixed"),
    ]
