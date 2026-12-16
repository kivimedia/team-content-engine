"""Creatorz style for a TCE edit (10-Nov-2026, Ziv: "can TCE have that as a styling option
where we choose Pill style or Creatorz style?").

Pill is today's look and the default; a video with no style set renders exactly as before.
Creatorz keeps TCE's own edit, the same lines in the same order, on TCE's own frame clock
(the engine's exact mode). That is what keeps his notes, Jennifer's check and the subtitles
working: they all read the render's keep. What changes is the look: punch-ins every couple of
seconds, phrase captions, text that pops on the key words, sound effects, a music bed.

The engine in ./engine is vendored from kivi-design-pack (kivi-video-pack/skills/creatorz-style/
engine); ./engine/VERSION names the commit. Which words pop is the one creative decision, and
it goes to the subscription worker; nothing here calls a metered API.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tce.production.creatorz.engine.creatorz_reel import compose_plan
from tce.production.creatorz.engine.creatorz_reel import cut as engine_cut
from tce.production.creatorz.engine.creatorz_reel import plan as engine_plan
from tce.production.retakes import CAPTION_GAP_S, EDIT_FPS, join_split_words
from tce.settings import settings

_log = logging.getLogger(__name__)

PILL, CREATORZ = "pill", "creatorz"
STYLES = (PILL, CREATORZ)
ENGINE_DIR = Path(__file__).parent / "engine"
MOMENTS_JOB = "video_creatorz_moments"
PROMPT_VERSION = "creatorz-moments-5"
# Exit 1 from the engine means a checklist line failed: the video is made, and the card says so.
ENGINE_OK = (0, 1)
_one_render = asyncio.Semaphore(1)

Status = Callable[[str], Awaitable[Any]]


class CreatorzFailed(Exception):
    """Why this video could not be made in Creatorz style, in a sentence for the card."""


@dataclass
class ReelResult:
    out: Path
    voice: Path
    shots: int
    checklist: list[list[str]]
    captions: list[list[Any]]
    backdrop: dict[str, Any] | None = None  # 18-Nov: the new-backgrounds step's report, when it ran
    studio_opening: dict[str, Any] | None = None


MAX_PICTURES = 8


def pictures_of(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """11-Nov: the pictures he attached to this video, in the order he added them."""
    raw = ((plan or {}).get("overrides") or {}).get("pictures") or []
    return [p for p in raw if isinstance(p, dict) and p.get("id") and p.get("file")]


def pictures_dir(recording: str | Path) -> Path:
    """Where a recording's pictures live: a folder next to it, like its other working files."""
    path = Path(recording)
    return path.with_name(f".{path.stem}-pictures")


def pictures_seen(pictures: list[dict[str, Any]]) -> list[list[str]]:
    """What the writer reads of the pictures: each id and its note."""
    return [[str(p["id"]), str(p.get("note") or "")] for p in pictures]


def pictures_json(upload_id: uuid.UUID | str, plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        {"id": p["id"], "note": p.get("note") or "", "w": p.get("w"), "h": p.get("h"),
         "url": f"/api/v1/production/uploads/{upload_id}/pictures/{p['id']}"}
        for p in pictures_of(plan)
    ]


def pictures_changed(plan: dict[str, Any] | None) -> bool:
    """A Creatorz video whose pictures are not the ones its last render was written with."""
    if style_of(plan) != CREATORZ:
        return False
    used = ((plan or {}).get("creatorz") or {}).get("pictures") or []
    return pictures_seen(pictures_of(plan)) != used


def with_picture_files(
    moments: list[dict[str, Any]], pictures: list[dict[str, Any]], folder: Path
) -> tuple[list[dict[str, Any]], list[str]]:
    """The moments as the engine reads them: each picture id becomes the file on disk. A
    picture whose file is gone is left out (never the render), and a strike that names a
    headline by its place in the list follows it. The saved moments keep the ids."""
    files = {p["id"]: Path(folder) / Path(str(p["file"])).name for p in pictures}
    missing: list[str] = []
    kept: list[tuple[int, dict[str, Any]]] = []
    for i, m in enumerate(moments):
        m = {k: v for k, v in m.items() if k != "price_image"}
        if m.get("type") == "headline" and m.get("price_picture"):
            image = files.get(m["price_picture"])
            if image and image.is_file():
                m["price_image"] = str(image.resolve())
            else:
                missing.append(str(m["price_picture"]))
        if m.get("type") == "insert":
            path = files.get(m.get("picture"))
            if path is None or not path.is_file():
                missing.append(str(m.get("picture")))
                continue
            m = {**m, "src": str(path.resolve())}
        kept.append((i, m))
    position = {i: new for new, (i, _m) in enumerate(kept)}
    out: list[dict[str, Any]] = []
    for _i, m in kept:
        if m.get("type") == "strike":
            if m.get("target") not in position:
                continue
            m = {**m, "target": position[m["target"]]}
        out.append(m)
    return out, missing


def style_of(plan: dict[str, Any] | None) -> str:
    style = ((plan or {}).get("overrides") or {}).get("style")
    return style if style in STYLES else PILL


def rendered_style(plan: dict[str, Any] | None) -> str:
    """7-Dec: the style the edit on the card was actually made in. A Creatorz render that could
    not run hands him the Pill version; before this, the card still lit Creatorz and a tap on it
    did nothing. An edit made before this was saved reads as its choice, as it always did."""
    made = (plan or {}).get("rendered_style")
    return made if made in STYLES else style_of(plan)


def missed_creatorz(plan: dict[str, Any] | None) -> str | None:
    """Why the Creatorz he chose is not the edit on the card, or None when it is."""
    if style_of(plan) != CREATORZ or rendered_style(plan) == CREATORZ:
        return None
    return str((plan or {}).get("style_failure") or "the Creatorz render did not finish")


