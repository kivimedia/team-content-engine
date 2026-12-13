"""Analyse only a licensed local sample supplied for a lead, never fetch remote video bytes."""

import base64
import hashlib
import io
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

W, H = 216, 384
POINTS = (0, 1, 3)


def _decode(clip: Path, *args: str) -> bytes:
    if clip.suffix.casefold() not in {".mov", ".mp4", ".webm"} or not clip.is_file():
        raise ValueError("Supply a local video clip you have permission to study.")
    return subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-threads",
            "1",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm",
            "-i",
            str(clip.resolve()),
            *args,
            "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout


def analyse(clip: Path, first_line: str = "") -> dict:
    """Capture three real frames, pixel changes, sound levels and an optional source transcript."""
    raw = _decode(
        clip,
        "-an",
        "-vf",
        f"select='gte(t,0)*isnan(prev_selected_t)+gte(t,1)*lt(prev_selected_t,1)+gte(t,3)*lt(prev_selected_t,3)',"
        f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2",
        "-vsync",
        "0",
        "-frames:v",
        "3",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
    )
    width = W * H * 3
    if len(raw) != width * 3:
        raise ValueError("A study needs visible frames at zero, one and three seconds.")
    frames = []
    before = None
    for i, t in enumerate(POINTS):
        frame = Image.frombytes("RGB", (W, H), raw[i * width : (i + 1) * width])
        buf = io.BytesIO()
        frame.save(buf, format="JPEG", quality=90)
        if before is None:
            note = "Opening frame"
        else:
            gap = ImageStat.Stat(ImageChops.difference(before, frame).convert("L")).mean[0] / 255
            note = f"Mean pixel change since {POINTS[i - 1]}s was {gap:.0%}"
        frames.append({"s": t, "note": note, "jpeg": base64.b64encode(buf.getvalue()).decode()})
        before = frame
    try:
        pcm = _decode(clip, "-vn", "-t", "3", "-ac", "1", "-ar", "8000", "-f", "u8")
    except subprocess.CalledProcessError:
        pcm = b""
    sound = "Audio unavailable"
    if pcm:
        peak = max(abs(x - 128) for x in pcm)
        sound = f"Peak audio level in the opening was {peak / 128:.0%} of full scale"
    return {
        "frames": frames,
        "sound": sound,
        "digest": hashlib.sha256(raw).hexdigest(),
        "first_line": re.sub(r"\s+", " ", first_line).strip()[:220],
    }
