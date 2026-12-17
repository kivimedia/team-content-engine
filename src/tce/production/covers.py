"""A cover for every edited video, with its topic hook on it, in a style that varies.

15-Dec QC call (Ziv): "make the cover / featured image show a visual or topic hook for
every video, like the inspiration channel"; 17-Dec (Angel): "they need to vary". The five
styles come from the channels he pointed to:

- face_headline: a frame of him, the topic as a big headline, its key word in his color
  (Vil Vas, "AI just created the gold rush").
- label_bar: a frame of him under a rounded colored bar that carries the topic
  (TJ Digital's reels).
- dark_keyword: a dark grid, the key word huge, a small rounded tile of him and a tilted
  stamp (Vil Vas, "This new AI ... NEW").
- big_number: a dark card with the topic's number, when the topic has one (Vil Vas,
  "5,896+ connectors").
- caption_sticker: a frame of him with two bold caption lines in two colors and a
  hand-written sticker (Alex Cattoni).

Covers rotate: a new cover never repeats the style of the workspace's last covers, and
"another style" moves to the next one. Drawn with Pillow from one frame of the edit; no
AI service and no network. The 1080x1920 JPEG sits beside the workspace's other files.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from tce.settings import settings

W, H = 1080, 1920
STYLES = ("face_headline", "dark_keyword", "label_bar", "big_number", "caption_sticker")
STYLE_NAMES = {
    "face_headline": "Headline over you",
    "dark_keyword": "Key word on dark",
    "label_bar": "Label bar",
    "big_number": "Big number",
    "caption_sticker": "Caption and sticker",
}
DEFAULT_ACCENT = "#D4FF3A"
LABEL = "#E8893A"
STAMP = "#E5322D"
STICKER = "#F25CB8"
DARK = "#0D0F0C"
RECENT = 3  # a new cover avoids the styles of this many covers before it
MAX_TEXT = 120  # his own words on a cover

_ENGINE_FONTS = Path(__file__).resolve().parent / "creatorz" / "engine" / "fonts"
_FONTS = Path(__file__).resolve().parent / "fonts"
_STOP = set("""a an and are as at be but by can do does for from get got has have how i if in
into is it its just like make more most my new no not now of on or our out so than that the
their them then there these they this to too up us was we what when where which who why will
with you your yours about after before every never ever really very want need""".split())
_NUMBER = re.compile(r"\d[\d,.]*\s?(?:%|\+|k|K|x|X|m|M)?")
_HEBREW = re.compile(r"[֐-׿]")


class CoverError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# --- where covers live -------------------------------------------------------------------

def _root(ws: Any) -> Path:
    return Path(settings.evidence_upload_dir) / "covers" / str(ws)


def path_for(ws: Any, upload_id: Any) -> Path:
    return _root(ws) / f"{upload_id}.jpg"


def _state_path(ws: Any) -> Path:
    return _root(ws) / "covers.json"


def _state(ws: Any) -> dict[str, Any]:
    try:
        data = json.loads(_state_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"recent": [], "uploads": {}}
    if not isinstance(data, dict):
        return {"recent": [], "uploads": {}}
    data.setdefault("recent", [])
    data.setdefault("uploads", {})
    return data


def _save_state(ws: Any, data: dict[str, Any]) -> None:
    path = _state_path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def current(ws: Any, upload_id: Any) -> dict[str, Any] | None:
    """The cover a video has now: its style and when it was made. None before the first."""
    entry = _state(ws)["uploads"].get(str(upload_id))
    if not entry or not path_for(ws, upload_id).is_file():
        return None
    return {**entry, "name": STYLE_NAMES.get(entry.get("style"), entry.get("style"))}


# --- what goes on it ---------------------------------------------------------------------

def number_in(title: str) -> str | None:
    m = _NUMBER.search(title or "")
    return m.group(0).strip().rstrip(".,") if m else None


def keyword(title: str) -> str:
    """The topic's hook word: its number when it has one, else its longest real word."""
    num = number_in(title)
    if num:
        return num
    words = [w.strip("\"'“”‘’.,!?:;()") for w in (title or "").split()]
    real = [w for w in words if len(w) >= 3 and w.lower() not in _STOP]
    if not real:
        return (words[0] if words else "Watch") or "Watch"
    return max(real, key=lambda w: (len(w), -words.index(w)))