def enabled_for(workspace_id: uuid.UUID | str | None) -> bool:
    """TCE_PRODUCTION_CREATORZ_WORKSPACES: a comma list of workspaces, or "*" for all. Config, like
    the workspace languages: a workspace not listed sees nothing new."""
    listed = [p.strip() for p in (settings.production_creatorz_workspaces or "").split(",") if p.strip()]
    pilots = {p.strip().lower() for p in (settings.studio_pilot_workspaces or "").split(",") if p.strip()}
    if "*" in listed:
        return True
    return workspace_id is not None and str(workspace_id).lower() in ({p.lower() for p in listed} | pilots)


def bed_for(upload_id: uuid.UUID) -> str | None:
    """A music bed from the library on this server, the same one for a video every time.
    No library, no bed: the words, the zooms and the sound effects still run."""
    folder = settings.production_creatorz_beds_dir
    if not folder or not Path(folder).is_dir():
        return None
    beds = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a"))
    if not beds:
        return None
    return str(beds[int(hashlib.sha256(str(upload_id).encode()).hexdigest(), 16) % len(beds)])


def engine_words(
    plan_words: list[dict[str, Any]], language: str = "en", anchors: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The plan's kept words as the engine reads them. "[sound]" marks a noise, not a word.
    In a French workspace a word the recogniser split ("d" + "'acheter") is one word, so
    its caption reads "d'acheter" (8-Dec); a word a caption note starts on stays its own."""
    words = [
        {"text": str(w["text"]), "start_s": float(w["start"]), "end_s": float(w["end"])}
        for w in plan_words
        if str(w.get("text") or "").strip() and str(w.get("text")) != "[sound]"
    ]
    return join_split_words(words, language, anchors)


def shots_for(keep: list[list[float]], words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The reel's shots with their words on the edit clock. Pure: the moments are chosen and
    checked against exactly what the engine will cut."""
    shots = engine_cut.build_exact_shots([(s, e) for s, e in keep], words, EDIT_FPS)
    engine_cut.timeline(shots)
    return shots


EDGE_WALK_S = 0.35


def tighten_keep(
    keep: list[list[float]], levels: list[float], words: list[dict[str, Any]], *,
    protect: list[list[float]] = (), transcript: list[dict[str, Any]] = (), thr_db: float = -40.0, gap_s: float = 0.28,
    min_run_s: float = 0.12, pad_in: float = 0.05, pad_out: float = 0.08, edge_db: float | None = None,
) -> list[list[float]]:
    """The Creatorz pace: no air. TCE's own edit keeps a natural rhythm (445b0c26: 12.3 s of its
    81 s were air at the edges of kept ranges); here each kept range shrinks to the voice inside
    it, and a real pause inside one becomes a jump cut. It only ever removes air: a word too
    quiet for the meter keeps its place, and a laugh kept on purpose stays."""
    hop, reach = 0.01, int(round(EDGE_WALK_S / 0.01))

    def edges(v0: float, v1: float, a: float, b: float) -> tuple[float, float]:
        """A word starts and ends softer than the meter's -40 dB. With the recording's own floor
        given, each edge follows the sound out to it, a breath at most ("It" on 445b0c26 opens
        100 ms before -40 dB, and cutting there is a clipped word)."""
        if edge_db is None:
            return v0, v1
        lo, hi, k0, k1 = int(round(a / hop)), min(len(levels), int(round(b / hop))), int(round(v0 / hop)), int(round(v1 / hop))
        for _ in range(reach):
            if k0 - 1 < lo or levels[k0 - 1] <= edge_db:
                break
            k0 -= 1
        for _ in range(reach):
            if k1 >= hi or levels[k1] <= edge_db:
                break
            k1 += 1
        return k0 * hop, k1 * hop

    out: list[list[float]] = []
    for a, b in keep:
        spans = []
        for v0, v1 in engine_cut.voiced_runs(levels, a, b, thr_db, gap_s, min_run_s):
            s0, s1 = edges(v0, v1, a, b)
            spans.append([max(a, s0 - pad_in), min(b, s1 + pad_out)])
        spans += [[max(a, p_a), min(b, p_b)] for p_a, p_b in protect if p_a < b and a < p_b]
        for w in words:
            mid = (w["start_s"] + w["end_s"]) / 2
            if a <= mid < b and not any(s <= mid < e for s, e in spans):
                spans.append([max(a, w["start_s"] - pad_in), min(b, w["end_s"] + pad_out)])
        # Only the loud middle of a word clears the meter: its soft start and tail are not air. A cut strictly inside a
        # word's own times is a clipped word, by the rule Jennifer's check reads (autoedit.word_marks, plus or minus
        # 30 ms), and "the cut starts inside You" was the first thing she said about this (445b0c26).
        for w in [*words, *transcript]:
            s_w, e_w = float(w["start_s"]), float(w["end_s"])
            if not (s_w < b and a < e_w):  # any overlap: a first word's times can stretch back over silence
                continue
            for span in spans:
                if s_w + 0.03 < span[0] < e_w - 0.03:
                    span[0] = max(a, s_w - pad_in)
                if s_w + 0.03 < span[1] < e_w - 0.03:
                    span[1] = min(b, e_w + pad_out)
        merged: list[list[float]] = []
        for s, e in sorted(spans):
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        out.extend([round(s, 3), round(e, 3)] for s, e in merged)
    return out


def moments_key(
    keep: list[list[float]], words: list[dict[str, Any]], pictures: list[dict[str, Any]] = ()
) -> str:
    """The moments belong to these words on this cut, with these pictures; anything else asks again."""
    parts: list[Any] = [keep, [[w["text"], w["start_s"]] for w in words], PROMPT_VERSION]
    if pictures:  # a video with no pictures keeps the key it had
        parts.append(pictures_seen(list(pictures)))
    body = json.dumps(parts)
    return hashlib.sha256(body.encode()).hexdigest()[:20]


def _opening_moments(opening, keep, moments):
    """Keep a saved decorative headline from replacing the selected hook and its speech."""
    if not opening or opening.get("state") != "ready" or opening.get("id") not in {
        "punch-in", "big-number", "window-grow", "comment-answer", "outline-behind-title",
    }:
        return moments
    starts, elapsed = [], 0.0
    for a, b in keep:
        starts.append(elapsed)
        elapsed += b - a
    omit = set()
    for i, m in enumerate(moments):
        if m.get("type") != "headline" or any(m.get(k) for k in (
            "trend_cue", "beat_grid", "book_title", "price_picture", "price_image",
        )) or m.get("text") in (opening.get("format_labels") or ()):
            continue
        at = m.get("at")
        pick = at.get("pick") if isinstance(at, dict) else None
        if isinstance(pick, int) and 0 <= pick < len(starts):
            stop = 4.0 if opening["id"] == "big-number" else min(opening.get("end_s", 3.0), 4.0)
            if starts[pick] >= stop:
                continue
            # Do not suppress a later headline in a long unbroken shot.
            if starts[pick] + keep[pick][1] - keep[pick][0] > stop:
                token = str(at.get("word", "")).casefold().strip(".,!?")
                if not any(starts[pick] <= w["s"] < stop and
                           w["text"].casefold().strip(".,!?") == token for w in opening.get("words", [])):
                    continue
            omit.add(i)
    if not omit:
        return moments
    omit.update(i for i, m in enumerate(moments) if m.get("type") == "strike" and m.get("target") in omit)
    retained = {i: m for i, m in enumerate(moments) if i not in omit}
    index = {old: new for new, old in enumerate(retained)}
    return [dict(m, target=index[m["target"]]) if m.get("type") == "strike" and m.get("target") in index
            else m for m in retained.values()]


def reel_plan(
    *, src: Path, words_path: Path, keep: list[list[float]], lang: str, work: Path,
    moments: list[dict[str, Any]], punchline: int | None, bed: str | Path | None,
    sound_delay_ms: int = 0,
    caption_gap_s: float = CAPTION_GAP_S, caption_anchors: list[dict[str, Any]] | None = None,
    accent: list[int] | None = None, studio_opening: dict | None = None, studio_pictures: dict | None = None,
) -> dict[str, Any]:
    # T-25711: his color from the hook studio; without it the engine picks one from the footage.
    color = {"accent": list(accent)} if accent else {}
    # 19-Nov: only a recording whose lips trail its sound carries the key (media.sound_delay_for).
    late = {"sound_delay_ms": int(sound_delay_ms)} if sound_delay_ms and sound_delay_ms > 0 else {}
    return {
        **late,
        **color,
        **({"studio_opening": studio_opening, "studio_pictures": studio_pictures or {}} if studio_opening else {}),
        "schema": engine_plan.SCHEMA,
        "source": str(src),
        "words": str(words_path),
        "lang": lang,
        "grade": "golden",
        "fps": EDIT_FPS,
        "exact": True,
        "caption_gap_s": caption_gap_s,
        "caption_anchors": caption_anchors or [],
        "work": str(work),
        "out": str(Path(work) / "reel.mp4"),
        "picks": [{"span": [s, e]} for s, e in keep],
        "moments": _opening_moments(studio_opening, keep, moments),
        "punchline": punchline,
        "bed": str(bed) if bed else None,
        "length_range": [5, 3600],  # a full edit, not a 40 second reel
    }


# ---------------------------------------------------------------- the moments
_COMMON = {"at", "until", "sound", "gain"}
_ALLOWED: dict[str, set[str]] = {
    "headline": _COMMON | {"text", "color", "look", "place", "size", "check", "book_title", "beat_grid", "trend_cue"},
    "strike": {"target", "at", "until", "sound", "gain"},
    "pair": _COMMON | {"light", "bold", "color", "size", "bold_at"},
    "badge": _COMMON | {"text", "color", "side"},
    "bubble": _COMMON | {"lines"},
    "tag": _COMMON | {"text"},
    "card_grid": {"at", "until", "title", "title_color", "cells", "filled", "labels", "empty_label", "ticks"},
    "card_list": {"at", "until", "items", "ticks"},
    "card_stat": {"at", "until", "text", "label"},
    "whip": {"at"},
    "flash": {"at", "sound", "gain"},
    "riser": {"into", "gain"},
    "sound": {"name", "at", "gain"},
    # 11-Nov: one of his own pictures, by its id; the file is found at render time, never named by the writer
    "insert": {"at", "until", "picture", "source_credit", "response_at"},
}
# The engine draws white or the video's ONE accent color (10-Nov: five glowing colors in one video read as
# cheap). The old color names are still accepted from saved plans; each means "accent".
_COLORS = {"white", "accent", "yellow", "green", "cyan", "red"}
_LOOKS = {"plain", "extrude", "neon"}
_PLACES = {"sky", "top", "chest", "low"}
_SOUNDS = {"whoosh", "tick", "ding", "flash", "riser"}
_MID = {"pair", "bubble", "card_grid", "card_list", "card_stat", "insert"}
_CAPS = {"card_stat": 2, "whip": 4}  # the most of each in one video: a cutaway that repeats stops being one


def _tidy(raw: dict[str, Any]) -> dict[str, Any]:
    """Only the fields the engine reads, with values it can draw."""
    kind = raw["type"]
    m = {k: v for k, v in raw.items() if k in _ALLOWED[kind]}
    m["type"] = kind
    if kind == "card_stat" and m.get("text") is not None:
        m["text"] = str(m["text"])
    for field, allowed in (("color", _COLORS), ("title_color", _COLORS), ("look", _LOOKS), ("sound", _SOUNDS)):
        if field in m and m[field] not in allowed:
            del m[field]
    if kind == "headline" and "place" in raw and raw.get("place") not in _PLACES:
        m["place"] = "top"
    return m


def _missing(m: dict[str, Any]) -> str | None:
    kind = m["type"]
    required = {
        "headline": ["text", "at"], "pair": ["light", "bold", "at"], "badge": ["text", "at"], "bubble": ["lines", "at"],
        "tag": ["text", "at"], "card_grid": ["title", "at"], "card_list": ["items", "at"], "flash": ["at"],
        "riser": ["into"], "sound": ["name", "at"], "strike": ["target", "at"], "card_stat": ["text", "at"],
        "whip": ["at"], "insert": ["picture", "at"],
    }[kind]
    for field in required:
        if not m.get(field) and m.get(field) != 0:
            return f"it has no {field}"
    if kind == "sound" and m["name"] not in _SOUNDS:
        return f"there is no sound called {m['name']}"
    max_chars = 120 if kind == "headline" and m.get("book_title") is True else 40
    for field in ("text", "bold"):
        if isinstance(m.get(field), str) and len(m[field]) > max_chars:
            return f"its {field} is too long for the screen"
    if kind == "card_list" and not (isinstance(m["items"], list) and 1 <= len(m["items"]) <= 6):
        return "a list card holds 1 to 6 lines"
    if kind == "bubble" and not (isinstance(m["lines"], list) and 1 <= len(m["lines"]) <= 3):
        return "a bubble holds 1 to 3 lines"
    if kind == "card_stat" and len(str(m["text"])) > 6:
        return "a number card holds one short number, like 80% or 3x"
    if kind == "card_stat" and len(str(m.get("label") or "")) > 28:
        return "its label is too long for the screen"
    return None


def _slot(m: dict[str, Any]) -> str | None:
    kind = m["type"]
    if kind == "headline":
        return "middle" if m.get("place") in ("chest", "low") else "top"
    if kind in _MID:
        return "middle"
    return kind if kind in ("badge", "tag") else None


def clean_moments(
    raw: Any, shots: list[dict[str, Any]], lang: str, pictures: list[dict[str, Any]] = ()
) -> tuple[list[dict[str, Any]], list[str]]:
    """What the writer gave, checked against the real cut: what the engine can draw, and a
    sentence for each thing it cannot, so the writer can be told once. One bad pop never
    costs the render. An insert names one of the video's pictures, each at most once."""
    picture_ids = {str(p["id"]) for p in pictures}
    shown: set[str] = set()
    edit = {"shots": shots, "duration": shots[-1]["out_out"] if shots else 0.0, "lang": lang}
    problems: list[str] = []
    kept: list[dict[str, Any]] = []  # {"raw_index", "m", "t0", "t1"}
    entries = raw if isinstance(raw, list) else []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or entry.get("type") not in _ALLOWED:
            problems.append(f"moment {i}: unknown type {entry.get('type') if isinstance(entry, dict) else entry!r}")
            continue
        m = _tidy(entry)
        if m["type"] == "insert" and not picture_ids:
            problems.append(f"moment {i} (insert): this video has no pictures, so there is nothing to cut away to")
            continue
        why = _missing(m)
        if why:
            problems.append(f"moment {i} ({m['type']}): {why}")
            continue
        if m["type"] == "insert":
            pid = str(m["picture"])
            if pid not in picture_ids:
                problems.append(f"moment {i} (insert): there is no picture {pid}; use an id from the pictures list")
                continue
            if pid in shown:
                problems.append(f"moment {i} (insert): picture {pid} is already shown; show each picture once")
                continue
        try:
            built = compose_plan.build({"moments": [m]}, edit)
        except (engine_plan.CueError, KeyError, TypeError, ValueError, IndexError, StopIteration) as exc:
            problems.append(f"moment {i} ({m['type']}): {str(exc)[:160]}")
            continue
        if built.get("dropped"):
            # 11-Nov: the engine does not show a tag that repeats the caption under it (Ziv at 0:06,
            # "its weird to show twice the same caption"); the writer hears why, once
            problems.append(
                f"moment {i} ({m['type']}): it repeats what he says on that line. A tag names what comes "
                "next, in words he does not say there"
            )
            continue
        items = built["items"]
        t0, t1 = (items[0]["t0"], items[0]["t1"]) if items else (None, None)
        slot = _slot(m)
        clash = next(
            (k for k in kept if slot and _slot(k["m"]) == slot and t0 < k["t1"] - 0.01 and k["t0"] < t1 - 0.01), None
        )
        if clash is not None:
            problems.append(f"moment {i} ({m['type']}): overlaps moment {clash['raw_index']} in the same place on screen")
            continue
        most = _CAPS.get(m["type"])
        if most is not None and sum(1 for k in kept if k["m"]["type"] == m["type"]) >= most:
            problems.append(f"moment {i} ({m['type']}): a video holds at most {most} of these")
            continue
        kept.append({"raw_index": i, "m": m, "t0": t0, "t1": t1})
        if m["type"] == "insert":
            shown.add(str(m["picture"]))
    # A strike names a headline by its place in the list, and the list may just have shrunk.
    position = {k["raw_index"]: new for new, k in enumerate(kept)}
    final: list[dict[str, Any]] = []
    dropped: set[int] = set()
    for k in kept:
        if k["m"]["type"] != "strike":
            continue
        target = k["m"].get("target")
        hit = next((x for x in kept if x["raw_index"] == target), None)
        if hit is None or hit["m"]["type"] != "headline":
            problems.append(f"moment {k['raw_index']} (strike): moment {target} is not a headline that was kept")
            dropped.add(k["raw_index"])
    survivors = [k for k in kept if k["raw_index"] not in dropped]
    position = {k["raw_index"]: new for new, k in enumerate(survivors)}
    for k in survivors:
        m = dict(k["m"])
        if m["type"] == "strike":
            m["target"] = position[m["target"]]
        final.append(m)
    return final, problems


MOMENTS_SYSTEM = """You direct short talking-head videos in the Creatorz style: fast, punchy, one idea at a time.
You get the lines of a finished edit, numbered, each with how long it lasts. Choose where text pops on screen and
where the picture cuts away from the speaker.

Answer with JSON only: {"moments": [...], "punchline": <line number or null>}.

Rules:
- About one moment every 3 to 4 seconds of video, and never more than 4.5 seconds without one.
- Pop the word that carries the point, never filler.
- "word" in a cue must be a word exactly as written in THAT line. Cue: {"pick": <line number>, "word": "..."} or {"pick": <line number>, "at": "start"} or "end".
- Write on-screen text in the same language as the lines. Headlines are 1 to 3 words; UPPERCASE for Latin letters.
- The video has ONE accent color, picked from the footage. "color" is "white" or "accent", nothing else. Use accent for the few words that matter most, white for the rest.
- You never choose where text sits: the engine finds the free spot and keeps every word off the speaker's face.
- Screen places: top (headline), middle (headline with place "chest", pair, bubble, cards), badge, tag. Never two at once in one place.
- A moment lasts until the end of its line unless you give "until" (a cue).
- Never put on screen the words the caption is already saying: a headline with his own words takes the caption's place for a beat.
- A headline is ONE BEAT, about a second, whatever its "until" says. It cannot cover a stretch: over several lines in a row, put a moment on each.
- Give the eye a rest from the face: a talking head with nothing else for 20 seconds is too long. Use the full-screen cards for that.

Types:
- headline: text, color, place ("top", or "chest" to take the caption line for one beat)
- pair: light (small first line), bold (big line), at, bold_at (cue where the bold line lands)
- badge: text (a short number)
- bubble: lines (1 to 3 short lines), for a sentence someone said
- tag: text, a small handwritten label that names what comes next ("the fix:", "step 2"), never the words of the line it shows on: the caption already says them
- strike: target (the index in your moments list of a headline), at: a red line through the old or wrong idea
- card_list: items (2 to 4 short lines), at, until, ticks: a FULL-SCREEN checklist. The picture cuts to it at "at" and again for a beat at every tick. "ticks" is a list with one cue per item, at the word where the speaker gets to that item (or "spread" when the items are not said one by one). At most one every 30 seconds.
- card_stat: text (ONE number, like "80%" or "3x"), label (2 to 4 words under it), at: a FULL-SCREEN number for a second and a half, for the one number that matters. At most 2 in a video.
- card_grid: title, cells (3 to 6), filled (cell numbers, the first cell is 0), labels ("Week {n}"), empty_label, at, until: a FULL-SCREEN row of boxes; rarely
- whip: at ({"pick": N, "at": "start"}): a fast blur across the cut into line N, where the talk turns to a new part. At most 4 in a video, never closer than 12 seconds apart.
- flash: at: a white flash before a turn in the story, rarely
- insert: picture (an id from the pictures list), at: a cue on the word where he talks about it. A full-screen cutaway for a second and a half. Only pictures from the list; each at most once.

"punchline" is the line number of the single strongest line.

Example: {"moments": [{"type": "headline", "text": "PRICE", "color": "accent", "place": "top", "at": {"pick": 0, "word": "price,"}},
{"type": "strike", "target": 0, "at": {"pick": 0, "word": "calendar."}},
{"type": "pair", "light": "here's what he", "bold": "NEVER SAID", "at": {"pick": 3, "word": "Here's"}, "bold_at": {"pick": 3, "word": "never"}},
{"type": "card_stat", "text": "80%", "label": "said yes", "at": {"pick": 5, "word": "80%"}},
{"type": "whip", "at": {"pick": 6, "at": "start"}},
{"type": "tag", "text": "the fix:", "at": {"pick": 6, "at": "start"}},
{"type": "card_list", "items": ["Every two weeks", "Same help"], "at": {"pick": 7, "at": "start"}, "until": {"pick": 8, "at": "end"},
 "ticks": [{"pick": 7, "word": "two"}, {"pick": 8, "word": "help"}]}],
"punchline": 3}"""

MOMENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "moments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"type": {"type": "string", "enum": sorted(_ALLOWED)}},
                "required": ["type"],
                "additionalProperties": True,
            },
        },
        "punchline": {"type": ["integer", "null"]},
    },
    "required": ["moments"],
    "additionalProperties": False,
}


