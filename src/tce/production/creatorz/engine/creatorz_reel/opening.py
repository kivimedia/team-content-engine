"""Frame compositor shared by Studio auditions, neutral examples and exported edits."""

from functools import lru_cache
from pathlib import Path
import math
import subprocess
import textwrap

from . import replay

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, ImageStat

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
    length = min(duration, float(recipe.get("end_s", 0)))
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
                    break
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
        tail = n / fps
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
        if recipe["id"] == "mistake-replay" and replay_source_audio:
            audio_graph = replay.audio_filter(recipe, duration, [(0, duration)], "[1:a:0]")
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
            self.reason = "A marked source moment is unavailable in this cut. Mark it again."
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
                if t < cue:
                    return frame
                back = ImageOps.fit(self.image, self.size, method=RESAMPLE)
                frame = Image.composite(frame, back, mask)
            else:
                words_title = (p.get("title") or word).split()
                title = (
                    " ".join(words_title[:2]).upper()
                    if hid == "outline-behind-title"
                    else word.upper()
                )
                y = h * 0.46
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
                    layer = Image.new("RGBA", self.size)
                    pen = ImageDraw.Draw(layer)
                    f = _font(w * 0.175, any("\u0590" <= c <= "\u05ff" for c in title))
                    width = pen.textlength(title, font=f)
                    if width > w * 0.89:
                        f = _font(
                            w * 0.175 * w * 0.89 / width,
                            any("\u0590" <= c <= "\u05ff" for c in title),
                        )
                    stroke = max(1, round(w * 0.0045))
                    for width, color in ((stroke + max(1, round(w * 0.004)), "#401a31"),
                                         (stroke, "#ffc1dc")):
                        pen.text(
                            (w * 0.50, y), title, font=f, anchor="mm", fill=(0, 0, 0, 0),
                            stroke_width=width, stroke_fill=color,
                        )
                    front.alpha_composite(layer)
                    if active >= 0:
                        self._card(front, words[active]["text"], 0.70)
                frame = front
        elif hid == "whip-in":
            from PIL import ImageFilter, ImageChops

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
            overlay = Image.new("RGBA", self.size, (15, 26, 41, 225))
            frame = Image.alpha_composite(frame, overlay)
            _text(frame, p["number"], (w * 0.5, h * 0.46), w * 0.28, self.accent, stroke=2)
        elif hid == "proof-pop":
            if t < cue:
                return frame
            ratio = min(1, (t - cue) * 8)
            lifted = Image.new("RGBA", self.size, "#141a26")
            upper = ImageOps.fit(
                frame, (w, round(h * 0.54)), method=RESAMPLE, centering=(0.5, 0.31)
            )
            lifted.paste(upper, (0, 0))
            pw, ph = max(1, round(w * (0.78 + 0.12 * ratio))), max(1, round(h * 0.37))
            pic = ImageOps.contain(self.image, (pw, ph), method=RESAMPLE)
            lifted.alpha_composite(
                pic, ((w - pic.width) // 2, round(h * 0.56) + (ph - pic.height) // 2)
            )
            frame = lifted
        elif hid == "punch-in":
            delta = t - cue
            if not -0.08 <= delta <= 0.67:
                return frame
            zoom = 1 + 0.22 * min(1, max(0, (delta + 0.08) * 12), max(0, (0.67 - delta) * 8))
            cw, ch = round(w / zoom), round(h / zoom)
            x, y = (w - cw) // 2, round((h - ch) * 0.35)
            frame = frame.crop((x, y, x + cw, y + ch)).resize(self.size, RESAMPLE)
        elif hid == "word-by-word":
            if active < 0:
                return frame
            self._card(
                frame, " ".join(v["text"] for v in words[max(0, active - 3) : active + 1]), 0.20
            )
        elif hid == "freeze-stamp":
            if not cue <= t < cue + 0.70:
                return frame
            held = self._reference(cue, fixed=True)
            if held is None:
                return frame
            frame = held.copy()
            self._card(frame, word.upper(), 0.28, "#a63544")
        elif hid == "bw-to-color":
            if t < max(0.2, cue):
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
                _text(out, line, (w / 2, h * (0.10 + i * 0.07)), w * 0.087, self.accent)
            frame = out
        elif hid in {"split-screen", "blind-ab"}:
            ka, kb = ("before_s", "after_s") if hid == "split-screen" else ("a_s", "b_s")
            a, b = self._reference(p[ka], fixed=True), self._reference(p[kb], fixed=True)
            if a is None or b is None:
                return frame
            comparing = t < min(1.75, p["end_s"] * 0.63)
            if hid == "blind-ab":
                winner = p.get("winner", "B")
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
                img = Image.new("RGBA", self.size)
                for i, (view, label) in enumerate(
                    (
                        (a, "Before"),
                        (b, "After"),
                    )
                ):
                    box = (w // 2 if i == 0 else w - w // 2, h)
                    img.paste(ImageOps.fit(view, box, method=RESAMPLE), (i * (w // 2), 0))
                    _text(
                        img,
                        label,
                        (w * (0.25 + i * 0.50), h * 0.23),
                        w * 0.11,
                        self.accent,
                        max_width=0.43,
                    )
                frame = img
            else:
                frame = b.copy()
                self._card(frame, "After", 0.23)
        elif hid == "comment-answer":
            frame = self._question_above_shot(frame)
        elif hid == "payoff-rewind":
            if t > 1.32:
                return frame
            pos = t if t < 0.84 else max(0, 0.84 - (t - 0.84) * 1.75)
            frame = self._reference(p["result_s"] + pos)
            if frame is None:
                return base.convert("RGBA")
            self._card(frame, "Result" if t < 0.84 else "Rewind", 0.21)
        elif hid == "mistake-replay":
            pos = replay.source_time(p, t)
            frame = self._reference(p["mistake_s"] + 0.60 if pos is None else pos)
            if frame is None:
                return base.convert("RGBA")
            self._card(
                frame, "Correction" if t >= replay.REPLAY_END else ("Replay" if t >= replay.MISTAKE_END else "Mistake"), 0.20
            )
        elif hid == "hands-sound-first":
            if t > min(1.25, p["end_s"]):
                return frame
            frame = ImageOps.fit(
                frame.crop((int(w * 0.07), int(h * 0.12), int(w * 0.93), int(h * 0.94))),
                self.size,
                method=RESAMPLE,
            )
        elif hid == "beat-the-clock":
            left = max(0, math.ceil(p["challenge_end_s"] - t))
            self._card(frame, f"{left} s", 0.18)
        else:
            drawn = False
        if drawn:
            self.frames += 1
        return frame
