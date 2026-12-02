"""Which stretches of a cut get a new background.

A cut is a list of kept ranges of the raw recording, played back to back. A scene is a run of
kept ranges that ends where a sentence ends, so the place behind the speaker never changes in
the middle of a thought. Scenes go in random runs of 1-3 (1-Dec), real then a new place, about
40-50% new; the opening always keeps its real background.

Pure functions, no I/O: the same plan comes out for the same cut, so a re-render asks for the
same scenes and the cache answers instead of the paid model.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field

# The model edits at most 15 s of video per call; half a second of room.
MAX_SCENE_S = 14.5
# Shorter than this and a change of place reads as a glitch, not as a new spot.
MIN_SCENE_S = 4.0
# A line this short after a scene's last sentence is its punchline: it stays in the scene.
TAIL_LINE_S = 1.6
# A scene mostly hidden under a full-screen card is not worth paying for.
HIDDEN_SHARE = 0.5

_SENTENCE_END = (".", "?", "!")
_CLOSERS = "\"')]}”’"


@dataclass
class Scene:
    index: int
    keeps: list[int]  # indexes into the keep list
    start_s: float  # on the cut timeline
    end_s: float
    swap: bool = False
    look: str | None = None
    hidden_share: float = 0.0
    reason: str = ""
    text: str = field(default="", repr=False)

    @property
    def length_s(self) -> float:
        return self.end_s - self.start_s


def cut_offsets(keep: list[list[float]]) -> list[tuple[float, float]]:
    """Where each kept range sits on the cut timeline."""
    out, t = [], 0.0
    for a, b in keep:
        d = max(0.0, float(b) - float(a))
        out.append((t, t + d))
        t += d
    return out


def _ends_sentence(text: str) -> bool:
    return text.strip().rstrip(_CLOSERS).endswith(_SENTENCE_END)


def sentence_end_after(keep: list[list[float]], words: list[dict]) -> list[bool]:
    """For each kept range: does a sentence end at its end?

    ``words`` are on the cut timeline (``start`` / ``end`` seconds). A word belongs to the kept
    range that holds its midpoint. The last range always ends a sentence: the video ends there.
    """
    spans = cut_offsets(keep)
    last_word: list[str | None] = [None] * len(spans)
    k = 0
    for w in sorted(words, key=lambda w: float(w.get("start", 0.0))):
        text = str(w.get("text", "")).strip()
        if not text:
            continue
        mid = (float(w.get("start", 0.0)) + float(w.get("end", 0.0))) / 2
        while k < len(spans) - 1 and mid >= spans[k][1]:
            k += 1
        last_word[k] = text
    flags = []
    carried: str | None = None
    for i, lw in enumerate(last_word):
        carried = lw if lw is not None else carried
        flags.append(i == len(spans) - 1 or (carried is not None and _ends_sentence(carried)))
    return flags


def _hidden_share(start: float, end: float, hidden: list[tuple[float, float]]) -> float:
    if end <= start:
        return 0.0
    covered = sum(max(0.0, min(end, b) - max(start, a)) for a, b in hidden)
    return min(1.0, covered / (end - start))


def group_scenes(
    keep: list[list[float]],
    words: list[dict],
    *,
    min_s: float = MIN_SCENE_S,
    max_s: float = MAX_SCENE_S,
    tail_s: float = TAIL_LINE_S,
) -> list[Scene]:
    """Kept ranges -> scenes that end on a sentence, each at most ``max_s`` long."""
    spans = cut_offsets(keep)
    ends = sentence_end_after(keep, words)
    scenes: list[Scene] = []
    cur: list[int] = []

    def close() -> None:
        if cur:
            scenes.append(Scene(len(scenes), list(cur), spans[cur[0]][0], spans[cur[-1]][1]))
            cur.clear()

    i = 0
    while i < len(spans):
        length = spans[i][1] - spans[i][0]
        cur_len = spans[cur[-1]][1] - spans[cur[0]][0] if cur else 0.0
        if cur and cur_len + length > max_s:
            close()  # no sentence end came in time: break at the cut rather than pass the limit
            continue
        cur.append(i)
        cur_len += length
        if ends[i] and cur_len >= min_s:
            # A short closing line that follows belongs to this scene, not to the next one.
            j = i + 1
            tail = 0.0
            while j < len(spans) and tail + (spans[j][1] - spans[j][0]) <= tail_s:
                tail += spans[j][1] - spans[j][0]
                if ends[j]:
                    break
                j += 1
            if j < len(spans) and ends[j] and 0 < tail <= tail_s and cur_len + tail <= max_s:
                cur.extend(range(i + 1, j + 1))
                i = j
            close()
        i += 1
    close()
    # A leftover shorter than a real scene joins the one before it when the limit allows.
    if len(scenes) >= 2 and scenes[-1].length_s < min_s:
        a, b = scenes[-2], scenes[-1]
        if b.end_s - a.start_s <= max_s:
            scenes[-2:] = [Scene(a.index, a.keeps + b.keeps, a.start_s, b.end_s)]
    spans_words = sorted(words, key=lambda w: float(w.get("start", 0.0)))
    for s in scenes:
        s.text = " ".join(
            str(w.get("text", "")).strip()
            for w in spans_words
            if s.start_s <= (float(w.get("start", 0.0)) + float(w.get("end", 0.0))) / 2 < s.end_s
        )
    return scenes


# 1-Dec (QC call), Ziv: "it doesn't have to be one, one, switch every single shot, it could be
# one to three shots with the same background, and then one that is different ... anything that
# is random, which is a number between one to three". And "half of them or so, or 40% of them".
# Runs of 1-3 visible scenes keep one place (real, or one new look for the whole run), and the
# share of scenes with a new place is held between these two.
RUN_MIN, RUN_MAX = 1, 3
SHARE_LOW, SHARE_HIGH = 0.4, 0.5
_RHYTHM_TRIES = 40


def _seed(keep: list[list[float]]) -> int:
    """The same cut always gets the same rhythm, so a re-render asks for the same scenes and
    the cache answers instead of the paid model."""
    text = ";".join(f"{float(a):.2f}-{float(b):.2f}" for a, b in keep)
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def _runs(count: int, rng: random.Random, opening_real: bool) -> list[bool]:
    """One try: alternate real and new runs, each 1-3 scenes long."""
    out: list[bool] = []
    new = not opening_real
    while len(out) < count:
        out.extend([new] * rng.randint(RUN_MIN, RUN_MAX))
        new = not new
    return out[:count]


def rhythm(count: int, seed: int, *, opening_real: bool = True) -> list[bool]:
    """Which of ``count`` visible scenes get a new place: random runs of 1-3, between 40% and
    50% new when the video is long enough to allow it (the try closest to that band
    otherwise). Deterministic for a seed."""
    if count <= 0:
        return []
    rng = random.Random(seed)
    low, high = math.ceil(SHARE_LOW * count), math.floor(SHARE_HIGH * count)
    if low > high:
        low = high = max(1, round((SHARE_LOW + SHARE_HIGH) * count / 2))
    best: list[bool] | None = None
    best_gap = None
    for _ in range(_RHYTHM_TRIES):
        plan = _runs(count, rng, opening_real)
        n = sum(plan)
        gap = 0 if low <= n <= high else min(abs(n - low), abs(n - high))
        if n and gap == 0:
            return plan
        if n and (best_gap is None or gap < best_gap):
            best, best_gap = plan, gap
    return best or _runs(count, rng, opening_real)


def plan_scenes(
    keep: list[list[float]],
    words: list[dict],
    looks: list[str],
    *,
    hidden: list[tuple[float, float]] | None = None,
    start_look: int = 0,
    opening_real: bool = True,
    min_s: float = MIN_SCENE_S,
    max_s: float = MAX_SCENE_S,
    alternate: bool = False,
) -> list[Scene]:
    """Scenes marked for a new background and given a look.

    By default (1-Dec) the visible scenes go in random runs of 1-3 (``rhythm``): a real run,
    then a run in one new place, then real again, about 40-50% new. Every scene of a new run
    shares that run's look, and no look is used for two runs in one video: when the looks run
    out, the remaining scenes stay real. ``alternate=True`` keeps the 18-Nov rule, every other
    scene with its own look.

    ``hidden`` are stretches of the cut where a full-screen card covers the picture. A scene that
    is mostly hidden is left alone and does not count in the rhythm.
    """
    scenes = group_scenes(keep, words, min_s=min_s, max_s=max_s)
    hidden = hidden or []
    visible: list[Scene] = []
    for s in scenes:
        s.hidden_share = _hidden_share(s.start_s, s.end_s, hidden)
        if s.hidden_share > HIDDEN_SHARE:
            s.reason = "mostly under a card"
        else:
            visible.append(s)
    if alternate:
        marks = [(i % 2 == 1) == opening_real for i in range(len(visible))]
    else:
        marks = rhythm(len(visible), _seed(keep), opening_real=opening_real)
    used = 0
    look: str | None = None
    for n, (s, new) in enumerate(zip(visible, marks)):
        starts_run = n == 0 or marks[n - 1] != new or alternate
        if not new:
            look = None
            s.reason = "opening" if n == 0 and opening_real else (
                "real (every other scene)" if alternate else "real (between new places)")
            continue
        if starts_run:
            look = looks[(start_look + used) % len(looks)] if looks and used < len(looks) else None
            if look is not None:
                used += 1
        if look is None:
            s.reason = "real (no look left for this video)"
            continue
        s.swap = True
        s.look = look
        s.reason = "new background"
    return scenes


def natural_runs(
    spans: list[tuple[int, int]], fps: int, looks: list[str],
    hidden: list[tuple[float, float]], seed: int,
) -> list[dict]:
    """Build half-open frame intervals. A run holds a location for one to three shots."""
    shots = []
    for a, b in spans:
        # A continuous walking take still has room for natural changes of place.
        parts = max(1, int((b - a) / (5 * fps) + 0.5))
        for i in range(parts):
            shots.append((a + (b-a)*i//parts, a + (b-a)*(i+1)//parts))
    visible = [i for i, (a, b) in enumerate(shots) if _hidden_share(a/fps, b/fps, hidden) <= HIDDEN_SHARE]
    marks = dict(zip(visible, rhythm(len(visible), seed), strict=True))
    groups = []
    next_look = seed % len(looks) if looks else 0
    look = None
    for i, (a, b) in enumerate(shots):
        if not looks or not marks.get(i):
            look = None
        elif look is None:
            look = looks[next_look % len(looks)]
            next_look += 1
        if groups and groups[-1]["look"] == look and groups[-1]["shots"] < RUN_MAX:
            groups[-1]["end"] = b
            groups[-1]["shots"] += 1
        else:
            groups.append({"start": a, "end": b, "look": look, "shots": 1})
    return groups
