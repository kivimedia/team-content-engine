"""Build Hook Studio's examples from the original pinwheel artwork and its in-file soundtrack."""

import json
import math
from functools import lru_cache
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image, ImageFilter, ImageOps

from tce.hooks import edit_open
from tce.hooks.catalog import HOOKS
from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer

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


def encode(path, draw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temporary:
        encoded = Path(temporary) / "finished.mp4"
        _write_frames(encoded, draw)
        encoded.replace(path)


def _write_frames(path, draw):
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
        "-i",
        str(ASSETS / "narration.wav"),
        "-i",
        str(ASSETS / "paper-flutter.wav"),
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        f"[1:a][2:a]amix=inputs=2:duration=longest:normalize=0,apad=whole_dur={DURATION}[a]",
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-t",
        str(DURATION),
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
        for index in range(round(DURATION * FPS)):
            process.stdin.write(draw(index / FPS).convert("RGB").tobytes())
        process.stdin.close()
        if process.wait() != 0:
            raise RuntimeError(f"Failed to encode {path.name}")


def render():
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
        "proof_picture": "pivot",
        "background_picture": "peach",
        "comment": "What makes this pinwheel spin?",
        "result_s": 2.68,
        "a_s": 1.65,
        "b_s": 3.18,
        "winner": "B",
        "mistake_s": 0.13,
        "correction_s": 2.66,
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
    encode(HOOKS_DIR / "studio_source/pinwheel.mp4", scene.frame)
    for hook in HOOKS:
        plan = edit_open.recipe(hook, shots, [{"id": k} for k in pictures], inputs)
        if plan["state"] != "ready":
            raise ValueError(f"{hook.id}: {plan['reason']}")
        renderer = OpeningRenderer(plan, SIZE, scene.frame, scene.mask, pictures, "#ffe593")
        encode(
            HOOKS_DIR / "studio_demos" / f"{hook.id}.mp4",
            lambda t: renderer.draw(scene.frame(t), t),
        )
        receipt = renderer.receipt()
        if receipt["state"] != "applied":
            raise ValueError(f"{hook.id}: {receipt['reason']}")
        print(f"{hook.id}: applied on {receipt['frames']} frames", flush=True)


if __name__ == "__main__":
    render()
