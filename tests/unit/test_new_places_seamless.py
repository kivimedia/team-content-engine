"""7-Dec (Ziv: "they don't look good. they must look very seamless"): the local New Places
compositor makes the plate look filmed by the same phone in the same moment, and the outline
of the speaker a real edge. Each step has a planted case it must change, and the whole scene
is drawn end to end with a stand-in for the person model."""

from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
pytest.importorskip("PIL")

from tce.production.backdrop import clips, local  # noqa: E402


def lab_mean(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(float).mean(0)


def test_the_plate_takes_the_light_and_color_of_the_real_shot():
    rng = np.random.default_rng(1)
    plate = np.clip(rng.normal((200, 120, 60), 25, (120, 80, 3)), 0, 255).astype(np.uint8)  # a bright blue day
    real = np.clip(rng.normal((60, 110, 150), 12, (4000, 3)), 0, 255).astype(np.uint8)  # a warm dim evening
    out = local.match_colour(plate, real)
    before = np.abs(lab_mean(plate) - lab_mean(real.reshape(-1, 1, 3))).sum()
    after = np.abs(lab_mean(out) - lab_mean(real.reshape(-1, 1, 3))).sum()
    assert after < 0.35 * before
    assert local.match_colour(plate, real[:100]) is plate  # too little real background: left alone


def test_a_crisp_photo_is_softened_to_the_phone_s_focus_and_a_soft_one_is_left():
    rng = np.random.default_rng(2)
    crisp = (rng.random((200, 120, 3)) * 255).astype(np.uint8)
    soft_real = cv2.GaussianBlur(crisp, (0, 0), 2.0)
    target = local.sharpness(cv2.cvtColor(soft_real, cv2.COLOR_BGR2GRAY))
    out = local.soften_to(crisp, target)
    assert local.sharpness(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)) <= target * 1.15
    assert local.soften_to(soft_real, local.sharpness(cv2.cvtColor(crisp, cv2.COLOR_BGR2GRAY))) is soft_real


def test_the_outline_follows_the_real_edge_not_the_blurry_small_matte():
    h, w = 320, 180
    frame = np.full((h, w, 3), 40, np.uint8)
    frame[:, : w // 2] = 220  # a hard real edge down the middle: the speaker is the bright half
    small = np.zeros((h // 8, w // 8), np.float32)
    small[:, : (w // 8) // 2] = 1.0
    small = cv2.GaussianBlur(small, (0, 0), 1.5)  # what an upscaled low-res matte looks like
    plain = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    sharp = local.refine(small, frame)
    row = h // 2

    def ramp(a):
        return int(((a[row] > 0.1) & (a[row] < 0.9)).sum())

    assert ramp(sharp) < ramp(plain)
    assert sharp[row, 5] > 0.95 and sharp[row, w - 5] < 0.05
    assert 0.0 <= sharp.min() and sharp.max() <= 1.0


def test_light_wraps_only_the_inside_of_the_outline():
    h, w = 160, 90
    frame = np.full((h, w, 3), 50, np.uint8)
    bg = np.full((h, w, 3), 250, np.uint8)
    alpha = np.zeros((h, w), np.float32)
    alpha[:, : w // 2] = 1.0
    out = local.blend(frame, bg, alpha)
    assert out[h // 2, w // 2 - 2, 0] > 60  # the rim of the speaker catches the light
    assert out[h // 2, 2, 0] < 60  # deep inside the speaker it does not
    assert out[h // 2, w - 3, 0] == 250  # the plate is the plate


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_whole_scene_is_drawn_frame_for_frame_with_the_place_matched(tmp_path):
    w, h, fps, n = 180, 320, 10, 20
    src = tmp_path / "piece.mkv"
    pipe = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps),
         "-i", "-", *clips._X264, str(src)], stdin=subprocess.PIPE,
    )
    for i in range(n):
        f = np.full((h, w, 3), (70, 120, 160), np.uint8)  # warm real background
        f[:, 40 + i : 110 + i] = (90, 90, 90)  # the speaker, drifting
        pipe.stdin.write(f.tobytes())
    pipe.stdin.close()
    assert pipe.wait() == 0
    plate = tmp_path / "place.png"
    cv2.imwrite(str(plate), np.full((400, 240, 3), (230, 150, 40), np.uint8))  # a blue-sky photo

    def cutout(small):
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(int)
        return (np.abs(gray - 90) < 15).astype(np.float32)

    out = tmp_path / "new.mkv"
    local._composite(src, out, plate, fps, n, None, lambda _line: None, cutout=cutout)
    assert clips.info(out)["frames"] == n
    cap = cv2.VideoCapture(str(out))
    ok, first = cap.read()
    cap.release()
    assert ok
    corner = first[10:40, 150:175].reshape(-1, 3).astype(float).mean(0)
    # the plate's blue sky moved most of the way to this walk's warm light
    assert abs(corner[0] - 70) < abs(230 - 70) * 0.4 and abs(corner[2] - 160) < abs(40 - 160) * 0.4
