"""The visual grammar for each guided story. Only the reviewed spoken lines become captions."""

from __future__ import annotations

import re

from PIL import Image, ImageDraw, features

from tce.production.creatorz.engine.creatorz_reel.draw import font, visual

SIZE = (1080, 1920)
INK = "#102339"
NAVY = "#19344D"
MUTED = "#30516B"
WHITE = "#FAFCF8"
GOLD = "#FFE081"
MINT = "#86F0C5"
TINT = "#DBEBF6"
LIMIT = 900


def items(line):
    return [v.strip(" .!?") for v in re.split(r"[,;،\n]", line) if v.strip(" .!?")]


def checklist(lines):
    groups = [items(line) for line in lines[1:]]
    if len(groups) != 5 or any(len(group) != 5 for group in groups):
        raise ValueError("Read five groups of five items. Separate each item with a comma.")
    labels = [label for group in groups for label in group]
    if len({re.sub(r"\W+", "", x.casefold()) for x in labels}) != 25:
        raise ValueError("The checklist repeats an item. Give each of the 25 checks its own name.")
    return labels


def _short(line, words=5):
    return " ".join(line.split()[:words]).strip(".,:!? ")


def caption_pages(line):
    """Group the script into phrases. Fractions are word offsets within the take."""
    parts = line.split()
    start = 0
    for i, word in enumerate(parts):
        page = " ".join(parts[start : i + 1])
        if i + 1 == len(parts) or len(page) >= 24 or i - start >= 4 or word[-1] in ".?!":
            yield start / len(parts), page
            start = i + 1


def changes(style, i):
    """Cues in addition to regular phrase boundaries, as fractions of a spoken line."""
    if style == "numbered-list" and i:
        return [0, 0.2, 0.4, 0.6, 0.8]
    if style == "three-frustrations":
        return {1: [0.32, 0.63], 3: [0.2, 0.4, 0.6, 0.8]}.get(i, [])
    if style == "essential-or-optional":
        return [0.25, 0.45, 0.87] if i == 3 else [0.72]
    if style == "grade-and-defend" and i:
        return [0.29, 0.33, 0.37, 0.41]
    if style == "two-moves":
        return [0.29, 0.61]
    if style == "tournament":
        return [0.35]
    if style == "mystery-pockets" and i == 3:
        return [0.49]
    return []


