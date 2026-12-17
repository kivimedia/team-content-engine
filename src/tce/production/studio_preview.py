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
from tce.production.creatorz.engine.creatorz_reel import replay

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


def _opening_audio(hook, recipe, shots, length):
    """Read deterministic opening events on the same edit clock as Creatorz."""
    from tce.hooks import edit_open
    from tce.production.creatorz.engine.creatorz_reel import compose_plan

    if hook.id not in {"whip-in", "big-number"} or not recipe["words"]:
        return []
    if hook.id == "big-number":
        return [(recipe["cue_s"], "flash", -8), (recipe["cue_s"], "ding", -5)]
    moments, _ = edit_open.ensure_opening([], shots, hook)
    edit = {"shots": shots, "duration": shots[-1]["out_out"]}
    events = list(compose_plan.build({"moments": moments}, edit)["sfx"])
    return [(t, name, gain) for t, name, gain in events if t < length]


def _audition_windows(recipe, total):
    """Keep late cues and the real outcome without decoding a long challenge in full."""
    if replay.active(recipe):
        return [(0, min(replay.output_duration(recipe), max(3.0, replay.prefix_end(recipe) + 1.75)))]
    end = min(total, max(3.0, recipe["end_s"] + 0.2))
    if recipe["id"] == "beat-the-clock":
        start = max(0, recipe["challenge_start_s"] - 0.25)
        end = min(total, recipe["challenge_end_s"] + 1.65)
        if end - start > 12:
            return [(start, start + 3), (end - 4, end)]
        return [(start, end)]
    return [(0, end)]


def _audition_ranges(keep, windows):
    ranges = []
    for left, right in windows:
        elapsed = 0
        for start, end in keep:
            stop = elapsed + end - start
            lo, hi = max(elapsed, left), min(stop, right)
            if lo < hi:
                ranges.append((start + lo - elapsed, start + hi - elapsed))
            elapsed = stop
    return ranges


