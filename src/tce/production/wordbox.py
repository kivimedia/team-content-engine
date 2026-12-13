"""Captions in TJ Robertson's look: the word being said sits on an orange box (28-Sep).

"the pills are not pretty (i want the same caption animation and style that he
uses)". Measured frame by frame on three of TJ's reels (1080x1920, 30 fps):

- Roboto Bold (OFL), 116 px on a 1080-wide frame, white, a soft shadow under the
  letters, no outline. His "jump through" is 701 px wide; ours is 702. His shadow is
  fainter, but he walks past dark shirts and shade; Ziv walks in bright sun over pale
  gravel, where white needs a little more under it to stay readable.
- A page is at most two lines of at most 12 characters, filled greedily ("We had to"
  / "jump through", "see a good" / "benchmark", then "for" / "measuring"). A sentence
  end starts a new page.
- The block is centred on a baseline at 76.2 % of the height; two lines sit 1.2 em
  apart around it.
- The word being said sits on an orange (#FF762D) rounded box: its advance width plus
  17 px each side, from 0.87 em above the baseline to 0.29 em below.
- The box snaps from word to word - no pop, no slide - is off during a pause inside a
  page, stays on the last word until the next page, and the page leaves when he stops.

Drawing: every state (a page with one word boxed, or plain) is one PNG of the caption
band, and an ffconcat list says how long each shows. ffmpeg lays that one stream over
the video with a single overlay, however many words there are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tce.production.retakes import CAPTION_GAP_S, join_split_words

FONT_PATH = Path(__file__).resolve().parent / "fonts" / "Roboto-Bold.ttf"
# A Hebrew workspace (4-Oct): Heebo (OFL, variable; drawn at its Bold instance) has
# Hebrew, Latin and digits, so a Hebrew line with "AI" or "2026" in it still draws.
HEBREW_FONT_PATH = Path(__file__).resolve().parent / "fonts" / "Heebo-Variable.ttf"

WHITE = (255, 255, 255, 255)
ORANGE = (255, 118, 45, 255)  # #FF762D, sampled from his reels
SHADOW = (0, 0, 0, 150)

BASE_W = 1080
FONT_SIZE = 116  # at a 1080-wide frame
LINE_PITCH_EM = 1.2
CENTER_Y = 0.762  # baseline of a one-line page, share of the frame height
BOX_PAD_EM = 17 / 116
BOX_UP_EM = 0.87
BOX_DOWN_EM = 0.29
BOX_RADIUS_EM = 0.09
SHADOW_DY_EM = 0.03
SHADOW_BLUR_EM = 0.05
MAX_LINE_CHARS = 12
MAX_LINE_WIDTH = 0.92  # share of the frame width; a longer line shrinks the page

LINGER_S = 0.35  # the page stays this long after its last word when he pauses
HOLD_GAP_S = 0.2  # the box stays on through a gap shorter than this

FILLERS = {"um", "uh", "ah", "er", "erm", "hmm", "mm", "umm", "uhh", "ehh", "uhm"}
HEBREW_FILLERS = {"אה", "אמ", "אממ", "אהה", "אההה", "אממם", "ממ", "אום"}
# 8-Dec, a French workspace: hesitations and the spoken tics a caption leaves out. They
# are still heard ("du coup", "ben", "hein" are not cut from the video, only from the
# words on screen). "Ben" in the middle of a sentence is a name and stays; "du coup de"
# is a real blow ("du coup de foudre") and stays.
FRENCH_FILLERS = {"euh", "euhh", "euuh", "heu", "heuu", "hum", "ben", "bah", "hein"}
_FRENCH_PAIRS = {("du", "coup")}
_BARE = re.compile(r"[^\w']+")
# The bundled Roboto is the Latin-1 build (review, 28-Sep: ā, č, ł drew as empty
# boxes); a word it cannot draw keeps the plain libass captions.
_LATIN = re.compile(r"^[\x00-\xff\u2018-\u201f\u2026]*$")
# Heebo: Latin-1, Hebrew letters and points, maqaf/geresh/gershayim, dashes, quotes.
_HEBREW = re.compile(r"^[\x00-\xff\u0590-\u05ff\u2010-\u2014\u2018-\u201f\u2026]*$")
# A French workspace (8-Dec) draws in Heebo too: its Latin is Roboto's design (the same
# widths within a few pixels) and, unlike the bundled Roboto, it has every French letter
# (Ÿ included). Exactly what Heebo holds: Latin-1 but the soft hyphen, œ Œ Ÿ, the dashes,
# quotes and guillemets it has, the ellipsis and the euro sign.
_FRENCH = re.compile(
    r"^[\x00-\xac\xae-\xff\u0152\u0153\u0178\u2013\u2014\u2018-\u201a\u201c-\u201e"
    r"\u2026\u2039\u203a\u20ac]*$"
)


def font_path(language: str = "en") -> Path:
    return HEBREW_FONT_PATH if language in ("he", "fr") else FONT_PATH


def _fillers(language: str) -> set[str]:
    return FILLERS | HEBREW_FILLERS if language == "he" else FILLERS


def filler_marks(texts: list[str], language: str = "en") -> list[bool]:
    """Which words a caption leaves out, in order. English and Hebrew: each word on its
    own, exactly as before. French (8-Dec) also reads its neighbours: "du coup" is one
    tic (unless "de" follows), and "Ben" in the middle of a sentence is a name."""
    bare = [_BARE.sub("", str(t)).lower() for t in texts]
    if language != "fr":
        fillers = _fillers(language)
        return [b in fillers for b in bare]
    marks = [b in FILLERS or b in FRENCH_FILLERS for b in bare]
    for i, text in enumerate(texts):
        if bare[i] == "ben" and str(text).strip()[:1].isupper() and i > 0 and not _ends_sentence(texts[i - 1]):
            marks[i] = False  # "On a vu Ben hier."
    for i in range(len(texts) - 1):
        if (bare[i], bare[i + 1]) not in _FRENCH_PAIRS:
            continue
        after = str(texts[i + 2]).strip().lower() if i + 2 < len(texts) else ""
        closed = str(texts[i + 1]).rstrip()[-1:] in ",.?!;:…"
        if closed or not (bare[i + 2 : i + 3] == ["de"] or after.startswith(("d'", "d’"))):
            marks[i] = marks[i + 1] = True
    return marks


def _rtl_ok() -> bool:
    """Pillow shapes right-to-left text only with libraqm; without it a Hebrew word
    would draw backwards, so the plain captions (libass, which reorders with fribidi)
    are used instead."""
    try:
        from PIL import features

        return bool(features.check("raqm"))
    except Exception:  # noqa: BLE001
        return False


def shown(text: str) -> str:
    """A caption word as it is drawn: no period at its end (29-Sep, "It looks odd when you
    add them"). Commas, question and exclamation marks stay; so does a period inside a
    word ("5.5"), and the last one of an abbreviation that has another ("U.S.", "a.m.")."""
    trimmed = re.sub(r"(?:\.|…)+$", "", text)
    if "." in trimmed and text.endswith(".") and not text.endswith(".."):
        return text  # an abbreviation: "U.S" would read as a typo
    return trimmed or text


def usable(words: list[dict[str, Any]], language: str = "en") -> bool:
    """Every caption word has its own timing and can be drawn in the caption font
    (Roboto; Heebo, right to left, in a Hebrew workspace; Heebo, left to right, in a
    French one)."""
    if language == "he":
        return bool(words) and _rtl_ok() and all(_HEBREW.match(str(w.get("text") or "")) for w in words)
    if language == "fr":
        return bool(words) and all(_FRENCH.match(str(w.get("text") or "")) for w in words)
    return bool(words) and all(_LATIN.match(str(w.get("text") or "")) for w in words)


@dataclass
class Page:
    start: float
    end: float
    lines: list[list[dict[str, Any]]] = field(default_factory=list)

    @property
    def words(self) -> list[dict[str, Any]]:
        return [w for line in self.lines for w in line]


def _ends_sentence(text: str) -> bool:
    return str(text).rstrip().rstrip("\"')]").endswith((".", "?", "!"))


def pages(words: list[dict[str, Any]], language: str = "en", *, gap_s: float = CAPTION_GAP_S) -> list[Page]:
    """Group words already on the EDITED timeline ({text, start, end}) into pages. A French
    word the recogniser split ("d" + "'acheter") is one caption word, never two (8-Dec)."""
    words = join_split_words(words, language)
    fillers = _fillers(language)
    # French reads a filler with its neighbours (filler_marks); the others word by word.
    french = (
        iter(filler_marks([t for t in (str(w.get("text") or "").strip() for w in words) if t], language))
        if language == "fr"
        else None
    )
    out: list[Page] = []
    cur: Page | None = None
    last_spoken_end: float | None = None
    new_phrase = False
    for w in words:
        text = str(w.get("text") or "").strip()
        if not text:
            continue
        start, end = float(w["start"]), float(w["end"])
        if last_spoken_end is not None and start - last_spoken_end >= gap_s - 1e-6:
            new_phrase = True
        last_spoken_end = end
        filler = next(french) if french is not None else _BARE.sub("", text).lower() in fillers
        if filler:
            continue  # an uncaptioned but spoken "um" is not silence
        item = {"text": text, "start": start, "end": end}
        if cur is not None and (new_phrase or w.get("caption_anchor") or _ends_sentence(cur.lines[-1][-1]["text"])):
            out.append(cur)
            cur = None
        new_phrase = False
        if cur is None:
            cur = Page(item["start"], item["end"], [[item]])
            continue
        line = cur.lines[-1]
        # Measured as drawn: "through that." fits once its period is gone.
        if len(" ".join([shown(x["text"]) for x in line] + [shown(text)])) <= MAX_LINE_CHARS:
            line.append(item)
        elif len(cur.lines) < 2:
            cur.lines.append([item])
        else:
            out.append(cur)
            cur = Page(item["start"], item["end"], [[item]])
    if cur is not None:
        out.append(cur)
    for page, nxt in zip(out, out[1:] + [None], strict=True):
        last_end = page.words[-1]["end"]
        page.end = last_end + LINGER_S
        if nxt is not None and nxt.start - last_end < gap_s - 1e-6:
            page.end = nxt.start  # he keeps talking: the next page replaces this one
        elif nxt is not None:
            page.end = min(page.end, nxt.start)
    return out


def timeline(items: list[Page]) -> list[tuple[float, float, int | None, int | None]]:
    """(start, end, page, boxed word) states, blank between pages (page None)."""
    states: list[tuple[float, float, int | None, int | None]] = []
    t = 0.0
    for p_index, page in enumerate(items):
        if page.start > t:
            states.append((t, page.start, None, None))
        ws = page.words
        cursor = page.start
        for k, w in enumerate(ws):
            s = max(w["start"], cursor)
            if s > cursor:
                states.append((cursor, s, p_index, None))
            if k + 1 == len(ws):
                e = page.end
            elif ws[k + 1]["start"] - w["end"] <= HOLD_GAP_S:
                e = ws[k + 1]["start"]
            else:
                e = w["end"] + 0.05
            e = max(e, s)
            if e > s:
                states.append((s, e, p_index, k))
            cursor = max(cursor, e)
        if page.end > cursor:
            states.append((cursor, page.end, p_index, None))
        t = max(t, page.end)
    merged: list[tuple[float, float, int | None, int | None]] = []
    for st in states:
        if st[1] - st[0] <= 1e-4:
            continue
        if merged and merged[-1][2:] == st[2:] and abs(merged[-1][1] - st[0]) < 1e-6:
            merged[-1] = (merged[-1][0], st[1], st[2], st[3])
        else:
            merged.append(st)
    return merged


class _Layout:
    def __init__(self, frame_w: int, frame_h: int, language: str = "en") -> None:
        self.w, self.h = frame_w, frame_h
        self.rtl = language == "he"
        self.font_path = font_path(language)
        # Pillow's shaping options: only a right-to-left line passes any.
        self.opts: dict[str, Any] = {"direction": "rtl"} if self.rtl else {}
        self.size = FONT_SIZE * frame_w / BASE_W
        self.center = frame_h * CENTER_Y
        pitch = LINE_PITCH_EM * self.size
        top = self.center - pitch / 2 - BOX_UP_EM * self.size - 0.3 * self.size
        bottom = self.center + pitch / 2 + BOX_DOWN_EM * self.size + 0.3 * self.size
        self.band_y = max(0, int(top))
        self.band_h = min(frame_h, int(bottom) + 1) - self.band_y
        self._fonts: dict[int, Any] = {}

    def font(self, size: int) -> Any:
        from PIL import ImageFont

        if size not in self._fonts:
            font = ImageFont.truetype(str(self.font_path), size)
            if self.font_path == HEBREW_FONT_PATH:  # Heebo is variable: draw its Bold
                font.set_variation_by_name("Bold")
            self._fonts[size] = font
        return self._fonts[size]

    def place(self, page: Page) -> tuple[int, list[tuple[float, float, dict[str, Any]]]]:
        """Font size for the page and each word's (x, baseline) in band coordinates."""
        size = round(self.size)
        while True:
            font = self.font(size)
            space = font.getlength(" ")
            widths = [
                sum(font.getlength(shown(w["text"]), **self.opts) for w in line) + space * (len(line) - 1)
                for line in page.lines
            ]
            if max(widths) <= self.w * MAX_LINE_WIDTH or size <= self.size * 0.6:
                break
            size -= 2
        pitch = LINE_PITCH_EM * size
        n = len(page.lines)
        placed: list[tuple[float, float, dict[str, Any]]] = []
        for li, (line, width) in enumerate(zip(page.lines, widths, strict=True)):
            baseline = self.center + (li - (n - 1) / 2) * pitch - self.band_y
            if self.rtl:
                # Right to left: the first word said is the rightmost; each word is one
                # right-to-left run, drawn on its own.
                x = (self.w + width) / 2
                for w in line:
                    x -= font.getlength(shown(w["text"]), **self.opts)
                    placed.append((x, baseline, w))
                    x -= space
                continue
            x = (self.w - width) / 2
            for w in line:
                placed.append((x, baseline, w))
                x += font.getlength(shown(w["text"])) + space
        return size, placed

    def draw(self, page: Page, boxed: int | None, path: Path) -> None:
        from PIL import Image, ImageDraw, ImageFilter

        size, placed = self.place(page)
        font = self.font(size)
        image = Image.new("RGBA", (self.w, self.band_h), (0, 0, 0, 0))
        shadow = Image.new("RGBA", (self.w, self.band_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        dy = SHADOW_DY_EM * size
        for x, y, w in placed:
            sd.text((x, y + dy), shown(w["text"]), font=font, fill=SHADOW, anchor="ls", **self.opts)
        image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR_EM * size)))
        draw = ImageDraw.Draw(image)
        if boxed is not None:
            x, y, w = placed[boxed]
            pad = BOX_PAD_EM * size
            draw.rounded_rectangle(
                (x - pad, y - BOX_UP_EM * size, x + font.getlength(shown(w["text"]), **self.opts) + pad,
                 y + BOX_DOWN_EM * size),
                radius=BOX_RADIUS_EM * size,
                fill=ORANGE,
            )
        for x, y, w in placed:
            draw.text((x, y), shown(w["text"]), font=font, fill=WHITE, anchor="ls", **self.opts)
        image.save(path, compress_level=1)