class Board:
    """Graphics stay clear of the phone controls and the lower caption band."""

    def __init__(self):
        self.image = Image.new("RGBA", SIZE)
        self.pen = ImageDraw.Draw(self.image)

    def card(self, x, y, w, h, text, bg=INK, fg=WHITE, size=46, *, edge=None):
        self.pen.rounded_rectangle(
            (x, y, x + w, y + h), radius=min(22, h // 3), fill=bg, outline=edge, width=4
        )
        if not text:
            return
        label = " ".join(text.split())[:110]
        if not features.check("raqm"):
            label = visual(label)
        while True:
            face = font(size, 780, text=label)
            if face.getlength(label) <= w - 28 or size <= 31:
                break
            size -= 3
        while len(label) > 1 and face.getlength(label) > w - 28:
            label = label[:-2].rstrip() + "…"
        self.pen.text((x + w / 2, y + h / 2 - 2), label, fill=fg, font=face, anchor="mm")

    def title(self, text, y=160, w=770, color=GOLD):
        self.card((1080 - w) // 2, y, w, 86, text, color, INK, 49)

    def columns(self, heads, values=(), active=-1, y=156):
        cell = 960 // len(heads)
        for n, head in enumerate(heads):
            x, w = 60 + n * cell, cell - 12
            self.card(
                x, y, w, 83, head, GOLD if n == active else INK, INK if n == active else WHITE, 46
            )
            if n < len(values) and values[n]:
                self.card(x, y + 93, w, 79, values[n], MINT if n == active else TINT, INK, 38)

    def rows(self, pairs, active):
        for n, (left, right) in enumerate(pairs):
            y = 155 + n * 91
            self.card(90, y, 303, 80, left, GOLD if n == active else TINT, INK, 40)
            self.card(406, y, 554, 80, right, INK)

    def caption(self, text):
        words = text.split()
        if not words:
            return
        split = min(
            range(1, len(words) + 1),
            key=lambda n: abs(len(" ".join(words[:n])) - len(" ".join(words[n:]))),
        )
        lines = (
            [text]
            if len(text) <= 21 or len(words) < 2
            else [" ".join(words[:split]), " ".join(words[split:])]
        )
        for n, line in enumerate(lines):
            w = min(LIMIT, int(font(66, 780, text=line).getlength(line)) + 74)
            self.card((1040 - w) // 2, 1354 + n * 100, w, 98, line, INK, WHITE, 66)


def _list(b, lines, i, t, final):
    labels = checklist(lines)
    if final:
        b.image.paste(INK, (0, 0, *SIZE))
        b.title("25 / 25", 190, 372)
        for n, label in enumerate(labels):
            x = 52 + (n // 13) * 480
            y = 347 + (n % 13) * 94
            b.card(x, y, 70, 79, str(n + 1), GOLD, INK, 35)
            b.card(x + 76, y, 394, 79, label, NAVY, WHITE, 37)
    elif i == 0:
        b.title("25", w=186)
    else:
        offset = (i - 1) * 5
        which = min(int(t * 5), 4)
        b.title(f"{offset + which + 1} / 25", w=310)
        for n in range(5):
            b.card(
                90, 277 + n * 79, 84, 71, str(offset + n + 1), GOLD if n == which else TINT, INK, 38
            )
            if n <= which:
                b.card(
                    184,
                    277 + n * 79,
                    685,
                    71,
                    labels[offset + n],
                    INK,
                    MINT if n == which else WHITE,
                    40,
                )


def _tier(b, lines, i, t, original):
    for j, grade in enumerate("SABCD"):
        b.card(100, 143 + j * 75, 96, 68, grade, (MINT, GOLD, TINT, TINT, TINT)[j], INK)
        b.card(208, 143 + j * 75, 746, 68, "", NAVY)
    counts = {}
    for slot, line in enumerate(lines[1 : i + 1]):
        match = re.match(r"([SABCD])\b[,.:\s]*(?:for\s+)?(.+)", line, re.I)
        if not match:
            b.title(_short(line), 559)
            continue
        row = "SABCD".index(match[1].upper())
        column = counts.get(row, 0)
        counts[row] = column + 1
        label = _short(re.split(r"[.!?]", match[2])[0])
        if original:
            label = ["Keychain", "Cookie", "Photo strip"][slot]
        f = min(1, max(0, (t - 0.28) / 0.12)) if slot == i - 1 else 1
        x, y = 220 + column * 244, 151 + row * 75
        b.card(
            round(200 + (x - 200) * f),
            round(556 + (y - 556) * f),
            round(670 - 438 * f),
            round(96 - 43 * f),
            label,
            GOLD if slot == i - 1 else MINT,
            INK,
            round(50 - 17 * f),
        )


def _sort(b, lines, i, t, original):
    heads = ["Essential", "Optional"]
    b.columns(heads)
    counts = [0, 0]
    for j, line in enumerate(lines[1 : i + 1], 1):
        answers = list(re.finditer(r"([^?.!]+)\?\s*(essential|optional)\b", line, re.I))
        if not answers and j == i:
            b.title(_short(line), 257)
        for n, answer in enumerate(answers):
            a = answer[1].strip()
            if original:
                a = {
                    (1, 0): "Light rig",
                    (2, 0): "Backup mic",
                    (3, 0): "Dinner playlist",
                    (3, 1): "Timing cues",
                }.get((j, n), a)
            if j == i:
                if t < n / len(answers):
                    continue
                if t < (n + 0.72) / len(answers):
                    b.title(_short(a), 554)
                    continue
            col = int(answer[2].lower() == "optional")
            b.card(60 + col * 480, 257 + counts[col] * 73, 468, 66, _short(a), MINT, INK, 37)
            counts[col] += 1


def _bracket(b, lines, i, t):
    for n in range(2):
        pair = re.split(r"\s+(?:versus|vs\.?)\s+", lines[n + 1].split("?")[0], flags=re.I)
        side = 74 + n * 480
        for k in range(2):
            b.card(
                side + k * 224, 172, 213, 74, pair[k] if len(pair) == 2 else str(2 * n + k + 1), INK
            )
        b.pen.line(
            [(side + 110, 246), (side + 110, 266), (side + 335, 266), (side + 335, 246)], MINT, 8
        )
        b.pen.line([(side + 220, 266), (side + 220, 294)], MINT, 8)
        won = i > n + 1 or (i == n + 1 and t >= 0.35)
        winner = lines[n + 1].partition("?")[2].split(".")[0].strip()
        b.card(
            side + 36,
            292,
            367,
            78,
            winner if won and winner else "?",
            GOLD if won else NAVY,
            INK if won else WHITE,
        )
    b.pen.line([(291, 370), (291, 398), (770, 398), (770, 370)], MINT, 8)
    b.title("?", y=395, w=188)


def _duo(b, style, lines, i, original, t):
    if style == "guess-a-b":
        pair = [re.sub(r"^[AB][.:]?\s*", "", s) if n < i else "" for n, s in enumerate(lines[1:3])]
        winner = re.search(r"\b([AB])\b", lines[3])
        active = (ord(winner[1]) - 65 if winner else -1) if i == 3 else i - 1
        if i == 2 and t >= 1.0:  # The silent guess follows B, before either answer wins.
            active = -1
        if original:
            pair = ["Starts at 4:00" if i else "", "Seated by 3:50" if i >= 2 else ""]
        b.columns(["A", "B"], [_short(x) for x in pair], active)
        if i == 3 and active in (0, 1):
            x = 97 + active * 480
            b.pen.line([(x, 337), (x + 385, 337)], GOLD, 13)
    elif style == "input-result":
        b.title("Sample brief", w=470)
        pair = [s.split(",")[-1] for s in lines[(i // 2) * 2 :][:2]]
        if original:
            pair = [
                ["Keep it relaxed", "Low dinner music"],
                ["Involve everyone", "Familiar chorus"],
            ][i // 2]
        b.columns(
            ["Request", "Instruction"],
            [_short(pair[0]), _short(pair[1]) if i % 2 else ""],
            i % 2,
            y=262,
        )
    else:
        clock = style == "parallel-plans"
        source = lines[min(max(1, i), 3 if clock else 2)]
        when, _, detail = source.partition(",")
        parts = re.split(r",?\s+or\s+", detail, maxsplit=1)
        if original:
            parts = (
                [
                    ["Hope for order", "Text each cue"],
                    ["Hunt for mic", "Mic by host"],
                    ["Silence", "Song ready"],
                ]
                if clock
                else [["Your phone", "Hire a DJ"], ["Ask a friend", "Book a host"]]
            )[min(max(1, i), 3 if clock else 2) - 1]
        if i > 0:
            b.title(_short(when))
        heads = (
            ["Plan A", "Plan B"]
            if clock
            else (["Do it yourself", "Hire help"] if original else ["A", "B"])
        )
        b.columns(heads, [_short(p, 6) for p in parts] if i else [], y=267 if i else 156)


def draw(fmt, i, t, caption="", mode="line"):
    """Paint a single keyframe. i is in story order even when the recording order differs."""
    b = Board()
    style, lines = fmt["id"], fmt["lines"]
    original = lines == fmt.get("original_lines")
    if mode == "sound":
        b.image.paste(INK, (0, 0, *SIZE))
        b.title("Listen", y=687, w=420)
        for n, h in enumerate([44, 110, 190, 88, 136, 252, 161, 62, 137, 78, 48]):
            x = 270 + n * 50
            b.pen.rounded_rectangle((x, 985 - h // 2, x + 24, 985 + h // 2), 12, fill=MINT)
        b.title(f"{i} / 3", y=1220, w=340)
        return b.image
    if mode in {"reaction", "lead"}:
        return b.image
    line = lines[i]
    if style == "two-role-sale":
        b.title((["Buyer", "DJ"] if original else ["Buyer", "Expert"])[i % 2], w=310)
    elif style == "three-frustrations":
        if i == 1:
            worries = ["Lights up", "Seats full", "Nobody moves"] if original else items(line)
            for n, text in enumerate(worries[: min(3, 1 + int(t * 3))]):
                b.title(_short(text.removeprefix("and ")), y=155 + 96 * n, color=TINT)
        elif i == 3 and original:
            b.pen.rounded_rectangle((292, 141, 788, 352), 38, fill=INK)
            for n in range(4):
                x = 360 + n * 120
                y = 204 if t >= 0.2 * (n + 1) else 181
                color = MINT if y == 204 else MUTED
                b.pen.ellipse((x - 21, y - 18, x + 21, y + 24), fill=color)
                b.pen.rounded_rectangle((x - 36, y + 30, x + 36, y + 102), 17, fill=color)
    elif style == "good-better-best":
        answers = [
            re.sub(r"^(Good|Better|Best)\b[.,:!\s]*", "", text, flags=re.I)
            for text in lines[1 : i + 1]
        ]
        if original:
            answers = ["Sign", "Welcome", "First photo"][:i]
        b.columns(["Good", "Better", "Best"], [_short(s) for s in answers], i - 1)
    elif style == "essential-or-optional":
        _sort(b, lines, i, t, original)
    elif style == "grade-and-defend":
        _tier(b, lines, i, t, original)
    elif style == "numbered-list":
        _list(b, lines, i, t, mode == "checklist")
        if i:
            caption = ""
    elif style == "old-vs-new":
        b.columns(["Before", "After"], active=i % 2)
        if original:
            note = [
                "Flexible packages",
                "Plan for dancing",
                "Excellent support",
                "Direct phone line",
            ][i]
            b.card(60 + 480 * (i % 2), 252, 468, 68, note, MINT, INK, 38)
    elif style == "three-roles":
        b.columns(["Playlist", "DJ", "Host"] if original else ["A", "B", "C"], active=i - 1)
    elif style in {"guess-a-b", "input-result", "parallel-plans", "two-solutions"}:
        _duo(b, style, lines, i, original, t)
    elif style == "deny-the-action":
        if i == 0:
            caption = ""
        elif i == 3:
            b.title("How does the gear get in?" if original else _short(line, 5))
    elif style == "tournament":
        _bracket(b, lines, i, t)
    elif style == "imaginary-brief":
        b.title("Sample scenario")
        if original:
            b.card(143, 256, 794, 244, "", NAVY)
            b.card(171, 295, 282, 73, "Counter", TINT, INK, 39)
            for k in range(12):
                x, y = 176 + k % 6 * 47, 398 + k // 6 * 40
                b.pen.ellipse((x, y, x + 25, y + 25), fill=WHITE)
            if i >= 1:
                b.card(492, 274, 419, 84, "Window menu", MINT, INK, 42)
            if i >= 2:
                b.card(492, 392, 419, 84, "Pickup shelf", GOLD, INK, 42)
        else:
            b.columns(["Move 1", "Move 2"], [_short(s) for s in lines[1 : min(i + 1, 3)]], y=265)
    elif style in {"three-intervals", "starting-zero"}:
        if i:
            pairs = [l.partition(",") for l in lines[1 : i + 1]]
            compact = [(_short(a, 3), _short(c)) for a, _, c in pairs]
            if original:
                compact = (
                    [
                        ("Daily", "Tray close-up"),
                        ("Weekly", "New angle"),
                        ("Monthly", "Retire old photos"),
                    ]
                    if style == "three-intervals"
                    else [
                        ("Sat AM", "Film an entrance"),
                        ("Sat PM", "Try three tracks"),
                        ("Sunday", "Ask a planner"),
                    ]
                )[:i]
            b.rows(compact, i - 1)
        elif style == "starting-zero":
            b.title("0", w=157)
            for n in range(3):
                b.card(217 + n * 220, 263, 203, 133, "", NAVY, edge=TINT)
    elif style == "missing-letters":
        m = re.search(r"\b(?:is|it.s|a|an)\s+(?:a |an )?(\w+)", lines[-1], re.I)
        word = "CROISSANT" if original else (m[1].upper() if m else "")
        hint = (word[0] + "_" * (len(word) - 2) + word[-1]) if len(word) > 2 else "?"
        b.title(" ".join(hint) if i < 3 else word or "!", w=876)
    elif style == "three-tests":
        if i and original:
            b.title(
                ["", "1   Laptop and charger?", "2   One-handed access?", "3   Stands upright?"][i]
            )
        else:
            b.title(f"{i} / 3" if i else "3", w=335)
    elif style == "two-moves":
        if i in {1, 2}:
            actions, _, result = line.partition(".")
            pair = re.split(r"\s+and\s+", actions, maxsplit=1)
            if original:
                pair = [["Print badges", "Sort names"], ["Blank badges", "Add a pen"]][i - 1]
            if t >= 0.61 and result.strip():
                b.title(_short(result, 8))
            else:
                b.columns(["1", "2"], [_short(x) for x in pair[: 2 if t >= 0.29 else 1]])
    elif style == "show-the-kit":
        if i < 3:
            b.title(["The kit", "Backdrop", "Stand + lamp"][i] if original else _short(line))
    elif style == "escalation":
        b.title(["+1", "+10", "+50", "+100"][i] if original else _short(line.split("?")[0]), w=455)
    elif style == "parallel-race":
        b.columns(["Search", "Scan"] if original else ["A", "B"], active=i - 1)
    elif style == "guess-by-sound":
        if i:
            b.title(["", "Grinder", "Steam", "Cup"][i] if original else _short(line))
    elif style == "five-openings":
        b.columns(list("12345"), active=i - 1 if mode != "vote" else -1)
    elif style == "mystery-pockets":
        if i == 3 and t >= 0.49:
            b.title("Host’s emergency kit" if original else _short(line.rstrip(".").split(".")[-1]))
    if caption:
        b.caption(caption)
    return b.image
