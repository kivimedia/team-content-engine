"""Choose distinct views on the 120 BPM beat, keeping the final reveal and spoken words."""

from __future__ import annotations

import asyncio
import math
import os
import shutil
import tempfile
from pathlib import Path

from tce.production import media

BEAT = 0.5
_SAMPLE_RATE = 4
_FRAME_SIZE = 12 * 20 * 3
_NEED_SHOT = "Add a different shot. Show the start, a change from another angle and the final reveal."
_NEED_PAUSE = "Leave a half-second pause after each action so the cut can land on the beat without clipping speech."


def _available(keep, duration):
    ranges = keep or ([[0.0, duration]] if duration else [])
    return [[max(0.0, s), min(e, duration) if duration else e] for s, e in ranges if e > s]


def _grid(length):
    return math.floor((length + 0.00001) / BEAT) * BEAT


def spans(keep: list[list[float]], duration: float | None) -> list[list[float]]:
    """Cheap duration preflight. The worker checks the actual views before rendering."""
    available = _available(keep, duration)
    if len(available) == 1:
        start, end = available[0]
        count = min(8, max(3, int((end - start) / 2)))
        slot = (end - start) / count
        available = [[start + n*slot, start + (n+1)*slot] for n in range(count)]
    if len(available) > 12:
        available = [available[round(i * (len(available)-1) / 11)] for i in range(12)]
    selected = []
    for start, end in available:
        length = min(2.0, _grid(end - start))
        if length >= BEAT:
            selected.append([round(start, 4), round(start + length, 4)])
    if len(selected) < 3:
        raise ValueError(_NEED_SHOT)
    return selected


def _difference(left: bytes, right: bytes) -> float:
    return sum(abs(a-b) for a, b in zip(left, right, strict=True)) / _FRAME_SIZE


def _same_view(left: tuple[bytes, ...], right: tuple[bytes, ...]) -> bool:
    # The setup and payoff may share a tripod framing. An action can be local
    # (a brush crossing the rim) or end before the exact middle of the shot.
    return all(_difference(a, b) < 6 for a, b in zip(left, right, strict=True))


async def _frames(src: Path) -> list[bytes]:
    """Scan only small thumbnails, in source time. No face or cloud analysis."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-i", str(src), "-an",
        "-vf", f"fps={_SAMPLE_RATE},scale=12:20:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    raw, _ = await proc.communicate()
    if proc.returncode or not raw:
        raise ValueError("Could not read the shots. Upload the original video again.")
    return [raw[i:i + _FRAME_SIZE] for i in range(0, len(raw), _FRAME_SIZE)]


def _views(frames, start, end):
    """Split a continuous phone take on hard edits or substantial, sustained view changes."""
    marks = [start]
    first = round(start * _SAMPLE_RATE)
    stop = min(len(frames), round(end * _SAMPLE_RATE))
    reference = first
    for i in range(first+1, stop-1):
        t = i / _SAMPLE_RATE
        if t - marks[-1] < BEAT or end - t < BEAT:
            continue
        sudden = _difference(frames[i-1], frames[i]) >= 15
        sustained = _difference(frames[reference], frames[i]) >= 28
        if (sudden or sustained) and _difference(frames[reference], frames[i+1]) >= 12:
            marks.append(t)
            reference = i
    return list(zip(marks, [*marks[1:], end], strict=True))


async def select_spans(src: Path, keep: list[list[float]], duration: float | None, *, words=()) -> list[list[float]]:
    """Find real cuts, never triplicate one clip. Keep speech in full or ask for the missing pause."""
    ranges = _available(keep, duration)
    if not ranges or sum(e-s for s, e in ranges) < 3 * BEAT:
        raise ValueError(_NEED_SHOT)
    frames = await _frames(src)
    timed = [(float(w["start_s"]), float(w["end_s"])) for w in words
             if w.get("start_s") is not None and w.get("end_s") is not None]
    if words and not timed:
        raise ValueError(_NEED_PAUSE)
    if len(ranges) < 3:
        ranges = [view for s, e in ranges for view in _views(frames, s, e)]
    if len(ranges) < 3:
        raise ValueError(_NEED_SHOT)
    if not timed and len(ranges) > 12:
        ranges = [ranges[round(n*(len(ranges)-1)/11)] for n in range(12)]

    selected, seen = [], []
    for i, (start, end) in enumerate(ranges):
        spoken = [(s, e) for s, e in timed if s < end - 0.001 and e > start + 0.001]
        length = _grid(end - start)
        if spoken:
            if i == len(ranges)-1:
                # No cut follows the final shot. Leave its whole payoff and last syllable.
                length = end - start
            if length < BEAT or min(s for s, _ in spoken) < start - 0.01 or max(e for _, e in spoken) > end + 0.01:
                raise ValueError(_NEED_PAUSE)
            start = max(start, max(e for _, e in spoken) - length)
            if start > min(s for s, _ in spoken) + 0.001:
                raise ValueError(_NEED_PAUSE)
        else:
            length = min(2.0, length)
            if length < BEAT:
                continue
            if i == len(ranges)-1:
                start = end - length
        view = tuple(frames[min(len(frames)-1, int((start + length * p) * _SAMPLE_RATE))]
                     for p in (0.10, 0.50, 0.90))
        if any(_same_view(prev, view) for prev in seen):
            if spoken or i == len(ranges)-1:
                raise ValueError(_NEED_SHOT)
            continue
        selected.append([round(start, 4), round(start + length, 4)])
        seen.append(view)
    if len(selected) < 3:
        raise ValueError(_NEED_SHOT)
    return selected


def _rhythm(duration: float) -> str:
    # Original alternating pitched drum and bright wood tap. Each attack begins on a half second.
    t = r"mod(t\,0.5)"
    drum = f"0.36*sin(2*PI*(84+62*exp(-40*{t}))*{t})*exp(-23*{t})"
    tap = f"0.19*(sin(2*PI*353*{t})+0.52*sin(2*PI*833*{t}))*exp(-36*{t})"
    return rf"aevalsrc=if(lt(mod(t\,1)\,0.5)\,{drum}\,{tap}):s=48000:d={duration:.4f}"


async def beat_bed(work: Path) -> Path:
    """Uncompressed two-bar loop, with no codec delay. The voice mixer ducks it under speech."""
    path = work.resolve() / "montage-beat.wav"
    await media._ffmpeg("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", _rhythm(4.0),
                                   "-c:a", "pcm_s16le", str(path)], cwd=work)
    return path


async def render(src: Path, out: Path, keep: list[list[float]]) -> None:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("FFmpeg is needed to export the beat montage.")
    duration = sum(b - a for a, b in keep)
    branches = [f"[0:v]trim=start={a:.4f}:end={b:.4f},setpts=PTS-STARTPTS,fps=30,"
                f"tpad=stop=1:stop_mode=clone,trim=end_frame={round(30*(b-a))},setpts=N/30/TB[v{i}]"
                for i, (a, b) in enumerate(keep)]
    branches.append("".join(f"[v{i}]" for i in range(len(keep))) + f"concat=n={len(keep)}:v=1:a=0,fps=30[v]")
    sound = _rhythm(duration)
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
