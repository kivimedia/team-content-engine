"""Cut silent creator footage on a 120 BPM grid and synthesize its original click track."""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from pathlib import Path

from tce.production import media

BEAT = 0.5


def spans(keep: list[list[float]], duration: float | None) -> list[list[float]]:
    available = [[max(0.0, s), min(e, duration) if duration else e] for s, e in keep if e > s]
    if not available and duration:
        available = [[0.0, duration]]
    if not available:
        raise ValueError("The montage needs a video with a measurable duration.")
    # Sample across the full take when the creator supplied one continuous clip.
    if len(available) == 1:
        start, end = available[0]
        count = min(8, max(1, int((end - start) / (4 * BEAT))))
        slot = (end - start) / count
        available = [[start + n * slot, start + (n + 1) * slot] for n in range(count)]
    selected = []
    for start, end in available[:12]:
        length = min(2.0, math.floor((end - start + 0.00001) / BEAT) * BEAT)
        if length >= BEAT:
            selected.append([round(start, 4), round(start + length, 4)])
    return selected or [available[0]]


async def render(src: Path, out: Path, keep: list[list[float]]) -> None:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("FFmpeg is needed to export the beat montage.")
    duration = sum(b - a for a, b in keep)
    branches = [f"[0:v]trim=start={a:.4f}:end={b:.4f},setpts=PTS-STARTPTS[v{i}]"
                for i, (a, b) in enumerate(keep)]
    branches.append("".join(f"[v{i}]" for i in range(len(keep))) + f"concat=n={len(keep)}:v=1:a=0,fps=30[v]")
    # Each impulse is synthesized at its exact output time. It contains no sampled music.
    sound = f"aevalsrc=0.13*sin(2*PI*880*t)*exp(-65*mod(t\\,{BEAT})):s=48000:d={duration:.4f}"
    fd, name = tempfile.mkstemp(suffix=".mp4", prefix=".montage-", dir=out.parent)
    os.close(fd)
    try:
        await media._ffmpeg(ff, ["-hide_banner", "-loglevel", "error", "-y", "-i", str(src.resolve()),
                                "-f", "lavfi", "-i", sound, "-filter_complex", ";".join(branches), "-map", "[v]",
                                "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                                "-movflags", "+faststart", "-shortest", name], cwd=out.parent)
        os.replace(name, out)
    finally:
        Path(name).unlink(missing_ok=True)
