"""Assemble guided takes in story order without a writer, a network call or a music license.

A single local FFmpeg pass encodes picture and sound. Each script and graphic cue is timed
inside its own take. No user-supplied text, file name or expression goes into a filter.
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
import threading
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tce.hooks import story_boards as boards

FPS = 30
SIZE = boards.SIZE
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"
LOCAL = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS]
Progress = Callable[[int, str], None]


@dataclass(frozen=True)
class Clip:
    path: Path
    start: float
    duration: float
    audio: bool
    peaks: tuple[int, ...] = ()


@dataclass(frozen=True)
class Scene:
    line: int
    frames: int
    voice: str = ""
    views: tuple[str, ...] = ()
    mode: str = "line"
    active: int = 0

    @property
    def seconds(self):
        return self.frames / FPS


def _read(args):
    try:
        return subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=35
        ).stdout
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        raise ValueError("This take could not be read. Record it again.") from error


def _probe(path, step):
    # MediaRecorder's streaming WebM often has neither format.duration nor stream.duration.
    # Read the actual packet times. Account for nonzero start times and B-frame reordering.
    info = json.loads(
        _read(
            [
                "ffprobe",
                "-v",
                "error",
                *LOCAL,
                "-read_intervals",
                "%+122",
                "-show_entries",
                "packet=stream_index,pts_time,duration_time:stream=index,codec_type,width,height",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    streams = info.get("streams", [])
    video = next((v for v in streams if v["codec_type"] == "video"), None)
    sound = any(v["codec_type"] == "audio" for v in streams)
    if not video or not 0 < video.get("width", 0) * video.get("height", 0) <= 4096 * 4096:
        raise ValueError("The take needs a picture from your camera.")
    packets = [
        p
        for p in info.get("packets", [])
        if p["stream_index"] == video["index"] and "pts_time" in p
    ]
    if not packets:
        raise ValueError("There is no picture in this take.")
    end = max(float(p["pts_time"]) + float(p.get("duration_time", 1 / FPS)) for p in packets)
    duration = end - min(float(p["pts_time"]) for p in packets)
    if not 0.1 <= duration <= 120:
        raise ValueError("Record a take between one second and two minutes.")
    if step["kind"] != "speech" and not step.get("sound"):
        return Clip(path, 0, duration, sound)
    if not sound:
        raise ValueError(
            "No microphone track was found. Check the microphone and retake this part."
        )
    raw = _read(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            *LOCAL,
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-t",
            "121",
            "-ar",
            "8000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "-",
        ]
    )
    audio = array("h", raw)
    # Quiet gaps inside a sentence are deliberate. Trim only the head and tail, with handles.
    peaks = tuple(max(map(abs, audio[n : n + 160])) for n in range(0, len(audio), 160))
    floor = min(175, max(28, max(peaks, default=0) // 160))
    audible = [i for i, p in enumerate(peaks) if p >= floor]
    if not audible:
        raise ValueError("This take is silent. Check your microphone and record this part again.")
    head = max(0, audible[0] - 6)
    tail = min(len(peaks), audible[-1] + 10)
    return Clip(path, head * 0.02, max(0.1, (tail - head) * 0.02), True, peaks[head:tail])


def _timeline(fmt, clips):
    """Map the camera's capture order to the edit, including blind sound reveals."""
    style = fmt["id"]
    speech = {s["line_index"]: s["id"] for s in fmt["steps"] if s["kind"] == "speech"}

    def frames(d):
        return max(1, math.ceil(d * FPS))

    scenes = []
    if style == "handshake":
        scenes.append(Scene(-1, frames(clips["shot-1"].duration), views=("shot-1",), mode="lead"))
    for i in range(len(fmt["lines"])):
        key = speech[i]
        duration = clips[key].duration
        views = (key,)
        active = 0
        if style == "old-vs-new":
            views = (speech[i // 2 * 2], speech[i // 2 * 2 + 1])
            active = i % 2
        elif style == "three-roles":
            views = (speech[1], speech[i if i in (0, 2) else 2], speech[3])
            active = i - 1 if i else 1
        elif style == "three-tests" and i:
            views = (f"shot-{i}",)
        elif style in {"show-the-kit", "mystery-pockets"}:
            views = (f"shot-{i + 1}",)
        elif style == "guess-by-sound" and i:
            clue = f"shot-{i}"
            scenes.append(Scene(i, frames(clips[clue].duration + 0.38), voice=clue, mode="sound"))
            views = (clue,)
        elif style in {"parallel-race", "doorway"}:
            views = ()  # The continuous picture is shared by all voice-over scenes.
        if views and views[0].startswith("shot-"):
            duration = max(duration, clips[views[0]].duration)
        durations = {
            ("guess-a-b", 2): 2,
            ("missing-letters", 2): 2,
            ("escalation", 2): 0.55,
            ("doorway", 1): 0.45,
            ("tournament", 3): 1,
            ("show-the-kit", 3): 1,
            ("good-better-best", 3): 1,
            ("three-intervals", 3): 1,
            ("doorway", 3): 0.85,
            ("parallel-race", 3): 0.6,
        }
        duration += durations.get((style, i), 0)
        scenes.append(Scene(i, frames(duration), key, views, active=active))
    if style == "two-role-sale":
        scenes.append(
            Scene(
                -1,
                frames(min(1.6, clips["reaction"].duration)),
                views=("reaction",),
                mode="reaction",
            )
        )
    if style == "numbered-list":
        scenes.append(Scene(5, frames(3.0), mode="checklist"))
    if style == "five-openings":
        scenes.append(Scene(5, frames(1.4), views=(speech[5],), mode="vote"))
    return scenes


def _anchor(peaks, fraction):
    # Snap a text cue to a nearby pause, without reordering two adjacent cues.
    if not peaks or fraction <= 0:
        return 0.0
    pivot = int(len(peaks) * fraction)
    radius = min(9, int(len(peaks) * 0.066))
    region = range(max(0, pivot - radius), min(len(peaks), pivot + radius + 1))
    idx = min(region, key=lambda n: (sum(peaks[max(0, n - 2) : n + 1]), abs(n - pivot)))
    return idx * 0.02


def _graphics(folder, fmt, scenes, clips, progress):
    """Store sparse RGBA keyframes only. FFmpeg holds each until the next timestamp."""
    manifest = ["ffconcat version 1.0"]
    previous = 0
    offset = 0
    count = 0
    for n, scene in enumerate(scenes):
        progress(
            18 + int(23 * n / len(scenes)), f"Placing graphics for shot {n + 1} of {len(scenes)}"
        )
        events = {0: (0.0, "")}
        if scene.mode == "line":
            i = scene.line
            voice = clips[scene.voice]
            pages = dict(boards.caption_pages(fmt["lines"][i]))
            cues = set(boards.changes(fmt["id"], i))
            if fmt["id"] == "numbered-list" and i:
                pages = {}
            cue_frame = -1
            for fraction in sorted(set(pages) | cues | {0.0}):
                at = _anchor(voice.peaks, fraction) if voice.peaks else voice.duration * fraction
                cue_frame = min(scene.frames - 1, max(cue_frame + 1, round(at * FPS)))
                text = next((s for f, s in reversed(list(pages.items())) if f <= fraction), "")
                events[cue_frame] = (fraction, text)
            if scene.seconds - voice.duration >= 0.45:
                events[min(scene.frames - 1, math.ceil(voice.duration * FPS))] = (1.0, "")
        for pos, (fraction, text) in sorted(events.items()):
            if count:
                manifest.append(f"duration {(offset + pos - previous) / FPS:.7f}")
            previous = offset + pos
            image = boards.draw(fmt, scene.line, fraction, text, scene.mode)
            if image.size != SIZE:
                image = image.resize(SIZE)
            name = f"cue{count:04d}.png"
            image.save(folder / name, compress_level=1)
            manifest.append(f"file {name}")
            count += 1
        offset += scene.frames
    manifest.extend([f"duration {(offset - previous) / FPS:.7f}", f"file {name}"])
    (folder / "graphics.ffconcat").write_text("\n".join(manifest) + "\n", encoding="ascii")


def _graph(style, clips, scenes):
    """Render each camera once. Composite the active role and freeze the listening roles."""
    graph = []
    sources = {k: n for n, k in enumerate(clips)}
    w, h = SIZE
    total = sum(s.frames for s in scenes)
    norm = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,format=yuv420p"
    )

    def picture(key, frames, out, *, frozen=False, crop="", clock="PTS"):
        c = clips[key]
        start = c.start + (max(0.0, c.duration - 0.12) if frozen else 0)
        still = ",trim=end_frame=1" if frozen else ""
        graph.append(
            f"[{sources[key]}:v:0]setpts=PTS-STARTPTS,trim=start={start:.5f},setpts=PTS-STARTPTS,"
            f"setpts='{clock}',fps={FPS},"
            f"{norm}{crop}{still},tpad=stop_mode=clone:stop={frames},trim=end_frame={frames},"
            f"setpts=N/({FPS}*TB),settb=AVTB[{out}]"
        )

    def multi(keys, frames, out, active=None):
        cell = w // len(keys)
        pieces = []
        for j, key in enumerate(keys):
            side = out + str(j)
            picture(
                key,
                frames,
                side,
                frozen=active is not None and active != j,
                crop=f",crop={cell}:{h}:{cell * j}:0",
            )
            pieces.append(f"[{side}]")
        graph.append("".join(pieces) + f"hstack=inputs={len(keys)}:shortest=1[{out}]")

    def audio(key, length, gain=1.0):
        c = clips[key]
        return (
            f"[{sources[key]}:a:0]asetpts=PTS-STARTPTS,atrim=start={c.start:.5f}:duration={c.duration:.5f},"
            f"asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad,atrim=end_sample={length},asetpts=N/SR/TB,volume={gain},"
            f"afade=t=in:d=0.008,afade=t=out:st={max(0, min(length / 48000, c.duration) - 0.018):.5f}:d=0.018"
        )

    for n, s in enumerate(scenes):
        samples = s.frames * (48000 // FPS)
        if not s.voice:
            graph.append(
                f"anullsrc=r=48000:cl=stereo,atrim=end_sample={samples},aformat=sample_fmts=fltp[a{n}]"
            )
        elif style == "mystery-pockets" and clips[s.views[0]].audio:
            graph.append(audio(s.voice, samples) + f"[speech{n}]")
            graph.append(audio(s.views[0], samples, 0.26) + f"[ambient{n}]")
            graph.append(f"[speech{n}][ambient{n}]amix=inputs=2:normalize=0:duration=first[a{n}]")
        else:
            graph.append(audio(s.voice, samples) + f"[a{n}]")
        if len(s.views) > 1:
            multi(s.views, s.frames, f"v{n}", s.active)
        elif s.views:
            zoom = (
                f",scale={w * 12 // 10}:{h * 12 // 10},crop={w}:{h}"
                if style == "deny-the-action" and n == 0
                else ""
            )
            picture(s.views[0], s.frames, f"v{n}", frozen=s.mode == "vote", crop=zoom)
        elif s.mode in {"sound", "checklist"}:
            graph.append(
                f"color=size={w}x{h}:rate={FPS}:color=black,trim=end_frame={s.frames},settb=AVTB[v{n}]"
            )

    if style == "parallel-race":
        multi(("shot-1", "shot-2"), total, "main")
    elif style == "doorway":
        # Fit a continuous walk around its midpoint. The unbroken shot crosses the door
        # just as the third spoken line begins, regardless of reading speed.
        mid = clips["shot-1"].duration / 2
        split = sum(s.seconds for s in scenes[:2])
        clock = (
            f"if(lt(T,{mid}),PTS*{split / mid:.7f},"
            f"{split}/TB+(PTS-{mid}/TB)*{(total / FPS - split) / mid:.7f})"
        )
        picture("shot-1", total, "main", clock=clock)
    else:
        graph.append(
            "".join(f"[v{i}]" for i in range(len(scenes))) + f"concat=n={len(scenes)}:v=1:a=0[main]"
        )
    graph.append(
        "".join(f"[a{i}]" for i in range(len(scenes))) + f"concat=n={len(scenes)}:v=0:a=1[voice]"
    )
    graph.append(f"[{len(clips)}:v]format=rgba[graphics]")
    graph.append(f"[main]fps={FPS},setpts=N/({FPS}*TB)[base]")
    graph.append("[base][graphics]overlay=0:0:eof_action=repeat:format=yuv420[out]")
    return ";\n".join(graph)


def _encode(folder, clips, scenes, progress):
    # Generated manifests are inside a private temporary directory on the output volume.
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-filter_complex_threads",
        "2",
    ]
    for clip in clips.values():
        argv += [*LOCAL, "-threads", "2", "-i", str(clip.path)]
    duration = sum(s.frames for s in scenes) / FPS
    argv += [
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        "graphics.ffconcat",
        "-filter_complex_script",
        "story.ffscript",
        "-map",
        "[out]",
        "-map",
        "[voice]",
        "-t",
        f"{duration:.6f}",
        "-r",
        str(FPS),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-threads",
        "4",
        "-crf",
        "18",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        "export.mp4",
    ]
    progress(42, "Combining picture, captions and original audio")
    with subprocess.Popen(
        argv,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=None,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as proc:
        watchdog = threading.Timer(600, proc.kill)
        watchdog.start()
        try:
            for line in proc.stdout:
                if line.startswith("out_time_us=") and line[12:].strip().isdigit():
                    sec = min(duration, int(line[12:].strip()) / 1e6)
                    progress(
                        42 + int(54 * sec / duration),
                        f"Encoding {sec:.0f} of {duration:.0f} seconds",
                    )
            if proc.wait():
                raise RuntimeError("The story edit failed. Check the recording format and retry.")
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()


def render_story(
    format: dict, takes: dict[str, Path], output: Path, progress: Progress
) -> list[str]:
    """Write a playable H.264/AAC portrait video atomically. Run in a worker thread."""
    steps = [s for s in format["steps"] if s["kind"] != "action"]
    if not steps or any(s["id"] not in takes for s in steps):
        raise ValueError("Finish all the recording steps before editing.")
    warnings = ["Captions follow your script. Check the wording and timing against your recording."]
    if format["id"] == "numbered-list":
        boards.checklist(format["lines"])
        warnings.append(
            "The script has 25 distinct items. Listen back for skipped or repeated items."
        )
    clips = {}
    for i, s in enumerate(steps):
        progress(1 + int(16 * i / len(steps)), f"Checking recording {i + 1} of {len(steps)}")
        key = s["id"]
        try:
            clips[key] = _probe(Path(takes[key]).resolve(), s)
        except ValueError as exc:
            raise ValueError(f"{s.get('label') or key}. {exc}") from exc
    scenes = _timeline(format, clips)
    expected = sum(s.frames for s in scenes) / FPS
    if expected > 300:
        raise ValueError("Shorten your recordings to keep the finished video under five minutes.")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".story-") as name:
        folder = Path(name)
        _graphics(folder, format, scenes, clips, progress)
        (folder / "story.ffscript").write_text(
            _graph(format["id"], clips, scenes), encoding="ascii"
        )
        _encode(folder, clips, scenes, progress)
        progress(97, "Checking the finished picture and audio")
        path = folder / "export.mp4"
        info = json.loads(
            _read(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_name,width,height,duration",
                    "-of",
                    "json",
                    str(path),
                ]
            )
        )
        streams = {s["codec_name"]: s for s in info.get("streams", [])}
        if (
            not {"h264", "aac"} <= streams.keys()
            or (streams["h264"]["width"], streams["h264"]["height"]) != SIZE
            or any(abs(float(s["duration"]) - expected) > 0.12 for s in streams.values())
        ):
            raise RuntimeError("The finished video is incomplete. Keep the takes and try again.")
        path.replace(output)
    return warnings