_LANGUAGE_NAMES = {"he": "Hebrew", "fr": "French"}  # 8-Dec: a French workspace's lines are French


def moments_prompt(shots: list[dict[str, Any]], lang: str, pictures: list[dict[str, Any]] = ()) -> str:
    lines = [
        f"[{s['pick']}] ({s['out_out'] - s['out_in']:.1f}s) {s['text']}" for s in shots if s.get("text")
    ]
    length = shots[-1]["out_out"] if shots else 0.0
    text = (
        f"Language: {_LANGUAGE_NAMES.get(lang, 'English')}. The video is {length:.0f} seconds long, so about "
        f"{max(1, round(length / 3.5))} moments.\n\nLines:\n" + "\n".join(lines)
    )
    if pictures:
        text += "\n\nPictures he added (show each one at most once, when he talks about what it shows):\n" + "\n".join(
            f"[{pid}] {note}" for pid, note in pictures_seen(list(pictures))
        )
    return text


Ask = Callable[[str, str, dict[str, Any], int], Awaitable[dict[str, Any]]]


def _punchline(answer: dict[str, Any], shots: list[dict[str, Any]]) -> int | None:
    p = answer.get("punchline")
    return p if isinstance(p, int) and not isinstance(p, bool) and 0 <= p < len(shots) else None