def make_preview(source, output, duration, hook, inputs, plan, transcript, pictures, baseline=None):
    from tce.hooks import edit_open
    from tce.production.creatorz.engine.creatorz_reel import compose_plan
    from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer, _text, title_captions, number_caption_shots

    ff = media.ffmpeg_path()
    if not ff:
        raise ValueError("The video renderer is unavailable. Retry when the renderer is online.")
    keep = _ranges(plan.get("keep"), float(duration))
    total = sum(end - start for start, end in keep)
    words = reels.engine_words(plan.get("words") or []) or [
        w for w in transcript if w.get("start_s") is not None and w.get("end_s") is not None
    ]
    words = [w for w in words if not w.get("sound") and w.get("text") != "[sound]"]
    shots = reels.shots_for(keep, words)
    recipe = edit_open.recipe(hook, shots, pictures, inputs)
    if recipe.get("state") != "ready":
        raise ValueError(recipe.get("reason") or "This opening needs another input first.")
    recipe["frame_s"] = 1 / FPS
    windows = _audition_windows(recipe, total)
    length = sum(stop - start for start, stop in windows)
    original_ranges = _audition_ranges(keep, windows)
    remapped = replay.active(recipe)
    captions = []
    if hook.id == "big-number":
        captions = compose_plan.captions(number_caption_shots(recipe, shots), gap_s=reels.CAPTION_GAP_S)
    if remapped or hook.id == "outline-behind-title":
        grouped = replay.split_shots(recipe, shots) if remapped else shots
        captions = title_captions(recipe, compose_plan.captions(grouped, gap_s=reels.CAPTION_GAP_S))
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

    from tce.production.creatorz.engine.creatorz_reel.foreground import ForegroundMasks

    @functools.lru_cache(maxsize=16)
    def mask(t):
        return foreground.read(frame(t))

    files = {p["id"]: p["_approved"] if isinstance(p.get("_approved"), Path) else reels.pictures_dir(source) / Path(p["file"]).name for p in pictures}
    renderer = OpeningRenderer(recipe, SIZE, frame, mask, files, (plan.get("overrides") or {}).get("accent"))
    output.parent.mkdir(exist_ok=True, parents=True)
    with ForegroundMasks() as foreground, tempfile.TemporaryDirectory(dir=output.parent) as folder:
        raw = Path(folder) / "opening.rgb"
        original = Path(folder) / "original.rgb"
        with raw.open("wb") as sink, original.open("wb") as reference:
            for idx in range(max(1, math.ceil(length * FPS))):
                t = idx / FPS
                for start, stop in windows:
                    if t < stop - start:
                        t += start
                        break
                    t -= stop - start
                base = frame(t)
                if baseline:
                    reference.write(base.convert("RGB").tobytes())
                spoken_at = replay.source_time(recipe, t) if remapped else t
                if remapped and t >= recipe["end_s"]:
                    result = frame(spoken_at)
                else:
                    result = renderer.draw(base, t)
                if spoken_at is not None and captions:
                    spoken = next((c for c in captions if c["t0"] <= spoken_at < c["t1"]), None)
                    if spoken:
                        _text(result, spoken["text"], (SIZE[0] * 0.48, SIZE[1] * 0.73),
                              SIZE[0] * 0.065, max_width=0.80, stroke=3)
                sink.write(result.convert("RGB").tobytes())
        receipt = renderer.receipt()
        if receipt.get("state") == "needs_input":
            raise ValueError(receipt.get("reason") or "The opening needs a clearer shot.")
        # Trim the source audio to the identical kept ranges. Silent videos remain silent.
        probe = media.ffprobe_path()
        has_audio = probe and _run([probe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                                    "stream=index", "-of", "csv=p=0", str(source)]).strip()
        command = [*ffbase, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIZE[0]}x{SIZE[1]}",
                   "-r", str(FPS), "-i", str(raw)]
        original_audio = []
        opening_audio = []
        if has_audio:
            filters, left = [], length
            for index, (start, stop) in enumerate(original_ranges):
                span = min(left, stop - start)
                filters.append(f"[1:a:0]atrim=start={start}:end={start+span},asetpts=PTS-STARTPTS[a{index}]")
                left -= span
                if left < 0.001:
                    break
            tags = "".join(f"[a{i}]" for i in range(len(filters)))
            filters.append(f"{tags}concat=n={len(filters)}:v=0:a=1[recorded]")
            original_audio = ["-i", str(source), "-filter_complex", ";".join(filters),
                              "-map", "0:v", "-map", "[recorded]", "-c:a", "aac", "-b:a", "256k"]
            opening_audio = original_audio
            if remapped:
                filters = [replay.audio_filter(recipe, length, keep, "[1:a:0]")]
                opening_audio = ["-i", str(source), "-filter_complex", filters[0],
                                 "-map", "0:v", "-map", "[replayvoice]", "-c:a", "aac", "-b:a", "256k"]
            events = replay.cues(recipe) if remapped else _opening_audio(hook, recipe, shots, length)
            if events:
                from tce.production.creatorz.engine.creatorz_reel.mix import SFX_DIR

                tracks = ["-i", str(source)]
                labels = ["[replayvoice]" if remapped else "[recorded]"]
                for i, (at, name, gain) in enumerate(events):
                    tracks.extend(["-i", str(Path(SFX_DIR) / f"{name}.mp3")])
                    # Match mix.run's whoosh lead and per-effect gain below the voice.
                    delay = max(0, int((at - (0.05 if name == "whoosh" else 0.0)) * 1000))
                    filters.append(f"[{i + 2}:a]aresample=48000,adelay={delay}:all=1,volume={gain - 4}dB[s{i}]")
                    labels.append(f"[s{i}]")
                filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first[outa]")
                opening_audio = [*tracks, "-filter_complex", ";".join(filters),
                                 "-map", "0:v", "-map", "[outa]", "-c:a", "aac", "-b:a", "256k"]
        temporary = Path(folder) / "opening.mp4"
        encode = ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                  "-t", str(length), "-movflags", "+faststart"]
        _run([*command, *opening_audio, *encode, str(temporary)])
        if baseline:
            reference_mp4 = Path(folder) / "original.mp4"
            reference_cmd = [str(original) if value == str(raw) else value for value in command]
            _run([*reference_cmd, *original_audio, *encode, str(reference_mp4)])
            os.replace(reference_mp4, baseline)
        os.replace(temporary, output)
    for old in sorted(output.parent.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[24:]:
        old.unlink(missing_ok=True)
