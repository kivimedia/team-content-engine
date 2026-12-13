"""The decision pack: what he needs to decide on an idea without asking a question.

On the 18 Nov call 6 of 11 ideas could not be decided as they were put to him,
because the call read only the big idea: the takeaway was empty on all 11, why
now on 8, and the evidence was a bare label ("From your call"). Everything a
decision needs was already in TCE (the dated moments behind the idea, the
lessons drawn from them, the script's points), just never put in front of him.

This arranges what is stored. It invents nothing and calls no model: why now
comes from a date that is on record, the evidence lines are the stored lessons
of the cited moments, a takeaway not yet written is offered from the script's
closing point and marked as proposed, and anything still missing is named, so
the call says "not ready yet: no why now" instead of skipping the block.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

# The seed brief writes this for every news idea. It says nothing about the
# idea, so it does not count as a reason it matters now.
NEWS_TEMPLATE_PREFIX = "This is tied to something that just changed"

_SOURCE_WORDS = {
    "fathom_meeting": "your call",
    "meeting": "your call",
    "github_commit_group": "your code",
    "github_commit": "your code",
    "news_item": "the news",
    "standing_fact": "your notes",
}

EVIDENCE_LINES = 2
POINTS = 3

MISSING_WORDS = {
    "why_now": "why now",
    "evidence": "what the source said",
    "takeaway": "a takeaway",
    "points": "the points the video would make",
    "angle": "your angle",
}

# Without these three he cannot decide on the spot.
REQUIRED = ("why_now", "evidence", "takeaway")

# Words a minute he speaks on camera, for "about N seconds" (150 a minute).
WORDS_A_SECOND = 2.5


def _clip(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "..."


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _day(when: datetime) -> str:
    return f"{when.day} {when.strftime('%b')}"


def _first_sentence(text: str) -> str:
    text = _clip(text, 400).rstrip(".")
    match = re.match(r"(.+?[.!?])(\s|$)", text + ".")
    return (match.group(1) if match else text).strip()


def news_excerpt(raw: str | None, pitch: str, angle: str | None = None) -> str:
    """Find the source sentence about this pitch before shortening a long announcement."""
    from tce.editorial.dedupe import tokens

    raw = (raw or "").strip()
    if len(raw) <= 220:
        return raw
    wanted = tokens(pitch)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", raw)
    # The pitch tends to repeat the vendor's headline. The public angle picks
    # out the behavior the creator means to show inside that announcement.
    angle_words = tokens(angle)

    def relevance(item: str) -> int:
        words = tokens(item)
        return len(words & wanted) + len(words & angle_words)

    sentence = max(sentences, key=relevance)
    return _clip(sentence, 220)


def _source_words(kind: Any) -> str:
    return _SOURCE_WORDS.get(str(kind or ""), "a source")


def _why_now(values: dict[str, Any], evidence: list[dict[str, Any]]) -> str:
    written = str(values.get("why_now") or "").strip()
    if written and not written.startswith(NEWS_TEMPLATE_PREFIX):
        return written
    dated = [(e, _when(e.get("occurred_at"))) for e in evidence]
    dated = [(e, w) for e, w in dated if w is not None]
    news = [(e, w) for e, w in dated if str(e.get("source_kind")) == "news_item"]
    if news:
        e, w = max(news, key=lambda pair: pair[1])
        title = _clip(e.get("title"), 90)
        return f"In the news on {_day(w)}: {title}." if title else f"In the news on {_day(w)}."
    calls = [(e, w) for e, w in dated if _source_words(e.get("source_kind")) == "your call"]
    if calls:
        _, w = max(calls, key=lambda pair: pair[1])
        count = len({e.get("title") for e, _ in calls})
        many = f" and {count - 1} other call{'s' if count > 2 else ''}" if count > 1 else ""
        return f"It came up on your call on {_day(w)}{many}."
    builds = [(e, w) for e, w in dated if _source_words(e.get("source_kind")) == "your code"]
    if builds:
        _, w = max(builds, key=lambda pair: pair[1])
        return f"The change was recorded in your code on {_day(w)}."
    return ""


def _evidence_lines(evidence: list[dict[str, Any]], solution: str) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for e in evidence:
        kind = e.get("source_kind")
        news = kind == "news_item"
        # A summary often contains the proposed advice. The excerpt says what
        # the announcement actually described, which is what he wants explained.
        excerpt = e.get("excerpt") if news else None
        said = _clip(excerpt or e.get("lesson") or e.get("excerpt"), 220)
        if not said or said in seen:
            continue
        seen.add(said)
        where = _source_words(e.get("source_kind"))
        w = _when(e.get("occurred_at"))
        head = f"From {where} on {_day(w)}" if w else f"From {where}"
        if news and e.get("title"):
            head += f' ({_clip(e["title"], 130)})'
        elif where == "your code" and solution:
            head += f" ({solution})"
        lines.append(f"{head}: {said}")
        if len(lines) == EVIDENCE_LINES:
            break
    return lines


def _seconds(phrases: list[str]) -> int:
    words = sum(len(str(p).split()) for p in phrases)
    if not words:
        return 0
    return max(5, int(round(words / WORDS_A_SECOND / 5.0)) * 5)


def _takes(detail: dict[str, Any]) -> str:
    """What making it takes, from what is stored: is there a script, how long it
    runs, and is anything still holding it (18 Nov: "nothing says what it would
    take to make")."""
    script = detail.get("script") or {}
    research = detail.get("research") or {}
    parts: list[str] = []
    phrases = [str(p).strip() for p in (script.get("script_phrases") or []) if str(p).strip()]
    if not script:
        parts.append("No script yet: once it is chosen, one takes a few minutes to write")
    else:
        n = len(phrases)
        size = (f"{n} line" if n == 1 else f"{n} lines") if phrases else "the points only"
        seconds = _seconds(phrases)
        if seconds:
            size += f", about {seconds} seconds on camera"
        if str(script.get("status")) == "ready":
            parts.append(f"The script is written ({size}), so it can be recorded")
        else:
            parts.append(
                f"A script is written ({size}) but the safety check is holding it, "
                "so it needs a look before recording"
            )
    if research and research.get("state") not in (None, "done", "failed"):
        parts.append("research on it is still running")
    return "; ".join(parts) + "."


def build(
    detail: dict[str, Any],
    evidence: list[dict[str, Any]] | None = None,
    *,
    focus: str = "",
    solution: str = "",
) -> dict[str, Any]:
    """The pack for one topic, from topic_detail's own dict.

    `evidence` is the research's evidence when a research pass finished, else what
    gather_evidence read for this topic just now (his own calls and commits).
    """
    values = dict(((detail.get("brief") or {}).get("values")) or {})
    script = detail.get("script") or {}
    evidence = list(evidence or [])
    # Two generic supporting moments can otherwise crowd the announcement or
    # the actual build out of the two spoken evidence lines.
    if focus:
        evidence.sort(key=lambda e: e.get("source_kind") != focus)

    takeaway = str(values.get("takeaway") or "").strip()
    takeaway_proposed = False
    points = [str(p).strip() for p in (script.get("points") or []) if str(p).strip()]
    if not takeaway:
        # The closing point, unless it is the question to the viewer ("Your turn:
        # which questions...?"), which is a call to action, not a takeaway.
        statements = [
            p for p in points if not p.rstrip().endswith("?") and not p.lower().startswith("your turn")
        ]
        if statements:
            takeaway = _first_sentence(statements[-1])
        else:
            lesson = next((e.get("lesson") for e in evidence if e.get("lesson")), "")
            takeaway = _first_sentence(lesson) if lesson else ""
        takeaway_proposed = bool(takeaway)

    primary_evidence = [e for e in evidence if e.get("source_kind") == focus]
    pack = {
        "why_now": _why_now(values, primary_evidence or evidence),
        "evidence": _evidence_lines(evidence, solution),
        "angle": str(values.get("distinctive_perspective") or "").strip(),
        "takeaway": takeaway,
        "takeaway_proposed": takeaway_proposed,
        "points": points[:POINTS],
        "takes": _takes(detail),
    }
    missing = [key for key in MISSING_WORDS if not pack[key]]
    pack["missing"] = [MISSING_WORDS[key] for key in missing]
    pack["ready"] = not any(key in missing for key in REQUIRED)
    if focus == "news_item" and not any(
        str(e.get("title") or "").strip() and str(e.get("excerpt") or e.get("lesson") or "").strip()
        for e in primary_evidence
    ):
        pack["missing"].append("a named news source describing the change")
        pack["ready"] = False
    if focus in ("github_commit_group", "github_commit") and not any(
        e.get("lesson") or e.get("excerpt") for e in primary_evidence
    ):
        pack["missing"].append("evidence of what changed in the build")
        pack["ready"] = False
    return pack