def styles_for(title: str) -> tuple[str, ...]:
    """Every style this topic can take: big_number only when it has a number."""
    return tuple(s for s in STYLES if s != "big_number" or number_in(title))


def choose(ws: Any, upload_id: Any, title: str, *, again: bool = False, style: str | None = None) -> str:
    """The style for this video's next cover."""
    allowed = styles_for(title)
    if style:
        if style not in allowed:
            raise CoverError("bad_style", "That cover style does not fit this video.")
        return style
    data = _state(ws)
    mine = (data["uploads"].get(str(upload_id)) or {}).get("style")
    if again and mine in allowed:
        return allowed[(allowed.index(mine) + 1) % len(allowed)]
    if mine in allowed and not again:
        return mine
    recent = [s for s in data["recent"] if s in allowed][-min(RECENT, len(allowed) - 1):]
    # Seed the start from the video id, so two workspaces do not march in step.
    start = uuid.UUID(str(upload_id)).int % len(allowed)
    for i in range(len(allowed)):
        pick = allowed[(start + i) % len(allowed)]
        if pick not in recent:
            return pick
    return allowed[start]


# --- drawing -----------------------------------------------------------------------------

def _font(kind: str, size: int, lang: str = "en") -> ImageFont.FreeTypeFont:
    if lang == "he":
        return ImageFont.truetype(str(_FONTS / "Heebo-Variable.ttf"), size)
    if kind == "script":
        return ImageFont.truetype(str(_ENGINE_FONTS / "Caveat.ttf"), size)
    if kind == "black":
        f = ImageFont.truetype(str(_ENGINE_FONTS / "Montserrat.ttf"), size)
        try:
            f.set_variation_by_axes([850])
        except Exception:  # noqa: BLE001 - a static build of the font draws at its own weight
            pass
        return f
    return ImageFont.truetype(str(_FONTS / "Roboto-Bold.ttf"), size)


def _rtl_ok() -> bool:
    from tce.production.wordbox import _rtl_ok as ok

    return ok()


def _shown(text: str, lang: str) -> tuple[str, dict[str, Any]]:
    """The text as drawn, and how: Hebrew right to left (reordered by hand without raqm)."""
    if lang == "he" or _HEBREW.search(text):
        if _rtl_ok():
            return text, {"direction": "rtl"}
        return " ".join(w[::-1] for w in text.split()[::-1]), {}
    return text, {}


