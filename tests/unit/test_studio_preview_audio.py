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