QUIET_MAX_S = 5.0  # the engine's own checklist line: a text moment at least every 5 seconds


def quiet_gaps(moments: list[dict[str, Any]], shots: list[dict[str, Any]], lang: str) -> list[tuple[float, float]]:
    """Stretches of the video where nothing pops for longer than the style allows, as
    (from, to) in seconds. What counts is when a moment STARTS (and each tick of a card): a
    headline is a one-second beat, so it does not fill the lines after it (11-Nov: the writer
    let one headline cover four lines and 7 seconds had nothing on screen)."""
    if not shots:
        return []
    edit = {"shots": shots, "duration": shots[-1]["out_out"], "lang": lang}
    try:
        items = compose_plan.build({"moments": moments}, edit)["items"]
    except (engine_plan.CueError, KeyError, TypeError, ValueError, IndexError, StopIteration):
        return []
    marks = sorted({0.0, edit["duration"]} | {it["t0"] for it in items} | {t for it in items for t in it.get("ticks", [])})
    return [(a, b) for a, b in zip(marks, marks[1:]) if b - a > QUIET_MAX_S]


def _line_at(shots: list[dict[str, Any]], t: float) -> int:
    return next((s["pick"] for s in shots if s["out_in"] <= t < s["out_out"]), shots[-1]["pick"])


