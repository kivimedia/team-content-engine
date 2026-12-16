"""Frame compositor shared by Studio auditions, neutral examples and exported edits."""

from functools import lru_cache
from pathlib import Path
import math
import subprocess
import textwrap

from . import replay

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, ImageStat, ImageFilter

MASKED = {"word-behind", "background-jump", "outline-behind-title"}
FONT = Path(__file__).resolve().parent.parent / "fonts" / "Montserrat.ttf"
HEBREW_FONT = FONT.with_name("Heebo.ttf")
RESAMPLE = Image.Resampling.LANCZOS


@lru_cache(maxsize=192)
def _font(height, hebrew=False):
    font = ImageFont.truetype(str(HEBREW_FONT if hebrew else FONT), max(7, int(height)))
    try:
        axes = font.get_variation_axes()
    except OSError:
        return font
    settings = [
        max(axis["minimum"], min(650, axis["maximum"]))
        if axis["name"] == b"Weight"
        else axis["default"]
        for axis in axes
    ]
    if settings:
        font.set_variation_by_axes(settings)
    return font


def _text(frame, text, point, size, color="white", *, max_width=0.89, stroke=2):
    text = str(text).strip()
    if not text:
        return
    canvas = ImageDraw.Draw(frame)
    hebrew = any("\u0590" <= c <= "\u05ff" for c in text)
    limit = max_width * frame.width
    font = _font(size, hebrew)
    length = canvas.textlength(text, font)
    if length > limit:
        font = _font(size * limit / max(1, length), hebrew)
    canvas.text(
        point,
        text,
        font=font,
        anchor="mm",
        fill=color,
        stroke_width=max(0, round(stroke * frame.width / 540)),
        stroke_fill="#191b24",
    )


def _wrap(text, columns=26):
    return textwrap.wrap(str(text), width=columns, max_lines=3, placeholder="…") or [""]


@lru_cache(maxsize=32)
def _word_ink(title, width, height):
    layer = Image.new("RGBA", (width, height))
    _text(layer, title, (width / 2, height / 2), width * 0.175, stroke=3)
    ink = layer.getchannel("A")
    box = ink.getbbox()
    if not box:
        return None
    glyphs = ink.crop(box)
    return glyphs, box[0], round(box[1] - height / 2), ImageStat.Stat(glyphs).sum[0]


