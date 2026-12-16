"""Build Hook Studio's examples from the original pinwheel artwork and its in-file soundtrack."""

import argparse
import json
import math
from functools import lru_cache
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image, ImageFilter, ImageOps

from tce.hooks import edit_open
from tce.hooks.catalog import HOOKS
from tce.production.creatorz.engine.creatorz_reel import compose_plan, replay
from tce.production.creatorz.engine.creatorz_reel.mix import SFX_DIR
from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer, _text, title_captions, number_caption_shots

SIZE = (360, 640)
FPS = 24
DURATION = 4.5
ASSETS = Path(__file__).resolve().with_name("studio_demo_assets")
HOOKS_DIR = Path(__file__).resolve().parents[1] / "src/tce/hooks"
PIVOT = (490, 570)
HEAD_RADIUS = 673
SCALE = Image.Resampling.LANCZOS


def parts():
    with Image.open(ASSETS / "pinwheel.webp") as artwork:
        photo = artwork.convert("RGBA")
    # Separate the visible wood from the paper at their actual join. Keep all
    # paper, including the orange blade hanging below the top of the shaft.
    head = photo.copy()
    pixels = head.load()
    for y in range(785, head.height):
        for x in range(453, 536):
            r, g, b, alpha = pixels[x, y]
            if g > r * 0.51 or y > 900:
                pixels[x, y] = (r, g, b, 0)
    cx, cy = PIVOT
    head = head.crop((cx - HEAD_RADIUS, cy - HEAD_RADIUS, cx + HEAD_RADIUS, cy + HEAD_RADIUS))
    shaft = photo.crop((465, 912, 529, 1509))
    return head, shaft


def backdrop(warm=False):
    w, h = SIZE
    # A smooth studio sweep with a soft diagonal window shadow.
    small = Image.new("RGB", (90, 160))
    for y in range(small.height):
        for x in range(small.width):
            u, v = x / 89, y / 159
            light = 1.0 - min(1.0, math.hypot(u - 0.20, (v - 0.20) * 0.82) * 0.80)
            shade = 0.045 * math.exp(-(((u + 0.7 * v - 1.10) / 0.075) ** 2))
            a, b = ((166, 114, 98), (251, 223, 189)) if warm else ((120, 151, 137), (238, 239, 210))
            small.putpixel(
                (x, y), tuple(round(lo + (hi - lo) * (light - shade)) for lo, hi in zip(a, b))
            )
    return small.resize((w, h), Image.Resampling.BICUBIC).convert("RGBA")


class Pinwheel:
    def __init__(self):
        self.head, self.shaft = parts()
        self.background = backdrop()

    @lru_cache(maxsize=120)
    def layers(self, index):
        t = index / FPS
        if t < 1.50:
            scale = 0.267 + t * 0.018
            x, y = 177 + t * 3.5, 282 + t * 3
            angle = -2 + 5 * math.sin(t * 7) * math.exp(-1.8 * t)
        elif t < 2.63:
            scale = 0.67 + (t - 1.50) * 0.045
            x, y = 151 - (t - 1.50) * 4, 323
            angle = -2
        else:
            u = t - 2.63
            scale = 0.252 + min(u, 1.8) * 0.007
            x, y = 178, 274
            angle = -2 - 155 * (u - 0.35 * (1 - math.exp(-u / 0.35)))
        x, y = round(x), round(y)
        width = max(1, round(HEAD_RADIUS * 2 * scale))
        rotor = self.head.resize((width, width), SCALE)
        rotor = rotor.rotate(angle, resample=Image.Resampling.BICUBIC)
        prop = Image.new("RGBA", SIZE)
        pole = self.shaft.resize((max(1, round(64 * scale)), max(1, round(1060 * scale))), SCALE)
        prop.alpha_composite(pole, (x - round(25 * scale), y))
        prop.alpha_composite(rotor, (x - width // 2, y - width // 2))
        alpha = prop.getchannel("A")
        scene = self.background.copy()
        shadow = Image.new("RGBA", SIZE, (24, 41, 35, 0))
        shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(12)).point(lambda a: round(a * 0.14)))
        scene.alpha_composite(shadow, (13, 14))
        scene.alpha_composite(prop)
        return scene, alpha

    def frame(self, t):
        return self.layers(max(0, min(round(t * FPS), round(DURATION * FPS) - 1)))[0]

    def mask(self, t):
        return self.layers(max(0, min(round(t * FPS), round(DURATION * FPS) - 1)))[1]