def _hole_sentences(holes: list[tuple[float, float]], shots: list[dict[str, Any]]) -> list[str]:
    return [
        f"nothing pops between {a:.0f} s and {b:.0f} s (lines {_line_at(shots, a + 0.05)} to {_line_at(shots, b - 0.05)}): "
        "add a moment there. A headline is one beat and does not cover the lines after it"
        for a, b in holes
    ]


async def get_moments(
    shots: list[dict[str, Any]], lang: str, ask: Ask, pictures: list[dict[str, Any]] = (), hook: Any = None,
    fmt: Any = None, style: str = "",
) -> dict[str, Any]:
    """The writer's moments, checked. Anything wrong goes back once with the exact reasons,
    a stretch with nothing on screen included; after that the good ones go ahead and the
    rest are dropped.

    With `hook` (the hook library's pick for this topic, T-25711) the writer is asked to
    open with it, and the opening is put in by rule when its answer does not. With `fmt`
    (a trend format on the topic, T-25834) each of its words goes on screen as he says it.
    `style` is the block of his style examples (style_examples.directive, T-28115); a trend
    format is its own recipe, so with `fmt` the style block is left out."""
    from tce.hooks import edit_open, format_edit

    prompt = moments_prompt(shots, lang, pictures) + edit_open.directive(hook, list(pictures)) + format_edit.directive(fmt)
    if style and fmt is None:
        prompt += style
    try:
        answer = await ask(prompt, MOMENTS_SYSTEM, MOMENTS_SCHEMA, 0)
    except CreatorzFailed:
        if fmt is None:
            raise
        answer = {"moments": []}
    moments, problems = clean_moments(answer.get("moments"), shots, lang, pictures)
    holes = quiet_gaps(moments, shots, lang) if moments else []
    problems = problems + _hole_sentences(holes, shots)
    if problems:
        again = (
            prompt + "\n\nYour last answer could not be used as it was:\n- " + "\n- ".join(problems[:30])
            + "\n\nLast answer:\n" + json.dumps(answer.get("moments"), ensure_ascii=False)[:12000]
            + "\n\nSend the whole list again with these fixed."
        )
        try:
            second = await ask(again, MOMENTS_SYSTEM, MOMENTS_SCHEMA, 1)
        except CreatorzFailed:
            second = None
        if second is not None:
            better, _still = clean_moments(second.get("moments"), shots, lang, pictures)
            # fewer quiet stretches wins; with the same number, the answer that kept more moments
            was = (len(holes) if moments else 10**6, -len(moments))
            now = (len(quiet_gaps(better, shots, lang)) if better else 10**6, -len(better))
            if now <= was:
                moments, answer = better, second
    for moment in moments:
        moment.pop("trend_cue", None)
        moment.pop("beat_grid", None)
        moment.pop("book_title", None)
        moment.pop("response_at", None)
    opening = ""
    if hook is not None:
        opened, opening = edit_open.ensure_opening(moments, shots, hook, list(pictures))
        if opened != moments:
            # what the rule put in goes through the same checks as the writer's answer
            checked, _ = clean_moments(opened, shots, lang, pictures)
            if checked and checked[0] == opened[0]:
                moments = checked
            elif opening.startswith("Opens with"):
                opening = f"The edit could not open with {hook.name}: it did not fit the opening lines."
    if fmt is not None:
        followed, sentence, words = format_edit.ensure_beats(
            moments, shots, fmt, keep_first=opening.startswith("Opens with")
        )
        if words or followed != moments:
            # the rule's words go through the same checks; any the engine refuses are said
            checked, _ = clean_moments(followed, shots, lang, pictures)
            kept = [w for w in words if any(format_edit._is_beat(m, w) for m in checked)]
            moments = checked
            rejected = [w for w in words if w not in kept]
            if rejected:
                sentence = ("Applied " + ", ".join(kept) + ". " if kept else "") + (
                    "Could not place " + ", ".join(rejected) + " at its required time."
                )
        # Only the explicitly cleared source may ever become a reaction insert.
        # Scrub writer suggestions even when an upload is missing or ambiguous.
        if fmt.id == "sourced-reaction":
            moments = [m for m in moments if m.get("type") != "insert"]
        extra, finish = format_edit.finishing(fmt, shots, list(pictures), moments)
        if extra:
            # Source footage may only be shown on the explicit licensed-source path.
            previous = [m for m in moments if m.get("type") != "insert"] if fmt.id == "sourced-reaction" else moments
            ordered = previous[:1] + extra + previous[1:] if opening.startswith("Opens with") else extra + previous
            checked, _ = clean_moments(ordered, shots, lang, pictures)
            if fmt.id == "sourced-reaction":
                finish = ("Source image and credit applied." if all(m in checked for m in extra)
                          else "Source treatment incomplete. Check the source picture and credit before exporting.")
            moments = checked
        if finish:
            sentence = " ".join(part for part in (sentence, finish) if part)
        opening = f"{opening.rstrip('.')}. {sentence}" if opening and sentence else (opening or sentence)
    if not moments and fmt is None:
        raise CreatorzFailed("the writer of the text moments gave nothing that fits this video")
    return {"moments": moments, "punchline": _punchline(answer, shots), **({"opening": opening} if opening else {}),
            **({"format_receipt": format_edit.receipt(fmt, shots, moments)} if fmt is not None else {})}