def render_band(
    items: list[Page], frame_w: int, frame_h: int, folder: Path, duration_s: float,
    language: str = "en",
) -> dict[str, Any]:
    """Draw every caption state and write the ffconcat list that times them.

    Returns {"list": path, "y": band top on the frame, "h": band height,
    "states": count}. One stream, laid over the video with one overlay.
    """
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    layout = _Layout(frame_w, frame_h, language)
    blank = folder / "blank.png"
    Image.new("RGBA", (frame_w, layout.band_h), (0, 0, 0, 0)).save(blank)
    names: dict[tuple[int, int | None], str] = {}
    entries: list[tuple[str, float]] = []
    for s, e, p_index, boxed in timeline(items):
        if p_index is None:
            name = blank.name
        else:
            key = (p_index, boxed)
            if key not in names:
                names[key] = f"p{p_index:04d}-{'plain' if boxed is None else f'w{boxed:02d}'}.png"
                layout.draw(items[p_index], boxed, folder / names[key])
            name = names[key]
        entries.append((name, e - s))
    total = sum(d for _n, d in entries)
    if duration_s > total:
        entries.append((blank.name, duration_s - total + 1.0))
    lines = ["ffconcat version 1.0"]
    for name, d in entries:
        lines += [f"file '{name}'", f"duration {d:.4f}"]
    lines.append(f"file '{blank.name}'")  # the demuxer ignores the last duration
    listing = folder / "captions.ffconcat"
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"list": listing, "y": layout.band_y, "h": layout.band_h, "states": len(entries)}