def _rgb(hex_: str) -> tuple[int, int, int]:
    hex_ = hex_.lstrip("#")
    return tuple(int(hex_[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        trial = f"{lines[-1]} {word}" if lines else word
        if lines and draw.textlength(trial, font=font) <= width:
            lines[-1] = trial
        else:
            lines.append(word)
    return lines


def _fit(draw, text, kind, start, width, max_lines, lang):
    size = start
    while size > 40:
        font = _font(kind, size, lang)
        lines = _wrap(draw, text, font, width)
        if len(lines) <= max_lines and all(draw.textlength(line, font=font) <= width for line in lines):
            return font, lines
        size -= 6
    font = _font(kind, 40, lang)
    return font, _wrap(draw, text, font, width)[:max_lines]


def _frame_fill(frame: Image.Image | None) -> Image.Image:
    if frame is None:
        return Image.new("RGB", (W, H), _rgb(DARK))
    f = frame.convert("RGB")
    scale = max(W / f.width, H / f.height)
    f = f.resize((round(f.width * scale), round(f.height * scale)))
    left, top = (f.width - W) // 2, (f.height - H) // 2
    return f.crop((left, top, left + W, top + H))


def _shade(img: Image.Image, top: bool, strength: int = 200, reach: float = 0.5) -> Image.Image:
    mask = Image.new("L", (1, H))
    for y in range(H):
        t = y / H if top else 1 - y / H
        mask.putpixel((0, y), int(max(0.0, 1 - t / reach) * strength))
    mask = mask.resize((W, H))
    return Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), img, mask)


def _grid(img: Image.Image, accent: str) -> None:
    draw = ImageDraw.Draw(img, "RGBA")
    a = _rgb(accent)
    horizon = int(H * 0.72)
    for i in range(1, 14):
        y = horizon + int((H - horizon) * (i / 13) ** 1.8)
        draw.line([(0, y), (W, y)], fill=(*a, 28), width=2)
    for i in range(-8, 9):
        draw.line([(W // 2 + i * 40, horizon), (W // 2 + i * 260, H)], fill=(*a, 24), width=2)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((W // 2 - 420, H // 2 - 420, W // 2 + 420, H // 2 + 420), fill=(*a, 40))
    img.paste(glow.filter(ImageFilter.GaussianBlur(160)), (0, 0), glow.filter(ImageFilter.GaussianBlur(160)))


def _centered(draw, y, lines, font, fills, lang, stroke=0):
    for line, fill in zip(lines, fills, strict=False):
        text, how = _shown(line, lang)
        width = draw.textlength(text, font=font, **how)
        draw.text(((W - width) / 2, y), text, font=font, fill=fill, stroke_width=stroke,
                  stroke_fill=(0, 0, 0), **how)
        y += int(font.size * 1.12)
    return y


def _tilted_tag(img, text, center, fill, font, angle, text_fill=(255, 255, 255)):
    pad_x, pad_y = 34, 18
    probe = ImageDraw.Draw(img)
    tw = probe.textlength(text, font=font)
    tag = Image.new("RGBA", (int(tw + pad_x * 2), int(font.size * 1.25 + pad_y * 2)), (0, 0, 0, 0))
    d = ImageDraw.Draw(tag)
    d.rounded_rectangle((0, 0, tag.width - 1, tag.height - 1), radius=18, fill=fill)
    d.text((pad_x, pad_y - font.size * 0.08), text, font=font, fill=text_fill)
    tag = tag.rotate(angle, expand=True, resample=Image.BICUBIC)
    img.paste(tag, (int(center[0] - tag.width / 2), int(center[1] - tag.height / 2)), tag)


def _face_tile(img, frame, box, accent):
    x0, y0, x1, y1 = box
    tile = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    mask = Image.new("L", tile.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, tile.width - 1, tile.height - 1), radius=60, fill=255)
    if frame is not None:
        f = _frame_fill(frame)
        side = min(f.width, int(f.height * 0.5))
        crop = f.crop(((f.width - side) // 2, int(f.height * 0.12), (f.width + side) // 2, int(f.height * 0.12) + side))
        tile.paste(crop.resize(tile.size), (0, 0))
    else:
        ImageDraw.Draw(tile).rectangle((0, 0, tile.width, tile.height), fill=_rgb(accent))
    ring = Image.new("RGBA", (tile.width + 24, tile.height + 24), (0, 0, 0, 0))
    ImageDraw.Draw(ring).rounded_rectangle((0, 0, ring.width - 1, ring.height - 1), radius=72, fill=_rgb(accent))
    img.paste(ring, (x0 - 12, y0 - 12), ring)
    img.paste(tile, (x0, y0), mask)


def _stamp_word(title: str) -> str:
    lower = title.lower()
    for word, stamp in (("new", "NEW"), ("now", "NOW"), ("stop", "STOP"), ("why", "WHY"), ("how", "HOW"),
                        ("mistake", "AVOID"), ("free", "FREE"), ("secret", "SECRET")):
        if re.search(rf"\b{word}\b", lower):
            return stamp
    return "WATCH"


def draw(style: str, title: str, frame: Image.Image | None, accent: str = DEFAULT_ACCENT,
         lang: str = "en") -> Image.Image:
    """One cover, 1080x1920."""
    title = " ".join((title or "").split()) or "Watch this"
    key = keyword(title)
    a = _rgb(accent)
    if style == "face_headline":
        img = _shade(_frame_fill(frame), top=True, strength=215, reach=0.55)
        d = ImageDraw.Draw(img)
        font, lines = _fit(d, title, "black", 120, 960, 4, lang)
        fills = [a if key.lower() in line.lower() else (255, 255, 255) for line in lines]
        _centered(d, 150, lines, font, fills, lang, stroke=3)
        return img
    if style == "label_bar":
        img = _frame_fill(frame)
        d = ImageDraw.Draw(img)
        font, lines = _fit(d, title, "bold", 78, 860, 3, lang)
        line_h = int(font.size * 1.12)
        bar_h = line_h * len(lines) + 70
        d.rounded_rectangle((70, 170, W - 70, 170 + bar_h), radius=34, fill=_rgb(LABEL))
        _centered(d, 170 + 35, lines, font, [(255, 255, 255)] * len(lines), lang)
        return img
    if style == "dark_keyword":
        img = Image.new("RGB", (W, H), _rgb(DARK))
        _grid(img, accent)
        d = ImageDraw.Draw(img)
        lead = title.replace(key, "").strip(" -:,") or title
        lead_font, lead_lines = _fit(d, lead, "bold", 54, 860, 2, lang)
        y = _centered(d, 300, lead_lines, lead_font, [(170, 176, 165)] * len(lead_lines), lang)
        key_font, key_lines = _fit(d, key.upper() if lang != "he" else key, "black", 230, 960, 2, lang)
        _centered(d, y + 30, key_lines, key_font, [(255, 255, 255)] * len(key_lines), lang, stroke=2)
        _face_tile(img, frame, (W // 2 - 170, 1030, W // 2 + 170, 1370), accent)
        stamp = {"he": "צפו", "fr": "À VOIR"}.get(lang) or _stamp_word(title)
        _tilted_tag(img, *_shown(stamp, lang)[:1], (W // 2 + 230, 990), _rgb(STAMP), _font("black", 76, lang), -12)
        return img
    if style == "big_number":
        img = Image.new("RGB", (W, H), _rgb(DARK))
        _grid(img, accent)
        d = ImageDraw.Draw(img)
        num = number_in(title) or key
        rest = title.replace(num, "").strip(" -:,") or title
        nfont, nlines = _fit(d, num, "black", 300, 780, 1, lang)
        rfont, rlines = _fit(d, rest, "bold", 58, 760, 3, lang)
        num_h = int(nfont.size * 1.12)
        rest_h = int(rfont.size * 1.12) * len(rlines)
        top = 620
        bottom = top + 70 + num_h + 30 + rest_h + 70
        d.rounded_rectangle((110, top, W - 110, bottom), radius=40, fill=(28, 31, 26), outline=a, width=4)
        _centered(d, top + 60, nlines, nfont, [a], lang)
        _centered(d, top + 70 + num_h + 30, rlines, rfont, [(225, 228, 220)] * len(rlines), lang)
        _face_tile(img, frame, (W // 2 - 120, bottom + 130, W // 2 + 120, bottom + 370), accent)
        return img
    if style == "caption_sticker":
        img = _shade(_frame_fill(frame), top=False, strength=150, reach=0.45)
        d = ImageDraw.Draw(img)
        words = title.upper().split() if lang != "he" else title.split()
        half = max(1, len(words) // 2)
        line1, line2 = " ".join(words[:half]), " ".join(words[half:]) or ""
        font, l1 = _fit(d, line1, "black", 120, 940, 2, lang)
        y = _centered(d, 1180, l1, font, [(255, 255, 255)] * len(l1), lang, stroke=8)
        if line2:
            font2, l2 = _fit(d, line2, "black", 120, 940, 2, lang)
            _centered(d, y, l2, font2, [a] * len(l2), lang, stroke=8)
        sticker = key if lang == "he" else key.lower()
        _tilted_tag(img, sticker, (W // 2 + 180, 1050), _rgb(STICKER), _font("script", 96, lang), 8)
        return img
    raise CoverError("bad_style", "That cover style does not exist.")


# --- making one --------------------------------------------------------------------------

def grab_frame(video: Path, at: float = 1.0) -> Image.Image | None:
    """One frame of the edit (ffmpeg). None when it cannot be read."""
    out = video.with_name(video.stem + ".cover-frame.jpg")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(video),
                        "-frames:v", "1", "-q:v", "3", str(out)], check=True, timeout=60,
                       capture_output=True)
        with Image.open(out) as im:
            return im.convert("RGB")
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        out.unlink(missing_ok=True)


def make(ws: Any, upload_id: Any, title: str, video: Path | None, *, accent: str | None = None,
         lang: str = "en", again: bool = False, style: str | None = None,
         frame: Image.Image | None = None, text: str | None = None) -> dict[str, Any]:
    """Draw this video's cover (a new style when `again`) and keep it.

    `text` (17-Dec, Angel: "view the edited static image with the hook text"): his own words
    for the cover instead of the topic. None keeps the words it has; "" goes back to the topic."""
    data = _state(ws)
    entry = data["uploads"].get(str(upload_id)) or {}
    if text is not None:
        text = " ".join(text.split())[:MAX_TEXT]
    words = (entry.get("text") or "") if text is None else text
    title = words or title
    pick = choose(ws, upload_id, title, again=again, style=style)
    if frame is None and video is not None:
        frame = grab_frame(video)
    img = draw(pick, title, frame, accent or DEFAULT_ACCENT, lang)
    out = path_for(ws, upload_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.jpg")
    img.save(tmp, "JPEG", quality=90, optimize=True)
    tmp.replace(out)
    data = _state(ws)
    data["uploads"][str(upload_id)] = {"style": pick, "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
                                       **({"text": words} if words else {})}
    data["recent"] = (data["recent"] + [pick])[-12:]
    _save_state(ws, data)
    return {**data["uploads"][str(upload_id)], "name": STYLE_NAMES[pick],
            "styles": [{"key": s, "name": STYLE_NAMES[s]} for s in styles_for(title)]}


def card(ws: Any, upload_id: Any) -> dict[str, Any] | None:
    """What a Library card shows: the cover's address, style and words. None before the first."""
    made = current(ws, upload_id)
    if made is None:
        return None
    stamp = (made.get("made_at") or "").replace(":", "").replace("-", "")
    return {"url": f"production/uploads/{upload_id}/cover.jpg?v={stamp}", "style": made.get("style"),
            "name": made.get("name"), "text": made.get("text") or ""}


# 17-Dec (Angel): "cover images for all videos so that it shows the hooks when the videos
# are not played". The Library draws the missing ones in the background, a few per visit,
# so every edited video has one without anyone opening anything.
MISSING_AT_ONCE = 3
_drawing: set[str] = set()


def start_missing(ws: Any, todo: list[tuple[Any, str, Path]], accent: str | None, lang: str) -> None:
    """Draw covers for edited videos that have none, in a worker thread. Never raises."""
    import asyncio

    key = str(ws)
    todo = [t for t in todo if current(ws, t[0]) is None][:MISSING_AT_ONCE]
    if not todo or key in _drawing:
        return

    def run() -> None:
        try:
            for upload_id, title, video in todo:
                try:
                    if video.exists():
                        make(ws, upload_id, title, video, accent=accent, lang=lang)
                except Exception:  # noqa: BLE001 - one bad file never stops the rest
                    continue
        finally:
            _drawing.discard(key)

    _drawing.add(key)
    try:
        asyncio.get_running_loop().run_in_executor(None, run)
    except RuntimeError:
        _drawing.discard(key)