class SourceFrames:
    """One lazy reader for replay frames, independent of the main export decoder."""

    def __init__(self, path, size, fps):
        self.path, self.size, self.fps = str(path), size, fps
        self.process, self.next_index = None, -1

    def close(self):
        if self.process:
            self.process.stdout.close()
            self.process.terminate()
            self.process.wait()
            self.process = None

    def __call__(self, t):
        index = max(0, round(t * self.fps))
        if self.process is None or not self.next_index <= index < self.next_index + 6:
            self.close()
            self.process = subprocess.Popen(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-threads",
                    "1",
                    "-ss",
                    f"{index / self.fps:.5f}",
                    "-i",
                    self.path,
                    "-an",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-threads",
                    "1",
                    "-",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self.next_index = index
        length = self.size[0] * self.size[1] * 3
        while self.next_index <= index:
            data = self.process.stdout.read(length)
            if len(data) != length:
                return None
            self.next_index += 1
        return Image.frombytes("RGB", self.size, data)


def overlay_encoded(path, size, recipe, pictures, accent=None, fps=30, replay_source_audio=False):
    """Apply the same pixels to a finished silent montage while preserving its original beat track."""
    import os
    from tempfile import TemporaryDirectory
    from contextlib import closing
    from .foreground import ForegroundMasks

    path = Path(path)
    duration = float(recipe.get("duration", 0))
    remapped = replay.active(recipe)
    length = replay.prefix_end(recipe) if remapped else min(duration, float(recipe.get("end_s", 0)))
    if recipe["state"] != "ready" or length <= 0:
        return {
            "id": recipe["id"],
            "state": "needs_input",
            "reason": recipe.get("reason") or "The clip has no opening.",
            "frames": 0,
        }
    with (
        TemporaryDirectory(dir=path.parent) as folder,
        closing(SourceFrames(path, size, fps)) as refs,
        ForegroundMasks() as foreground,
    ):
        src = Path(folder) / "prefix.mp4"
        out = Path(folder) / "finished.mp4"
        now = {}

        def mask(t):
            return foreground.read(now["frame"])

        opener = OpeningRenderer(recipe, size, refs, mask, pictures, accent)
        base = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1"]
        n = max(1, math.ceil(length * fps))
        dec = subprocess.Popen(
            [
                *base,
                "-i",
                str(path),
                "-an",
                "-vf",
                f"fps={fps}",
                "-frames:v",
                str(n),
                "-pix_fmt",
                "rgb24",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "pipe:1",
            ],
            stdout=subprocess.PIPE,
        )
        enc = subprocess.Popen(
            [
                *base,
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{size[0]}x{size[1]}",
                "-r",
                str(fps),
                "-i",
                "pipe:0",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "17",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                str(src),
            ],
            stdin=subprocess.PIPE,
        )
        length_bytes = size[0] * size[1] * 3
        try:
            for i in range(n):
                frame = dec.stdout.read(length_bytes)
                if len(frame) != length_bytes:
                    if not remapped:
                        break
                    frame = bytes(length_bytes)
                now["frame"] = Image.frombytes("RGB", size, frame)
                result = opener.draw(now["frame"], i / fps)
                enc.stdin.write(result.convert("RGB").tobytes())
        finally:
            dec.stdout.close()
            enc.stdin.close()
            dec.wait()
            enc.wait()
            refs.close()
        if enc.returncode:
            raise RuntimeError("The opening could not be encoded.")
        receipt = opener.receipt()
        if receipt["state"] != "applied":
            return receipt
        tail = replay.body_start(recipe) if remapped else n / fps
        if duration - tail > 0.04:
            graph = f"[1:v]trim=start={tail:.6f},setpts=PTS-STARTPTS,setsar=1[v1];[0:v]setsar=1[v0];[v0][v1]concat=n=2:v=1:a=0[v]"
            video = [
                "-filter_complex",
                graph,
                "-map",
                "[v]",
                "-c:v",
                "libx264",
                "-crf",
                "17",
                "-preset",
                "veryfast",
                "-threads",
                "2",
            ]
        else:
            video = ["-map", "0:v", "-c:v", "copy"]
        audio = ["-map", "1:a?", "-c:a", "copy"]
        if remapped and replay_source_audio:
            audio_graph = replay.audio_filter(recipe, replay.output_duration(recipe), [(0, duration)], "[1:a:0]")
            if "-filter_complex" in video:
                video[1] += ";" + audio_graph
            else:
                video = ["-filter_complex", audio_graph, *video]
            audio = ["-map", "[replayvoice]", "-c:a", "aac", "-b:a", "256k"]
        subprocess.run(
            [
                *base,
                "-i",
                str(src),
                "-i",
                str(path),
                *video,
                *audio,
                "-movflags",
                "+faststart",
                str(out),
            ],
            capture_output=True,
            check=True,
            timeout=max(120, int(duration) * 5),
        )
        os.replace(out, path)
        return receipt


def _ease(value):
    value = min(1.0, max(0.0, value))
    return value * value * (3 - 2 * value)


def title_captions(plan, cues):
    """Keep the spoken opening legible, including across a short last edit."""
    if plan.get("state") == "ready" and plan.get("id") == "window-grow" and cues:
        # The alignment may end at the last transcribed pick while the next
        # short pick contains the audible tail of the word.
        duration = plan.get("duration", 0)
        if 0 < duration - cues[-1]["t1"] <= 0.8:
            return [*cues[:-1], dict(cues[-1], t1=duration)]
    if plan.get("id") != "outline-behind-title" or plan.get("state") != "ready":
        return cues
    words = plan.get("words") or []
    title = plan.get("title", "").split()[:2]

    def clean(token):
        return "".join(c for c in token.casefold() if c.isalnum())

    prefix = [clean(w) for w in title]
    if not all(prefix) or not prefix or [clean(w["text"]) for w in words[:len(title)]] != prefix:
        return cues
    result = []
    offset = 0
    for caption in cues:
        tokens = caption["text"].split()
        if offset == len(title) or caption["t0"] > words[offset]["e"]:
            result.append(caption)
            continue
        count = min(len(tokens), len(title) - offset)
        if [clean(w) for w in tokens[:count]] != prefix[offset:offset + count]:
            return cues
        offset += count
        if len(tokens) > count:
            start = words[offset]["s"] if offset < len(words) else words[offset - 1]["e"]
            if start < caption["t1"]:
                result.append(dict(caption, text=" ".join(tokens[count:]), t0=max(caption["t0"], start)))
    return result


def number_caption_shots(plan, shots):
    """Re-group speech either side of the amount without joining unrelated phrases."""
    times = set(plan.get("number_word_times", []))
    if not times:
        return shots
    kept = []
    for shot in shots:
        words = shot["owords"]
        marked = [i for i, w in enumerate(words) if w["s"] in times]
        if not marked:
            kept.append(shot)
            continue
        first, last = marked[0], marked[-1]
        if first:
            kept.append(dict(shot, owords=words[:first], out_out=words[first]["s"]))
        if last + 1 < len(words):
            kept.append(dict(shot, owords=words[last + 1:], out_in=words[last + 1]["s"]))
    return kept


def _word_groups(words, width):
    """Measure once, wrap at word boundaries and keep the baseline fixed."""
    hebrew = any("\u0590" <= c <= "\u05ff" for word in words for c in word["text"])
    size = round(width * 0.079)
    font = _font(size, hebrew)
    longest = max((font.getlength(v["text"]) for v in words), default=0)
    if longest > width * 0.80:
        font = _font(int(size * width * 0.80 / longest), hebrew)
    groups = []
    group = []
    for word in words:
        if len(group) >= 4 or font.getlength(" ".join([*group, word["text"]])) > width * 0.80:
            group = []
        group.append(word["text"])
        groups.append(" ".join(group))
    return font, groups


def _same_view(a, b):
    # Ignore normal tiny codec differences but protect small, meaningful changes
    # such as an amount on a receipt or a detail right against the edge.
    small = (96, 160)
    diff = ImageChops.difference(a.convert("RGB").resize(small), b.convert("RGB").resize(small))
    stats = ImageStat.Stat(diff)
    return max(stats.mean) < 3.0 and max(extent[1] for extent in stats.extrema) < 28


def _has_ab_divider(image):
    """Look for a narrow, uniform full-height separator, not a bright background."""
    w, h = image.size
    mid = w // 2
    reach = max(1, round(w * .008))
    gap = max(4, round(w * .03))
    strip = image.crop((mid - gap, 0, mid + gap + 1, h)).convert("L")

    def column(x):
        return ImageStat.Stat(strip.crop((x, 0, x + 1, h)))

    sides = [column(x).mean[0] for x in (0, gap * 2)]
    for x in range(gap - reach, gap + reach + 1):
        values = column(x)
        light = values.mean[0]
        if (light >= 205 or light <= 25) and values.stddev[0] < 24 and all(
            abs(light - side) >= 38 for side in sides
        ):
            return True
    return False


def _live_ab_badges(frame, winner, accent):
    w, h = frame.size
    pen = ImageDraw.Draw(frame)
    y = h * .112
    for label, x in (("A", w * .25), ("B", w * .75)):
        chosen = label == winner
        r = w * (.105 if chosen else .073)
        pen.rounded_rectangle((x - r, y - w * .061, x + r, y + w * .061),
                              radius=max(2, round(w * .031)),
                              fill="white" if chosen else "#142436",
                              outline=accent if chosen else "#142436", width=max(1, round(w * .006)))
        _text(frame, label, (x - w * .036 if chosen else x, y),
              w * .082, "#142436" if chosen else "white", stroke=0)
        if chosen:
            pen.line([(x + w * .012, y), (x + w * .032, y + w * .02),
                      (x + w * .073, y - w * .025)], fill="#087250",
                     width=max(2, round(w * .012)), joint="curve")


class OpeningRenderer:
    def __init__(self, recipe, size, get_frame, get_mask, pictures, accent=None):
        self.plan = dict(recipe or {})
        self.id = self.plan.get("id")
        self.size = tuple(size)
        self.w, self.h = self.size
        self.frame_at = get_frame
        self.mask_at = get_mask
        self.pictures = pictures or {}
        self.accent = tuple(accent) if isinstance(accent, (list, tuple)) else accent or "#ffe280"
        self.reason = self.plan.get("reason", "")
        self.frames = 0
        self.image = None
        self.refs = {}
        self.word_y = None
        self.background = self.last_matte = None
        self.last_matte_t = -1
        self.views_checked = False
        self.live_ab = None
        if self.id == "word-by-word":
            self.word_font, self.word_groups = _word_groups(self.plan["words"], self.w)
        self.word_headroom = False
        if self.id and self.plan.get("picture"):
            source = self.pictures.get(self.plan["picture"])
            try:
                if isinstance(source, Image.Image):
                    self.image = source.convert("RGBA")
                elif source:
                    with Image.open(source) as image:
                        self.image = ImageOps.exif_transpose(image).convert("RGBA")
            except (OSError, ValueError):
                self.image = None
            if self.image is None:
                self.reason = "The selected picture is unavailable. Attach it again."

    def receipt(self):
        state = "needs_input" if self.reason else ("applied" if self.frames else "pending")
        return {"id": self.id, "state": state, "reason": self.reason, "frames": self.frames}

    def _reference(self, t, *, fixed=False):
        key = round(t, 3)
        if fixed and key in self.refs:
            return self.refs[key]
        try:
            got = self.frame_at(max(0.0, min(t, self.plan.get("duration", t + 0.05) - 0.04)))
        except (OSError, ValueError, RuntimeError):
            got = None
        if got is None:
            self.reason = (
                "Choose a visible result or record just the finished result."
                if self.id == "payoff-rewind" else
                "A marked source moment is unavailable in this cut. Mark it again."
            )
            return None
        img = ImageOps.fit(got.convert("RGBA"), self.size, method=RESAMPLE)
        if fixed:
            self.refs[key] = img
        return img

    def _card(self, frame, words, y=0.22, fill="#192132", ink="white"):
        w, h = self.size
        lines = _wrap(words)
        lh = max(12, round(w * 0.076))
        height = lh * (len(lines) + 0.65)
        top = round(h * y - height / 2)
        ImageDraw.Draw(frame).rounded_rectangle(
            (w * 0.06, top, w * 0.94, top + height), radius=max(3, round(w * 0.025)), fill=fill
        )
        for i, line in enumerate(lines):
            _text(
                frame,
                line,
                (w * 0.5, top + lh * (0.83 + i)),
                w * 0.067,
                ink,
                max_width=0.82,
                stroke=0,
            )

    def _word_above_subject(self, title, silhouette, preferred):
        # Check the actual letters against a reduced matte. Keep a stable anchor
        # during movement and relocate it when the subject would hide the word.
        scale = min(1, 144 / self.w)
        w, h = round(self.w * scale), round(self.h * scale)
        raster = _word_ink(title, w, h)
        if not raster:
            return preferred, 0
        ink, left, offset, total = raster
        subject = silhouette.resize((w, h), Image.Resampling.BOX)
        low = max(1, round(h * 0.014) - offset)
        high = max(low, min(round(h * 0.43), h - ink.height - offset))
        favored = max(low, min(high, round(preferred * scale)))
        anchors = [self.word_y, favored, *range(low, high + 1, max(1, round(h * 0.018)))]
        best, best_hidden, error = favored, 1.0, float("inf")
        for anchor in dict.fromkeys(anchors):
            if anchor is None or not low <= anchor <= high:
                continue
            top = anchor + offset
            crop = subject.crop((left, top, left + ink.width, top + ink.height))
            hidden = ImageStat.Stat(ImageChops.multiply(ink, crop)).sum[0] / total
            if anchor in (self.word_y, favored) and 0.04 <= hidden <= 0.26:
                best, best_hidden = anchor, hidden
                break
            score = abs(hidden - 0.15) + 0.10 * abs(anchor - favored) / h
            if score < error:
                best, best_hidden, error = anchor, hidden, score
        self.word_y = best
        return best / scale, best_hidden

    def _question_above_shot(self, frame):
        """Reserve a caption strip so even an unusually framed face stays fully visible."""
        w, h = self.size
        lines = textwrap.wrap(self.plan["comment"], width=28) or [""]
        row_height = min(w * 0.078, h * 0.35 / len(lines))
        top = round(h * 0.055)
        split = round(top + len(lines) * row_height + h * 0.033)
        canvas = Image.new("RGBA", (w, h), "#15201e")
        for index, line in enumerate(lines):
            _text(canvas, line, (w / 2, top + (index + 0.5) * row_height),
                  row_height * 0.82, "#fff9ed", max_width=0.86, stroke=0)
        picture = ImageOps.contain(frame, (w, h - split), method=RESAMPLE)
        canvas.alpha_composite(picture, ((w - picture.width) // 2, split))
        return canvas

    def _blue_screen(self, frame, matte):
        """Recover holes and half-covered hairs near a matte on a uniform blue wall."""
        small = (80, max(1, round(80 * self.h / self.w)))
        mask = matte.resize(small)
        outside = mask.point(lambda v: 255 if v < 24 else 0)
        rgb = frame.resize(small, Image.Resampling.NEAREST).convert("RGB")
        if outside.histogram()[255] < small[0] * small[1] * 0.05:
            return None
        wall = tuple(ImageStat.Stat(rgb, outside).median)
        red, green, blue = wall
        if blue - red < 80 or blue - green < 32:
            return None
        delta = ImageChops.difference(rgb, Image.new("RGB", small, wall))
        r, g, b = delta.split()
        distance = ImageChops.lighter(ImageChops.lighter(r, g), b)
        hist = distance.histogram(outside)
        if sum(hist[:36]) < 0.90 * sum(hist):
            return None

        # Limit the key to the edge region. An interior blue shirt detail stays
        # opaque, even if it has exactly the same hue as the wall.
        rim = ImageOps.invert(mask).filter(ImageFilter.MaxFilter(19)).resize(self.size)
        r, g, b, a = frame.split()
        key = ImageChops.darker(
            ImageChops.subtract(b, r).point(lambda d: 255 * (d - 5) / (blue - red - 5)),
            ImageChops.subtract(b, g).point(lambda d: 380 * d / (blue - green)),
        )
        # The camera already mixed the strands with the wall. Remove that
        # contribution before adding the new plate, avoiding a second matte.
        mix = Image.composite(self.background, Image.new("RGBA", self.size, wall), key)
        channels = [ImageChops.add(c, m, offset=-v) for c, m, v in zip((r, g, b), mix.split(), wall)]
        corrected = Image.merge("RGBA", [*channels, a])
        clear = key.point(lambda d: (d - 207) * 8)
        return Image.composite(self.background, corrected, clear), rim

    def _background(self, frame, mask, t, cue):
        # Smooth only small fluctuations in the matte. A moving fingertip must
        # use the current frame, never a blended image from the previous pose.
        if self.background is None:
            self.background = ImageOps.fit(self.image, self.size, method=RESAMPLE)
        matte = mask.filter(ImageFilter.GaussianBlur(max(0.55, self.w / 850)))
        if self.last_matte is not None and 0 < t - self.last_matte_t < 0.12:
            stable = ImageChops.difference(matte, self.last_matte).point(lambda v: max(0, 80 - 2 * v))
            matte = Image.composite(self.last_matte, matte, stable)
        self.last_matte, self.last_matte_t = matte, t
        alpha = _ease(min(t - cue, self.plan["end_s"] - t) / 0.16)
        keyed = self._blue_screen(frame, matte)
        if keyed is not None:
            corrected, rim = keyed
            return Image.composite(corrected, frame, rim.point(lambda v: round(v * alpha)))
        opacity = ImageOps.invert(matte).point(lambda v: round(v * alpha))
        return Image.composite(self.background, frame, opacity)

    def _framing_backdrop(self, frame):
        """Extend the take's colors into the margins without duplicating its subject."""
        # Work on a thumbnail so blurring the background stays cheap on camera originals.
        sample = frame.convert("RGBA").resize((18, 32), Image.Resampling.BILINEAR)
        blur = sample.filter(ImageFilter.GaussianBlur(3))
        tint = Image.blend(blur, Image.new("RGBA", sample.size, "#0c1220"), 0.58)
        return tint.resize(self.size, Image.Resampling.BILINEAR)

    def _proof_pop(self, frame, t, cue):
        """Fit both complete sources and leave a clear caption band below them."""
        w, h = self.size
        if not hasattr(self, "_proof_panel"):
            # Many attached phone screenshots have a transparent border. Only trim
            # invisible pixels. Letters or other evidence can sit on any visible edge.
            box = self.image.getchannel("A").getbbox()
            if not box:
                self.reason = "The selected proof is blank. Choose a visible picture."
                return frame
            image = self.image.crop(box)
            upright = image.height > image.width
            if upright:
                # A tall phone is more legible offset below the presenter than
                # squeezed into a shallow strip beneath a cropped talking head.
                bounds = (round(w * 0.61), round(h * 0.51))
                proof = ImageOps.contain(image, bounds, method=RESAMPLE)
                inset_w = min(round(w * 0.48), round(w * 0.948) - proof.width)
                inset_h = round(h * 0.51)
                inset_x = round(w * 0.982) - inset_w
                inset_y = round(h * 0.145)
                proof_x = (inset_x - proof.width) // 2
                proof_y = round(h * 0.5) - proof.height // 2
            else:
                # A wide result belongs underneath the lifted camera at full width.
                bounds = (round(w * 0.94), round(h * 0.30))
                proof = ImageOps.contain(image, bounds, method=RESAMPLE)
                proof_x, proof_y = (w - proof.width) // 2, round(h * 0.75) - proof.height
                inset_y = round(h * 0.045)
                inset_h = proof_y - inset_y - round(h * 0.012)
                inset_w = max(1, round(w * inset_h / h))
                inset_x = (w - inset_w) // 2
            self._proof_panel = proof, proof_x, proof_y, inset_x, inset_y, inset_w, inset_h
        proof, x, y, left, top, width, height = self._proof_panel
        progress = _ease(min(1.0, (t - cue) / 0.15, (self.plan["end_s"] - t) / 0.15))
        canvas = self._framing_backdrop(frame)
        pop = 0.86 + 0.14 * progress
        image = proof if progress >= 1 else proof.resize(
            (max(1, round(proof.width * pop)), max(1, round(proof.height * pop))), RESAMPLE
        )
        canvas.alpha_composite(image, (x + (proof.width - image.width) // 2,
                                       y + (proof.height - image.height) // 2))
        # Keep the presenter's forehead, hands and phone throughout the lift.
        box = (max(1, round(w + (width - w) * progress)), max(1, round(h + (height - h) * progress)))
        inset = ImageOps.contain(frame, box, method=RESAMPLE)
        canvas.paste(inset, (round(left * progress), round(top * progress)))
        return canvas

    def _clock(self, frame, t):
        w, h = self.size
        start, end = self.plan["challenge_start_s"], self.plan["challenge_end_s"]
        remaining = max(0.0, end - t)
        # An action ending on the last sample has no frame at t == duration.
        # In that case the last frame owns zero. Never lengthen the performance.
        frame_s = self.plan.get("frame_s", 1/30)
        final_sample = end >= self.plan["duration"] - frame_s - 0.003 and end - t <= frame_s + 0.003
        if final_sample:
            remaining = 0.0
        ratio = max(0, min(1, 1 - remaining / (end - start)))
        pen = ImageDraw.Draw(frame)
        pen.rounded_rectangle((w * 0.055, h * 0.026, w * 0.91, h * 0.132),
                              radius=round(w * 0.027), fill="#142436")
        _text(frame, self.plan["target"], (w * 0.39, h * 0.068), w * 0.055, max_width=0.59, stroke=0)
        label = f"{math.ceil(remaining)} s"
        _text(frame, label, (w * 0.79, h * 0.068), w * 0.083, self.accent, max_width=0.18, stroke=0)
        x0, x1 = w * 0.089, w * 0.876
        pen.rectangle((x0, h * 0.105, x1, h * 0.116), fill="#526478")
        if ratio:
            pen.rectangle((x0, h * 0.105, x0 + ratio * (x1 - x0), h * 0.116), fill=self.accent)

    def draw(self, base, t):
        frame = base.convert("RGBA")
        p, hid = self.plan, self.id
        if not hid or self.reason or p.get("state") != "ready" or not 0 <= t < p["end_s"]:
            return frame
        w, h = self.size
        cue = float(p.get("cue_s", 0))
        word = p.get("keyword", "")
        words = p.get("words", [])
        active = max((i for i, v in enumerate(words) if v["s"] <= t), default=-1)
        drawn = True
        if hid in MASKED:
            if hid == "background-jump" and t < cue:
                return frame
            mask = self.mask_at(t) if self.mask_at else None
            if mask is None:
                self.reason = "The editor could not isolate the person. Use a clearer foreground or choose another opening."
                return frame
            mask = mask.convert("L").resize(self.size)
            silhouette = mask.point(lambda x: 255 if x > 100 else 0)
            bounds = silhouette.getbbox()
            if not bounds or silhouette.histogram()[0] < w * h * 0.01:
                self.reason = "The person could not be separated from the background. Choose a take with a visible subject."
                return frame
            if hid == "background-jump":
                frame = self._background(frame, mask, t, cue)
            else:
                words_title = (p.get("title") or word).split()
                title = (
                    " ".join(words_title[:2]).upper()
                    if hid == "outline-behind-title"
                    else word.upper()
                )
                # Keep the outlined title on the hairline. A tight shot has
                # no safe strip between the speaker's chin and captions.
                y = h * 0.076
                if hid == "word-behind":
                    if not self.word_headroom:
                        preferred = max(h * 0.17, min(h * 0.36, bounds[1] + h * 0.046))
                        y, hidden = self._word_above_subject(title, silhouette, preferred)
                        self.word_headroom = hidden > 0.32
                    if self.word_headroom:
                        # A tight close-up can fill every candidate row. Preserve
                        # the complete shot and matte, adding room for the type.
                        space = round(h * 0.115)
                        picture = ImageOps.contain(frame, (w, h - space), method=RESAMPLE)
                        pos = ((w - picture.width) // 2, space)
                        canvas = Image.new("RGBA", (w, h), "#15201e")
                        canvas.alpha_composite(picture, pos)
                        inset_mask = Image.new("L", (w, h))
                        inset_mask.paste(mask.resize(picture.size, RESAMPLE), pos)
                        frame, mask = canvas, inset_mask
                        y, _ = self._word_above_subject(title, mask, space + h * 0.018)
                back = frame.copy()
                _text(back, title, (w * 0.5, y), w * 0.175, self.accent, stroke=3)
                front = Image.composite(frame, back, mask)
                if hid == "outline-behind-title":
                    # Keep the outline legible against both bare skin and dark clothing.
                    layer = Image.new("RGBA", self.size)
                    pen = ImageDraw.Draw(layer)
                    f = _font(w * 0.175, any("\u0590" <= c <= "\u05ff" for c in title))
                    width = pen.textlength(title, font=f)
                    if width > w * 0.89:
                        f = _font(
                            w * 0.175 * w * 0.89 / width,
                            any("\u0590" <= c <= "\u05ff" for c in title),
                        )
                    stroke = max(1, round(w * 0.0055))
                    for width, color in ((stroke + max(1, round(w * 0.004)), "#401a31"),
                                         (stroke, "#fff2f9")):
                        pen.text(
                            (w * 0.50, y), title, font=f, anchor="mm", fill=(0, 0, 0, 0),
                            stroke_width=width, stroke_fill=color,
                        )
                    front.alpha_composite(layer)
                frame = front
        elif hid == "whip-in":
            delta = t - cue
            if abs(delta) > 0.18:
                return frame
            factor = max(0, 1 - abs(delta) / 0.18)
            shifted = ImageChops.offset(frame, int(w * 0.17 * factor), 0)
            frame = Image.blend(
                shifted, shifted.filter(ImageFilter.BoxBlur(max(1, w * 0.018 * factor))), 0.72
            )
        elif hid == "big-number":
            if t < cue:
                return frame
            ImageDraw.Draw(frame).rounded_rectangle(
                (w * 0.065, h * 0.607, w * 0.91, h * 0.697), radius=round(w * 0.024), fill="#112135"
            )
            _text(frame, p.get("number_label") or p["number"], (w * 0.4875, h * 0.647), w * 0.115, self.accent,
                  max_width=0.77, stroke=1)
        elif hid == "proof-pop":
            if t < cue:
                return frame
            frame = self._proof_pop(frame, t, cue)
        elif hid == "punch-in":
            delta = t - cue
            if not 0 <= delta <= 0.67:
                return frame
            zoom = 1 + 0.22 * _ease(min(delta / 0.10, (0.67 - delta) / 0.16))
            cw, ch = round(w / zoom), round(h / zoom)
            x, y = (w - cw) // 2, round((h - ch) * 0.35)
            frame = frame.crop((x, y, x + cw, y + ch)).resize(self.size, RESAMPLE)
        elif hid == "word-by-word":
            if active < 0:
                return frame
            if t > words[active]["e"] + 0.35:
                return frame
            pen = ImageDraw.Draw(frame)
            pen.rounded_rectangle((w * 0.055, h * 0.686, w * 0.916, h * 0.772),
                                  radius=round(w * 0.023), fill="#192132")
            pen.text((w * 0.485, h * 0.728), self.word_groups[active],
                     font=self.word_font, anchor="mm", fill="white")
        elif hid == "freeze-stamp":
            delta = t - cue
            length = min(0.9, p["end_s"] - cue)
            if not 0 <= delta < length:
                return frame
            # A short real freeze with a smooth video catch-up. The voice and
            # remaining timeline run continuously, including the next syllable.
            hold = 0.24
            progress = max(0, (delta - hold) / (length - hold))
            pos = cue + max(0, delta - hold) + hold * _ease(progress)
            held = self._reference(pos, fixed=delta <= hold)
            if held is None:
                return frame
            frame = held.copy()
            self._card(frame, word.upper(), 0.16, "#a63544")
        elif hid == "bw-to-color":
            if t < cue:
                frame = ImageOps.grayscale(frame).convert("RGBA")
            else:
                return frame
        elif hid == "window-grow":
            progress = min(1, (active + 1) / max(2, min(7, len(words))))
            if progress >= 1:
                return frame
            shrink = 0.36 + 0.62 * progress
            rw, rh = max(4, round(w * shrink)), max(4, round(h * shrink))
            inset = ImageOps.fit(frame, (rw, rh), method=RESAMPLE)
            alpha = Image.new("L", (rw, rh))
            ImageDraw.Draw(alpha).rounded_rectangle(
                (0, 0, rw - 1, rh - 1), radius=max(2, round(rw * 0.085)), fill=255
            )
            out = Image.new("RGBA", self.size, "black")
            out.paste(inset, ((w - rw) // 2, min(h - rh, round(h * 0.57 - rh / 2))), alpha)
            for i, line in enumerate(_wrap(p.get("title", ""), 17)[:2]):
                if h * (0.15 + i * 0.07) < (h - rh) / 2:
                    _text(out, line, (w / 2, h * (0.10 + i * 0.07)), w * 0.087, self.accent)
            frame = out
        elif hid in {"split-screen", "blind-ab"}:
            ka, kb = ("before_s", "after_s") if hid == "split-screen" else ("a_s", "b_s")
            a, b = self._reference(p[ka], fixed=True), self._reference(p[kb], fixed=True)
            if a is None or b is None:
                return frame
            if hid == "split-screen" and not self.views_checked:
                self.views_checked = True
                if _same_view(a, b):
                    self.reason = "Both views show the same frame. Pick a different After or record just that view."
                    return frame
            display = p["end_s"]
            if hid == "split-screen" and words:
                # If the camera has a quiet lead, fit the two stills into that
                # lead. A frozen After must not mouth the live introduction.
                voice_at = words[0]["s"]
                if 1.35 <= voice_at < display:
                    display = voice_at
                    if t >= display:
                        return frame
            comparing = t < min(1.75, display * 0.63)
            if hid == "blind-ab":
                winner = p.get("winner", "B")
                if self.live_ab is None:
                    self.live_ab = _has_ab_divider(a) and _has_ab_divider(b)
                if self.live_ab:
                    # These are already two synchronized views. Draw directly
                    # on this frame so the speaking side stays on its own clock.
                    reveal = p.get("ab_reveal_s", min(1.75, display * .63))
                    _live_ab_badges(frame, winner if t >= reveal else None, self.accent)
                    self.frames += 1
                    return frame
                if t >= 3.0:
                    return frame
                panels = [(a, "A"), (b, "B")] if comparing else [(a if winner == "A" else b, winner)]
                # A baked caption or the actual evidence may sit against either
                # edge. Fit each full source frame and put its label outside it.
                frame = Image.new("RGBA", self.size, "#171e22")
                gap = max(1, round(w * 0.012))
                header = max(1, round(w * 0.16))
                width = max(1, (w - gap * (len(panels) + 1)) // len(panels))
                for i, (view, label) in enumerate(panels):
                    panel = ImageOps.contain(view, (width, max(1, h - header - gap * 2)), method=RESAMPLE)
                    x = gap + i * (width + gap)
                    top = max(0, (h - panel.height - header) // 2)
                    _text(frame, label, (x + width / 2, top + header / 2), w * 0.085, self.accent)
                    frame.paste(panel, (x + (width - panel.width) // 2, top + header))
            elif comparing:
                gap = max(2, round(w * 0.012))
                width = max(1, (w - 3 * gap) // 2)
                # Center both stills with their labels as one unit during a
                # quiet lead. Leave space below if speech starts on the board.
                quiet = not words or words[0]["s"] >= min(1.75, display * 0.63)
                canvas_h = h if quiet else round(h * 0.79)
                header = round(h * 0.09)
                frame = self._framing_backdrop(a)
                for i, (view, label) in enumerate(((a, "Before"), (b, "After"))):
                    panel = ImageOps.contain(view, (width, round(h * 0.5)), method=RESAMPLE)
                    x = gap + i * (width + gap)
                    y = (canvas_h - panel.height + header) // 2
                    _text(frame, label, (x + width / 2, y - header / 2), w * 0.077,
                          self.accent, max_width=0.42, stroke=0)
                    frame.paste(panel, (x + (width - panel.width) // 2, y))
            else:
                frame = b.copy()
        elif hid == "comment-answer":
            frame = self._question_above_shot(frame)
        elif hid == "payoff-rewind":
            pos = replay.result_time(p, t)
            frame = self._reference(pos, fixed=pos >= p["duration"] - 0.04)
            if frame is None:
                return base.convert("RGBA")
            frame = frame.copy()
            self._card(frame, "Result" if t < replay.RESULT_END else "Rewind", 0.086)
        elif hid == "mistake-replay":
            pos = replay.source_time(p, t)
            freeze = p["mistake_s"] + max(0, replay.mistake_end(p) - 0.04)
            frame = self._reference(freeze if pos is None else pos, fixed=pos is None)
            if frame is None:
                return base.convert("RGBA")
            frame = frame.copy()
            self._card(frame, "Mistake" if t < replay.hold_end(p) else "Replay", 0.16)
        elif hid == "hands-sound-first":
            if t > min(1.25, p["end_s"]):
                return frame
            frame = ImageOps.fit(
                frame.crop((int(w * 0.07), int(h * 0.12), int(w * 0.93), int(h * 0.94))),
                self.size,
                method=RESAMPLE,
            )
        elif hid == "beat-the-clock":
            if t < p["challenge_start_s"]:
                return frame
            self._clock(frame, t)
        else:
            drawn = False
        if drawn:
            self.frames += 1
        return frame