def encode(path, draw, plan=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temporary:
        encoded = Path(temporary) / "finished.mp4"
        _write_frames(encoded, draw, plan)
        encoded.replace(path)


def _write_frames(path, draw, plan):
    duration = DURATION
    inputs = ["-i", str(ASSETS / "narration.wav"), "-i", str(ASSETS / "paper-flutter.wav")]
    audio = f"[1:a][2:a]amix=inputs=2:duration=longest:normalize=0,apad=whole_dur={DURATION}[a]"
    if plan and replay.active(plan):
        # The original picture and soundtrack are local, owned demo material.
        # Read them on the same edit clock used by Studio preview and export.
        duration = replay.output_duration(plan)
        inputs = ["-i", str(HOOKS_DIR / "studio_source/pinwheel.mp4")]
        audio = replay.audio_filter(plan, duration, [(0, DURATION)], "[1:a:0]")
    if plan and (replay.active(plan) or plan["id"] == "big-number"):
        effects = replay.cues(plan)
        tracks = ["[replayvoice]"]
        if plan["id"] == "big-number":
            effects = [(plan["cue_s"], "flash", -8), (plan["cue_s"], "ding", -5)]
            audio = audio.replace("[a]", "[narration]")
            tracks = ["[narration]"]
        first_input = inputs.count("-i") + 1
        for number, (at, name, gain) in enumerate(effects):
            inputs += ["-i", str(Path(SFX_DIR) / f"{name}.mp3")]
            delay = max(0, round((at - (0.05 if name == "whoosh" else 0)) * 1000))
            audio += f";[{number + first_input}:a]adelay={delay}:all=1,volume={gain - 4}dB[cue{number}]"
            tracks.append(f"[cue{number}]")
        audio += f";{''.join(tracks)}amix=inputs={len(tracks)}:duration=first:normalize=0[a]"

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{SIZE[0]}x{SIZE[1]}",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        *inputs,
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        audio,
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-t",
        str(duration),
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "21",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(path),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as process:
        for index in range(round(duration * FPS)):
            process.stdin.write(draw(index / FPS).convert("RGB").tobytes())
        process.stdin.close()
        if process.wait() != 0:
            raise RuntimeError(f"Failed to encode {path.name}")


def _example_frame(renderer, scene, captions, t):
    plan = renderer.plan
    source_at = replay.source_time(plan, t) if replay.active(plan) else t
    frame = renderer.draw(scene.frame(t if source_at is None else source_at), t)
    if source_at is not None:
        cue = next((c for c in captions if c["t0"] <= source_at < c["t1"]), None)
        if cue:
            _text(frame, cue["text"], (SIZE[0] * 0.48, SIZE[1] * 0.73),
                  SIZE[0] * 0.065, max_width=0.8, stroke=3)
    return frame


def render(selected=()):
    scene = Pinwheel()
    words = json.loads((ASSETS / "words.json").read_text(encoding="utf-8"))
    shots = [
        {
            "pick": 1,
            "out_in": 0,
            "out_out": DURATION,
            "text": " ".join(w["text"] for w in words),
            "owords": words,
        }
    ]
    inputs = {
        "title": "Paper pinwheel",
        "keyword": "folded",
        "keyword_occurrence": 1,
        "target": "Make it spin",
        "setup_s": 0,
        "proof_picture": "pivot",
        "background_picture": "peach",
        "comment": "What makes this pinwheel spin?",
        "result_s": 2.68,
        "a_s": 1.65,
        "b_s": 3.18,
        "winner": "B",
        "mistake_s": 0.13,
        "correction_s": 1.599,
        "action_s": 0,
        "original_action_audio": True,
        "challenge_start_s": 0,
        "challenge_end_s": 2.95,
        "before_s": 1.65,
        "after_s": 3.18,
    }
    pictures = {
        "pivot": ImageOps.fit(scene.frame(1.75), (320, 235), centering=(0.4, 0.5)),
        "peach": backdrop(warm=True),
    }
    if not selected:
        encode(HOOKS_DIR / "studio_source/pinwheel.mp4", scene.frame)
    for hook in HOOKS:
        if selected and hook.id not in selected:
            continue
        details = dict(inputs)
        if hook.id in {"punch-in", "freeze-stamp", "background-jump", "bw-to-color"}:
            details["keyword"] = "blades"
        if hook.id == "outline-behind-title":
            details["title"] = "Four folded"
        plan = edit_open.recipe(hook, shots, [{"id": k} for k in pictures], details)
        plan["frame_s"] = 1 / FPS
        if plan["state"] != "ready":
            raise ValueError(f"{hook.id}: {plan['reason']}")
        renderer = OpeningRenderer(plan, SIZE, scene.frame, scene.mask, pictures, "#ffe593")
        captions = []
        if hook.id == "big-number":
            # The three spoken phrases in words.json start with capitals.
            # Removing the number must not pull "One" into "folded blades".
            anchors = [
                {"text": word["text"], "from_edit_s": word["s"], "edit_s": word["s"]}
                for word in words if word["text"][:1].isupper()
            ]
            captions = compose_plan.captions(number_caption_shots(plan, shots), gap_s=0.24, anchors=anchors)
        if replay.active(plan) or hook.id in {"outline-behind-title", "split-screen"}:
            grouped = replay.split_shots(plan, shots) if replay.active(plan) else shots
            captions = title_captions(plan, compose_plan.captions(grouped, gap_s=0.24))
        encode(
            HOOKS_DIR / "studio_demos" / f"{hook.id}.mp4",
            lambda t: _example_frame(renderer, scene, captions, t),
            plan,
        )
        receipt = renderer.receipt()
        if receipt["state"] != "applied":
            raise ValueError(f"{hook.id}: {receipt['reason']}")
        print(f"{hook.id}: applied on {receipt['frames']} frames", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hooks", nargs="+", choices=[h.id for h in HOOKS], default=())
    render(parser.parse_args().hooks)
