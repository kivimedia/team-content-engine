"""Decode the real studio exports. Set TCE_STUDIO_RENDER_PROOF=1 for the slower media acceptance run."""

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tce.hooks import formats, montage
from tce.production.creatorz import reels
from tce.production.creatorz.engine.creatorz_reel import compose

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not os.environ.get("TCE_STUDIO_RENDER_PROOF"),
    reason="opt-in decoded media acceptance run",
)


def ffmpeg(*args, capture=False):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], check=True,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL).stdout


def frame_at(path, time):
    import numpy as np

    data = ffmpeg("-ss", time, "-i", path, "-frames:v", 1, "-vf", "scale=180:320", "-pix_fmt", "rgb24",
                  "-f", "rawvideo", "-", capture=True)
    return np.frombuffer(data, dtype=np.uint8).reshape(320, 180, 3)


@pytest.mark.asyncio
async def test_montage_cuts_real_colour_changes_and_outputs_timed_sound(tmp_path):
    import numpy as np

    source, out = tmp_path / "raw.mp4", tmp_path / "beat-montage.mp4"
    ins = [item for color in ("red", "lime", "blue") for item in
           ["-f", "lavfi", "-i", f"color=c={color}:s=180x320:r=20:d=3"]]
    ffmpeg(*ins, "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0", "-c:v", "libx264", source)
    keep = montage.spans([[0, 3], [3, 6], [6, 9]], 9)
    await montage.render(source, out, keep)
    assert keep == [[0, 2], [3, 5], [6, 8]]
    assert [frame_at(out, t)[160, 90].argmax() for t in (0.4, 2.4, 4.4)] == [0, 1, 2]
    raw = ffmpeg("-i", out, "-map", "0:a", "-ar", 8000, "-ac", 1, "-f", "f32le", "-", capture=True)
    audio = np.frombuffer(raw, dtype="<f4")
    assert 5.95 < len(audio) / 8000 < 6.1
    for beat in (1, 2, 3, 4, 5):
        onset = audio[beat * 8000:beat * 8000 + 240]
        quiet = audio[beat * 8000 + 2000:beat * 8000 + 2240]
        assert np.max(np.abs(onset)) > 15 * max(float(np.max(np.abs(quiet))), 0.001)


@pytest.mark.parametrize(("slug", "spoken", "mode"), [
    ("good-better-best", "Good starts here. Better today. Best overall.", "native"),
    ("expectation-reality", "Expectation from yesterday. Reality right here.", "native"),
    ("never-again", "One broken corner. Two missed edges. Three cuts.", "native"),
    ("book-alphabet", "A for Atomic Habits.", "native"),
    ("day-in-the-life", "At 8:30 am we film.", "native"),
    ("what-it-costs", "Total $35 for this.", "native"),
    ("search-demo", "Question about folding. Try both corners. Result looks square.", "native"),
    ("search-demo", "איך מקפלים פינה. ננסה שתי פינות. הנה הריבוע הסופי.", "approved-he"),
    ("comment-test", "Comment asks why. Test the edge. Verdict it holds.", "native"),
    ("progress-series", "Day two. Progress is visible. Next a smaller fold.", "native"),
    ("blind-comparison", "A first fold. B second fold. Reveal the winner.", "native"),
    ("beat-montage", "Before this fold. Change the corner. After the turn.", "native"),
    ("sourced-reaction", "Source. Here is our own glaze test. Take a closer look.", "owned"),
    ("sourced-reaction", "Source shows one event. Take a closer look.", "native"),
])
@pytest.mark.asyncio
async def test_export_draws_dynamic_labels_and_only_authorized_source(tmp_path, slug, spoken, mode):
    from PIL import Image

    work = Path(os.environ.get("TCE_STUDIO_RENDER_OUTPUT") or tmp_path) / f"{slug}-{mode}"
    work.mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=1080x1920:r=8:d=3", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", work / "base.mp4")
    picture = {"id": "approved-image", "file": "source.png", "description": "Original colour patch"}
    Image.new("RGB", (1080, 1920), "magenta").save(work / picture["file"])
    words = [{"text": w, "start_s": n * 0.28 + 0.05, "end_s": n * 0.28 + 0.30}
             for n, w in enumerate(spoken.split())]
    shots = reels.shots_for([[0.0, 3.0]], words)
    for shot in shots:
        shot["crop"] = [0, 0, 1080, 1920]
    lang = "he" if mode == "approved-he" else "en"
    (work / "edit.json").write_text(json.dumps({"fps": 8, "duration": 3.0, "shots": shots, "lang": lang}))
    fmt = replace(formats.BY_ID[slug], asset_mode=mode, source_credit="Studio test archive")
    if mode == "approved-he":
        fmt = replace(fmt, approved_lines=tuple((s.id, line) for s, line in zip(fmt.steps, spoken.split(". "))))

    async def empty_writer(*_args):
        return {"moments": []}

    written = await reels.get_moments(shots, lang, empty_writer, pictures=[picture], fmt=fmt)
    assert written["format_receipt"]["id"] == slug
    prepared, missing = reels.with_picture_files(written["moments"], [picture], work)
    assert not missing
    compose.run({"work": str(work), "moments": prepared})
    out = work / "overlay.mp4"
    sample = frame_at(out, 0.75).astype(int)
    if slug == "sourced-reaction":
        if mode == "owned":
            credit = written["format_receipt"]
            assert credit["state"] == "applied" and "source image" in credit["detail"]
            from tce.hooks import format_edit
            absent, dropped = reels.with_picture_files(written["moments"], [picture], work / "missing")
            assert dropped and format_edit.receipt(fmt, shots, absent)["state"] == "needs_input"
            assert "credit applied" in written["opening"]
            assert (sample[80:145, 20:145, 0] > 165).mean() > 0.8, "source image missing"
            assert (sample[206:259, 132:158, 2] - sample[206:259, 132:158, 0] > 100).mean() > 0.6, "creator inset missing"
            # On this frame the recording underneath the caption is uniformly blue.
            # Watch the inset at the new low caption baseline, not the former chest position.
            assert (sample[227:243, 120:164, :].min(axis=2) > 150).sum() <= 2, "caption covered the creator inset"
            assert (sample[227:243, 9:110, :].min(axis=2) > 150).sum() > 20, "caption missing beside the creator"
            response = frame_at(out, 2.5)
            assert (response[80:145, 20:145, 0] > 165).mean() > 0.8, "source vanished before the response"
            assert (sample[25:53, 8:149, :].max(axis=2) < 90).sum() > 35, "source credit band missing"
        else:
            assert written["format_receipt"]["state"] == "native_finish"
            assert "Native finish required" in written["opening"]
            assert (sample[80:145, 20:145, 0] > 165).mean() < 0.10, "native-only source was embedded"
    else:
        assert any(m.get("type") == "headline" for m in prepared)
        assert written["format_receipt"]["state"] == "applied", written["format_receipt"]
        # A frame during the entrance between two quickly spoken words can be empty.
        samples = (sample, frame_at(out, 1.25), frame_at(out, 0.45))
        # T-29310: good, better, best puts its words above his head; the others sit at the chest.
        band = slice(20, 80) if fmt.word_place == "top" else slice(140, 260)
        assert any((frame[band, :, :].min(axis=2) > 100).sum() > 12 for frame in samples), "no rendered label"
        if fmt.word_place == "top":
            assert all((frame[140:260, :, :].min(axis=2) > 100).sum() <= 12 for frame in samples), \
                "a top label was drawn at the chest"