# ---------------------------------------------------------------- the engine
_PROGRESS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^cut: (\d+) shots"), r"cut into \1 shots, grading the picture"),
    (re.compile(r"^masks: (\d+)/(\d+)"), r"finding you in the frames so text can sit behind your head (\1 of \2)"),
    (re.compile(r"^compose: frame (\d+)/(\d+)"), r"drawing the captions, text and zooms, frame \1 of \2"),
    (re.compile(r"^mix: "), "mixing your voice, the music and the sound effects"),
    (re.compile(r"^(PASS|FAIL|INFO) "), "measuring the finished video"),
    # 18-Nov: the new-backgrounds step, between the cut and the masks.
    (re.compile(r"^backdrop: scene (\d+)/(\d+) .*from an earlier render"), r"new backgrounds, scene \1 of \2 is already drawn"),
    (re.compile(r"^backdrop: scene (\d+)/(\d+) .*sent \(try 1"), r"new backgrounds, drawing scene \1 of \2 (about a minute and a half each)"),
    (re.compile(r"^backdrop: scene (\d+)/(\d+) .*sent \(try 2"), r"new backgrounds, scene \1 of \2 did not pass its check, drawing it once more"),
    (re.compile(r"^backdrop: scene (\d+)/(\d+) kept real"), r"new backgrounds, scene \1 of \2 keeps its real background"),
    (re.compile(r"^backdrop: joined (\d+)/(\d+)"), r"new backgrounds on \1 of \2 scenes, putting the picture back together"),
]


