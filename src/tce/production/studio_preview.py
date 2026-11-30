"""A short, disposable audition from the creator's own footage on the edit clock."""

import functools
import math
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

from tce.production import media
from tce.production.creatorz import reels

SIZE = (360, 640)
FPS = 15


def _run(args: list, *, timeout: int = 45) -> bytes:
    try:
        return subprocess.run(args, capture_output=True, check=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("The preview could not read this clip. Check its video and audio, then retry.") from exc


def _ranges(keep, duration):
    ranges = []
    for start, end in keep or [(0, duration)]:
        start, end = max(0.0, float(start)), min(duration, float(end))
        if end > start:
            ranges.append((start, end))
    if not ranges:
        raise ValueError("This cut has no footage. Keep a shot and try the opening again.")
    return ranges


def make_preview(source, output, duration, hook, inputs, plan, transcript, pictures, baseline=None):
    from tce.hooks import edit_open
    from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer

    ff = media.ffmpeg_path()
    if not ff:
        raise ValueError("The video renderer is unavailable. Retry when the renderer is online.")
    keep = _ranges(plan.get("keep"), float(duration))
    total = sum(end - start for start, end in keep)
    length = min(3.0, total)
    words = reels.engine_words(plan.get("words") or []) or [
        w for w in transcript if w.get("start_s") is not None and w.get("end_s") is not None
    ]
    shots = reels.shots_for(keep, words)
    recipe = edit_open.recipe(hook, shots, pictures, inputs)
    if recipe.get("state") != "ready":
        raise ValueError(recipe.get("reason") or "This opening needs another input first.")
    ffbase = [ff, "-v", "error", "-nostdin", "-threads", "2"]
    pixels = SIZE[0] * SIZE[1] * 3
    scale = f"fps={FPS},scale={SIZE[0]}:{SIZE[1]}:force_original_aspect_ratio=increase,crop={SIZE[0]}:{SIZE[1]}"

    def source_time(t):
        left = max(0.0, min(float(t), total - 0.001))
        for start, end in keep:
            if left < end - start:
                return start + left
            left -= end - start
        return keep[-1][1] - 0.001

    @functools.lru_cache(maxsize=5)
    def block(second):
        return _run([*ffbase, "-ss", str(second), "-i", str(source), "-an", "-t", "1.1", "-vf", scale,
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-threads", "1", "pipe:1"])

    def frame(t):
        raw_t = source_time(t)
        second = int(raw_t)
        data = block(second)
        if len(data) < pixels and second:
            second -= 1
            data = block(second)
        if len(data) < pixels:
            raise ValueError("Could not read a video frame at that time. Choose an earlier moment.")
        index = min(len(data) // pixels - 1, max(0, int((raw_t - second) * FPS)))
        return Image.frombytes("RGB", SIZE, data[index * pixels:(index + 1) * pixels]).convert("RGBA")

    @functools.lru_cache(maxsize=1)
    def segmenter():
        try:
            from rembg import new_session, remove
            return remove, new_session("u2net_human_seg")
        except (ImportError, OSError, RuntimeError):
            return None

    @functools.lru_cache(maxsize=16)
    def mask(t):
        model = segmenter()
        return model[0](frame(t).convert("RGB"), session=model[1], only_mask=True).convert("L") if model else None

    files = {p["id"]: reels.pictures_dir(source) / Path(p["file"]).name for p in pictures}
    renderer = OpeningRenderer(recipe, SIZE, frame, mask, files, (plan.get("overrides") or {}).get("accent"))
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        raw = Path(folder) / "opening.rgb"
        original = Path(folder) / "original.rgb"
        with raw.open("wb") as sink, original.open("wb") as reference:
            for idx in range(max(1, math.ceil(length * FPS))):
                t = idx / FPS
                base = frame(t)
                if baseline:
                    reference.write(base.convert("RGB").tobytes())
                sink.write(renderer.draw(base, t).convert("RGB").tobytes())
        receipt = renderer.receipt()
        if receipt.get("state") == "needs_input":
            raise ValueError(receipt.get("reason") or "The opening needs a clearer shot.")
        # Trim the source audio to the identical kept ranges. Silent videos remain silent.
        probe = media.ffprobe_path()
        has_audio = probe and _run([probe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                                    "stream=index", "-of", "csv=p=0", str(source)]).strip()
        command = [*ffbase, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIZE[0]}x{SIZE[1]}",
                   "-r", str(FPS), "-i", str(raw)]
        if has_audio:
            filters, left = [], length
            for index, (start, stop) in enumerate(keep):
                span = min(left, stop - start)
                filters.append(f"[1:a:0]atrim=start={start}:end={start+span},asetpts=PTS-STARTPTS[a{index}]")
                left -= span
                if left < 0.001:
                    break
            tags = "".join(f"[a{i}]" for i in range(len(filters)))
            filters.append(f"{tags}concat=n={len(filters)}:v=0:a=1[outa]")
            command.extend(["-i", str(source), "-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[outa]", "-c:a", "aac"])
        temporary = Path(folder) / "opening.mp4"
        encode = ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                  "-t", str(length), "-movflags", "+faststart"]
        _run([*command, *encode, str(temporary)])
        if baseline:
            reference_mp4 = Path(folder) / "original.mp4"
            reference_cmd = [str(original) if value == str(raw) else value for value in command]
            _run([*reference_cmd, *encode, str(reference_mp4)])
            os.replace(reference_mp4, baseline)
        os.replace(temporary, output)
    for old in sorted(output.parent.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[24:]:
        old.unlink(missing_ok=True)
