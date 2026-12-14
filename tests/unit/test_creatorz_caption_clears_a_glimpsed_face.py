"""14-Dec (T-29120): a Creatorz caption sat on the speaker's mouth.

A shot whose face the detector found in fewer than a third of its samples counted as
"no face", and a shot with no face puts its caption at chest height (1190 of 1920). With
the head low in the frame, chest height is the mouth. The glimpsed face now still keeps
the caption under its chin; the crop, the zoom cap and the face-follow keep treating it
as no face, exactly as before, so nothing else about the shot moves.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from tce.production.creatorz.engine.creatorz_reel import cut, faces, layout

FPS = 30
N_FRAMES = 16  # 3.2 s at faces.RATE = 5 a second
SEEN = {3, 7, 11, 15}  # 4 of 16 samples, under a third
# A low head, as found in 360x640 detection pixels: mouth at 1180 and chin at 1300 of 1920.
LOW_FACE = (120.0, 266.0, 240.0, 433.0, 330.0, 393.0)


@pytest.fixture
def clip(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not on this box")
    out = tmp_path / "mezz.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s=1080x1920:r={FPS}:d=3.4",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )
    return str(out)


@pytest.fixture
def glimpsing_detector(monkeypatch):
    calls = {"n": 0}

    def one(_kind, _det, _frame):
        k = calls["n"]
        calls["n"] += 1
        return LOW_FACE if k in SEEN else None

    monkeypatch.setattr(faces, "_detector", lambda: ("yunet", object()))
    monkeypatch.setattr(faces, "_one", one)


def _shot():
    return {"src_in": 0.0, "src_out": N_FRAMES / faces.RATE, "pick": 0, "out_in": 0.0, "out_out": N_FRAMES / faces.RATE}


def test_a_glimpsed_low_face_keeps_the_caption_off_its_mouth(clip, glimpsing_detector):
    shots = [_shot()]
    found, _back = faces.detect(clip, shots, FPS)
    scales = layout.fit_scales([1.0], [f if not (f and f.get("weak")) else None for f in found])
    cut.frame_shots(shots, found, scales, FPS, {"steady": True, "push": False}, None)
    face = shots[0]["face"]
    assert face is not None, "a face seen in 4 of 16 samples was dropped, so its caption went to chest height"
    line = layout.caption_lines([face])[0]
    assert line >= face["chin"] + layout.CAP_GAP - 1 or line == layout.CAP_MAX
    assert line > face["mouth"] + 60, f"caption line {line} is on the mouth at {face['mouth']}"


def test_a_glimpsed_face_never_moves_the_crop_zoom_or_follow(clip, glimpsing_detector):
    shots = [_shot()]
    found, _back = faces.detect(clip, shots, FPS)
    scales = layout.fit_scales([1.12], [f if not (f and f.get("weak")) else None for f in found])
    cut.frame_shots(shots, found, scales, FPS, {"steady": True, "push": False}, None)
    assert shots[0]["scale"] == pytest.approx(1.12)
    assert shots[0]["crop"] == layout.crop_for(1.12, None)
    assert shots[0]["follow"] == []
    assert shots[0]["gamma"] == 1.0


def test_a_face_found_in_no_sample_is_still_no_face(clip, monkeypatch):
    monkeypatch.setattr(faces, "_detector", lambda: ("yunet", object()))
    monkeypatch.setattr(faces, "_one", lambda *_a: None)
    found, _back = faces.detect(clip, [_shot()], FPS)
    assert found == [None]