# 14-Dec (James, new-client test): "preparing the footage" stood for most of a 7-minute
# change, with nothing saying how long or whether he could leave. It runs on the server.
PREPARING = ("Creatorz style: preparing the footage. This takes several minutes (about 7 the "
             "last time we timed it); you can leave this page, it keeps going.")
WAITING_TURN = ("Creatorz style: waiting for the video ahead of this one to finish; you can leave "
                "this page, it starts by itself.")


def progress_sentence(line: str) -> str | None:
    for pattern, text in _PROGRESS:
        found = pattern.match(line.strip())
        if found:
            return "Creatorz style: " + found.expand(text)
    return None


def _wrapper() -> list[str]:
    """A memory cap and low priority, so a video can never crowd the server (29-Oct: runaway
    parallel jobs froze the box). Not the box-wide heavy-job queue: that is for builds and test
    suites, and a video he is waiting for must not sit behind an hours-long build, any more than
    a Pill render does. One Creatorz render runs at a time (_one_render). Where there is no
    systemd (a PC), the engine runs directly."""
    if not shutil.which("systemd-run"):
        return []
    return ["systemd-run", "--user", "--scope", "--quiet", "-p", "MemoryMax=6G", "-p", "MemorySwapMax=1G", "--", "nice", "-n", "10"]


def _engine_env() -> dict[str, str]:
    env = dict(os.environ, PYTHONUNBUFFERED="1", OMP_NUM_THREADS="6")
    if hasattr(os, "getuid"):  # the memory cap needs the user's systemd, which pm2 does not hand down
        runtime = f"/run/user/{os.getuid()}"
        env.setdefault("XDG_RUNTIME_DIR", runtime)
        env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    return env


def _stop(proc: asyncio.subprocess.Process) -> None:
    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError):
        pass


def _last_error(tail: list[str]) -> str:
    return next((t for t in reversed(tail) if not re.match(r"^(PASS|FAIL|INFO|compose:|masks:|cut:|backdrop:)", t)), "no output")[:200]