# A fixed line at the top over the whole video (20-Oct, Angel: "Add this caption that
# shows at the top part of the video, entire video"; the editor had no tool for it).
# White bold on a dark rounded panel: over sky or a pale shirt, shadowed white alone
# disappears. Its top sits at 10 % of the height, under the phone apps' own top bar.
TOP_FONT_SIZE = 64  # at a 1080-wide frame
TOP_Y = 0.10
TOP_MAX_WIDTH = 0.86  # text width, share of the frame width
TOP_MAX_LINES = 3
TOP_PAD_EM = 0.45
TOP_LINE_PITCH_EM = 1.22
TOP_PANEL = (0, 0, 0, 175)
TOP_MAX_CHARS = 140


def top_caption_drawable(text: str, language: str = "en") -> bool:
    text = str(text or "").strip()
    if not text or len(text) > TOP_MAX_CHARS:
        return False
    if language == "he":
        return _rtl_ok() and bool(_HEBREW.match(text))
    if language == "fr":
        return bool(_FRENCH.match(text))
    return bool(_LATIN.match(text))


def _wrap(text: str, font: Any, width: float, opts: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and font.getlength(f"{lines[-1]} {word}", **opts) <= width:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return lines


def render_top_caption(
    text: str, frame_w: int, frame_h: int, path: Path, language: str = "en"
) -> dict[str, Any] | None:
    """Draw the fixed top line as one PNG. Returns {"png": path, "y": top on the frame}
    or None when it cannot be drawn in the caption font (the render then says so)."""
    from PIL import Image, ImageDraw

    text = " ".join(str(text or "").split())
    if not top_caption_drawable(text, language):
        return None
    layout = _Layout(frame_w, frame_h, language)
    size = round(TOP_FONT_SIZE * frame_w / BASE_W)
    while True:
        font = layout.font(size)
        lines = _wrap(text, font, frame_w * TOP_MAX_WIDTH, layout.opts)
        widths = [font.getlength(line, **layout.opts) for line in lines]
        fits = len(lines) <= TOP_MAX_LINES and max(widths) <= frame_w * TOP_MAX_WIDTH
        if fits or size <= TOP_FONT_SIZE * frame_w / BASE_W * 0.6:
            break
        size -= 2
    # Even lines, no word left alone on the last one: the narrowest width that still
    # wraps into the same number of lines.
    target = max(widths)
    while len(lines) > 1:
        tighter = _wrap(text, font, target - 8, layout.opts)
        if len(tighter) != len(lines):
            break
        target -= 8
        lines = tighter
    widths = [font.getlength(line, **layout.opts) for line in lines]
    pad = TOP_PAD_EM * size
    pitch = TOP_LINE_PITCH_EM * size
    panel_w = min(frame_w, max(widths) + 2 * pad)
    panel_h = len(lines) * pitch + 2 * pad - (pitch - size)
    image = Image.new("RGBA", (frame_w, int(panel_h) + 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    left = (frame_w - panel_w) / 2
    draw.rounded_rectangle((left, 0, left + panel_w, panel_h), radius=0.35 * size, fill=TOP_PANEL)
    for k, (line, width) in enumerate(zip(lines, widths, strict=True)):
        x = (frame_w - width) / 2
        draw.text((x, pad + k * pitch + size * 0.82), line, font=font, fill=WHITE, anchor="ls", **layout.opts)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, compress_level=1)
    return {"png": path, "y": int(frame_h * TOP_Y), "lines": len(lines), "size": size}


def on_edit_timeline(
    words: list[dict[str, Any]], keep: list[list[float]], anchors: list[dict[str, Any]] | None = None,
    language: str = "en",
) -> list[dict[str, Any]]:
    """Kept words moved onto the edited clock (shared with the subtitles), as the captions
    show them: in a French workspace "d" + "'acheter" is the one word "d'acheter"."""
    from tce.production.retakes import words_on_edit

    return join_split_words(words_on_edit(words, keep, anchors), language)