async def _run_stage(
    command: list[str], work: Path, on_status: Status, timeout_s: float, env: dict[str, str] | None = None,
) -> tuple[int | None, list[str]]:
    """One run of the engine (or of a step beside it): its exit code and its last lines.
    Raises TimeoutError when it runs past ``timeout_s``; the process is stopped either way."""
    proc = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd=str(work),
        env=env or _engine_env(), start_new_session=hasattr(os, "killpg"),
    )
    tail: list[str] = []
    last = ""

    async def read() -> None:
        nonlocal last
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            if line:
                tail[:] = (tail + [line])[-12:]
            said = progress_sentence(line)
            if said and said != last:
                last = said
                await on_status(said)
        await proc.wait()

    try:
        await asyncio.wait_for(read(), timeout=timeout_s)
    finally:
        if proc.returncode is None:
            _stop(proc)
    return proc.returncode, tail


async def _run_backdrop(plan_path: Path, work: Path, on_status: Status, backdrop: dict[str, Any]) -> None:
    """18-Nov: every other scene of the cut redrawn in another part of the village, by a paid
    video model, before anything is drawn on top. It runs under the engine's Python with the
    engine's memory cap. Never a reason for the render to fail: whatever happens here, the cut's
    picture is either changed whole or left as it was, and the render goes on."""
    from tce.production.backdrop import config as backdrop_config

    python = settings.production_creatorz_python or sys.executable
    told = work / "backdrop.cfg.json"
    told.write_text(json.dumps({**backdrop, "engine_dir": str(ENGINE_DIR)}), encoding="utf-8")
    command = [*_wrapper(), python, "-P", str(backdrop_config.CLI), str(plan_path), str(told)]
    # The key goes by the environment, never on a command line another user could read.
    env = _engine_env()
    if backdrop.get("method") != "local":
        env["TCE_BACKDROP_KEY"] = settings.production_backdrop_key
    await on_status("Creatorz style: new backgrounds, choosing the scenes")
    try:
        code, tail = await _run_stage(command, work, on_status, settings.production_backdrop_timeout_s, env)
        why = "" if code == 0 else f"exit {code}: {(tail or ['no output'])[-1][:160]}"
    except TimeoutError:
        why = f"it ran past {settings.production_backdrop_timeout_s / 60:.0f} minutes"
    except OSError as exc:
        why = str(exc)[:160]
    if why:
        _log.warning("backdrop step for %s did not finish (%s); the real backgrounds stay", work.name, why)
        await on_status("Creatorz style: the new backgrounds could not be made, keeping the real ones")


async def _run_engine(
    plan_path: Path, work: Path, on_status: Status, backdrop: dict[str, Any] | None = None,
) -> list[str]:
    python = settings.production_creatorz_python or sys.executable
    limit = settings.production_creatorz_timeout_s

    async def stage(name: str, ok: tuple[int, ...], left_s: float) -> list[str]:
        command = [*_wrapper(), python, "-P", str(ENGINE_DIR / "reel.py"), name, str(plan_path)]
        try:
            code, tail = await _run_stage(command, work, on_status, left_s)
        except TimeoutError as exc:
            raise CreatorzFailed(f"the render ran past {limit / 60:.0f} minutes") from exc
        if code not in ok:
            raise CreatorzFailed(f"the engine stopped (exit {code}): {_last_error(tail)}")
        return tail

    if not backdrop:
        return await stage("all", ENGINE_OK, limit)
    # The same stages "all" runs, one at a time, with the new backgrounds between the cut and
    # everything that reads its picture. The step's own minutes do not count against the engine's.
    used = 0.0
    tail: list[str] = []
    for name in ("cut", "masks", "compose", "mix", "measure"):
        began = time.monotonic()
        tail = await stage(name, ENGINE_OK if name == "measure" else (0,), max(1.0, limit - used))
        used += time.monotonic() - began
        if name == "cut":
            await _run_backdrop(plan_path, work, on_status, backdrop)
    return tail


async def render_reel(
    *, src: Path, words: list[dict[str, Any]], keep: list[list[float]], lang: str, work: Path,
    moments: list[dict[str, Any]], punchline: int | None, bed: str | None, on_status: Status,
    backdrop: dict[str, Any] | None = None, sound_delay_ms: int = 0,
    caption_gap_s: float = CAPTION_GAP_S, caption_anchors: list[dict[str, Any]] | None = None,
    accent: list[int] | None = None, studio_opening: dict | None = None, studio_pictures: dict | None = None,
) -> ReelResult:
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    if any(m.get("beat_grid") == 120 for m in moments):
        from tce.hooks import montage

        bed = str(await montage.beat_bed(work))
    words_path = work / "words.json"
    plan_path = work / "plan.json"
    words_path.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    plan_path.write_text(
        json.dumps(
            reel_plan(
                src=src, words_path=words_path, keep=keep, lang=lang, work=work, moments=moments,
                punchline=punchline, bed=bed, sound_delay_ms=sound_delay_ms,
                caption_gap_s=caption_gap_s, caption_anchors=caption_anchors, accent=accent,
                studio_opening=studio_opening, studio_pictures=studio_pictures,
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    if _one_render.locked():
        await on_status(WAITING_TURN)
    async with _one_render:
        await on_status(PREPARING)
        tail = await _run_engine(plan_path, work, on_status, backdrop)
    out, voice = work / "reel.mp4", work / "voice.wav"
    if not out.exists() or out.stat().st_size == 0 or not voice.exists():
        # exit 1 is also what a crash returns, not only a failed checklist line
        raise CreatorzFailed(f"the engine stopped without a video: {_last_error(tail)}")
    read = lambda name: json.loads((work / name).read_text(encoding="utf-8"))  # noqa: E731
    return ReelResult(
        out=out, voice=voice, shots=len(read("edit.json")["shots"]), checklist=read("checklist.json"),
        captions=[list(c) for c in read("events.json")["captions"]],
        studio_opening=read("events.json").get("studio_opening"),
        backdrop=read("backdrop.json") if backdrop and (work / "backdrop.json").exists() else None,
    )
