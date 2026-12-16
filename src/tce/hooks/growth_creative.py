"""Pure owner previews. Supply a public title, the approved packet for this original
and/or the approved final cut's spoken words. No transcript, raw evidence or post writes.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from math import isfinite
from typing import Any

from tce.editorial.safety import scan_public_text

# Do not echo warnings containing the offending phrase into a public draft.
_BLOCK = re.compile(
    r"https?://|www\.|@\w|[<>]|[\u2013\u2014]|--|\d\s*%|"
    r"\b(?:follow (?:me|us|for|my|our)|like and|subscribe|share this|save this|"
    r"tag (?:a|your)|link in (?:my |the )?bio|(?:dm|message|email|contact|call) (?:me|us)|"
    r"(?:book|schedule) (?:a |your |the )?(?:strategy |free )?(?:call|session|demo)|"
    r"comment (?:below|with|on this)|in the comments|drop a comment|"
    r"send (?:me|us) (?:a|your|the)|click (?:here|the link)|"
    r"free (?:guide|download|checklist|ebook)|giveaway|lead magnet|"
    r"swipe up|tap (?:here|the link)|reply (?:with|below))\b|"
    r"\b(?:client|customer) (?:asked|said|wrote)\s*[,:]?\s*['\"\u201c]|"
    r"(?:^|[.!?]\s+)(?:comment|dm|subscribe)\b",
    re.IGNORECASE,
)
_BREAK = re.compile(r"(?<=[.!?])\s+")


def _get(row: Any, key: str) -> Any:
    return row.get(key) if isinstance(row, Mapping) else getattr(row, key, None)


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold().replace("’", "").replace("'", ""))


def _safe(text: str) -> bool:
    return bool(text and not _BLOCK.search(text)
                and scan_public_text({"copy": text})["status"] == "clean")


def _style(name: Any) -> str:
    styles = {"story": "scene", "scene": "scene", "curiosity": "curiosity"}
    return styles.get(_text(name).casefold(), "")


# Directions for anonymous props, never claims that something happened.
# Use the same picture for both openings of a comparison.
_SHOTS = (
    (
        r"\b(?:they still don.t buy|warm lead|still (?:a )?maybe later)\b",
        "Open on a sample quote with no decision beside it.",
        "Set a blank quote next to three cards marked Me, You and The service.",
        "Slide an hour blocked out on a paper calendar under Me.",
        "Point to each card as you explain time, trust and whether coaching will help.",
    ),
    (
        r"\b(?:payment terms|deposit reserve|deposit line)\b",
        "Hold a paper calendar with one circled date beside a blank deposit line.",
        "Set a sample agreement between two chairs with the date visible.",
        "Underline what is reserved and when the balance is due. Leave amounts blank.",
        "Move a risk card from one side of the table to the other as you compare terms.",
    ),
    (
        r"\b(?:contradicts? themselves|conflicting instructions|blue linens)\b",
        "Show both notes at once. Monday says blue and Thursday says white.",
        "Lay out blue and white swatches beside their dated notes.",
        "Point to each date in order as you read back both instructions.",
        "Move blue beside Cocktails and white beside Dinner. Leave approval unchecked.",
    ),
    (
        r"\b(?:handoff to a human|buyer asked for a call)\b",
        "Open on a sample request for a morning callback next to a clock showing four.",
        "Show a demo lead card in the sales queue with no owner or callback time.",
        "Zoom in on the two blank fields for the rep and the first reply.",
        "Add a fictional rep and a due time. Hold on both fields together.",
    ),
    (
        r"\b(?:assistant answers your clients|which messages are yours|ai never answer)\b",
        "Put a session time question beside a request for an exception.",
        "Use two paper messages and two headings, Draft and Ask the coach.",
        "Point to the confirmed time on a sample calendar, then the exception request.",
        "Sort the messages. Cover the calendar and move the time question to review too.",
    ),
    (
        r"\b(?:proposal|packages?|extras?|add[ -]?ons?|included|pick one)\b",
        "Start overhead with a sample package and its optional extras in one pile.",
        "Place three paper headings across the desk for included items, choices and extras.",
        "Move one optional item out of the package and under extras. Hold the new position.",
        "On a sample proposal, show those three groups together with prices and names hidden.",
    ),
    (
        r"\b(?:follow[ -]?up|following up|quote|reply|inbox|next step|respond|repl(?:ies|ied))\b",
        "Fill the frame with the empty next-step field on a sample inquiry.",
        "Show a paper inquiry next to an open calendar, both free of customer details.",
        "Bring the empty follow-up box into focus and mark the next action.",
        "In a sample record, put the next action, owner and date in one view.",
    ),
    (
        r"\b(?:pric(?:e|es|ing)|discount|fee|rate|budget|costs?|charge)\b",
        "Open on a sample estimate with the amounts covered and the scope in focus.",
        "Lay two blank estimates side by side with different scopes of work.",
        "Circle the line that changes the work. Keep the totals covered.",
        "Show just the difference in scope in a clean sample estimate.",
    ),
    (
        r"\b(?:handoff|hand[ -]over|decision|responsible|stalled|went wrong|mistake|forgot)\b",
        "Start with a task card paused between two columns on an empty board.",
        "Frame the whole board with the task still between the columns.",
        "Circle the missing decision on the card. Use a role instead of a person's name.",
        "Move the card into its next column and hold on the owner and next action.",
    ),
    (
        r"\b(?:ai|artificial intelligence|gpt|chatgpt|claude|automation|prompt|software)\b",
        "Open on two versions of the same sample task, with the changed detail centered.",
        "Film the desk and a blank demo workspace. Hide account names and alerts.",
        "Crop to one line of the sample input and the part of the output it affects.",
        "Repeat the same task in the demo and pause on the difference the lesson explains.",
    ),
    (
        r"\b(?:questions?|calls?|conversation|meeting|coaching)\b",
        "Start on the last line of a sample meeting note with room for a decision.",
        "Lay a blank meeting agenda and a sheet for the answer beside each other.",
        "Underline the part of the question the lesson answers. Use only the cleared wording.",
        "Reveal the answer beside the question on a fresh page with no attendee details.",
    ),
)


def _visuals(title: str, copy: str) -> tuple[str, list[str]]:
    for subject in (title, copy):
        for pattern, frame, wide, detail, demo in _SHOTS:
            if re.search(pattern, subject, re.IGNORECASE):
                return frame, [wide, detail, demo]
    line = title or _BREAK.split(copy)[0]
    return (
        f"Open on a handwritten card held still below your face. Use this exact line. {line}",
        [
            f"Stand beside a plain wall. Bring this card into view on the first word. {line}",
            "Cut close as you underline the main idea on that card. Leave the upper third clear.",
        ],
    )


def _reuse(footage: Iterable[Mapping[str, Any]], original: str, title: str) -> dict[str, Any]:
    """Only use approved clips for this lesson. Never echo a source URL or uploader notes."""
    found: dict[str, Any] = {}
    for clip in footage:
        if not isinstance(clip, Mapping) or clip.get("approved") is not True:
            continue
        linked = str(clip.get("original_id") or "")
        if linked:
            if linked != original:
                continue
        elif not title or _text(clip.get("topic")).casefold() != title.casefold():
            continue
        framing = _text(clip.get("framing")).lower()
        source = _text(clip.get("source_id"))
        if framing not in {"wide", "detail", "demo"} or not re.fullmatch(r"[\w-]{1,80}", source):
            continue
        start, end = clip.get("start_s"), clip.get("end_s")
        if not all(type(t) in (int, float) and isfinite(t) for t in (start, end)):
            continue
        if 0 <= start < end:
            found.setdefault(framing, dict(
                source_id=source, framing=framing, start_s=start, end_s=end, approved=True,
            ))
    return found


def _openings(packet: Any, copy: str) -> tuple[dict[str, str], str]:
    """Match what survived the edit. A selected option cannot establish delivery."""
    out = {"scene": "", "curiosity": ""}
    matches = []
    heard = _words(copy)
    selected = _get(packet, "selected_hook_id")
    for opt in _get(packet, "hook_options") or ():
        style = _style(_get(opt, "opening_style"))
        line = _text(_get(opt, "text"))
        words = _words(line)
        if not words or not _safe(line):
            continue
        if heard[:len(words)] == words:
            matches.append(style if len(words) >= 3 else "")
        if style and (not out[style] or (selected and _get(opt, "id") == selected)):
            out[style] = line
    if _words(out["scene"]) == _words(out["curiosity"]):
        out["curiosity"] = ""
    return out, matches[0] if len(matches) == 1 else ""


# A verbatim scene or an existing question can be suggested, but neither
# proves the opening delivered. Only an unambiguous packet match can do that.
_SCENE = re.compile(
    r"\b(?:I|we) (?:was|were|had|went|saw|found|asked|opened|checked|sent|tried|"
    r"moved|put|looked|called|wrote|walked|used|changed|noticed|realized|forgot|"
    r"started|showed|got|made|read|met|ran|left|needed|built|took)\b|"
    r"^(?:the|a|an|my|our|one) .{1,60}\b(?:was|were|had|sat|stood|came|went|"
    r"stopped|started|opened|arrived|broke|got|asked|called|sent|showed|looked)\b",
    re.IGNORECASE,
)
_EXAMPLE = re.compile(r"\b(?:for (?:example|instance)|here['’]s (?:an|one|how)|imagine|let['’]s say)\b", re.I)
_ACTION = re.compile(
    r"\b(?:moved|replaced|switched|changed|added|wrote|asked|found|fixed|instead|"
    r"put|chose|compared|removed|kept|checked|tried|showed|started|stopped|built)\b",
    re.IGNORECASE,
)
# In lightly punctuated speech, use a clause boundary only before another
# subject. Protect phrases like "For example, the..." and lists of objects.
_CLAUSE = re.compile(
    r"(?<!For example,)(?<!For instance,)(?<=[,;:])\s+"
    r"(?=(?:I|we|the|my|our|it|that|this|they|there|a|an|one|for example|for instance|"
    r"here|imagine|so I|then I|and I|but I|when I)\b)|"
    r"\s+(?=(?:For example|For instance|Then I|So I|And then I|Here['’]s (?:how|an example))\b)",
    re.IGNORECASE,
)


def _units(lines: list[str]) -> list[str]:
    return [part for line in lines for part in (_CLAUSE.split(line) if len(line) > 200 else [line])]


def _suggest(options: dict[str, str], lines: list[str], title: str) -> None:
    for line in [*lines, title]:
        if all(options.values()):
            break
        line = line.rstrip(",;:")
        if not (3 <= len(_words(line)) <= 18 and len(line) <= 106):
            continue
        if not _safe(line):
            continue
        if line.endswith("?") or (line == title and re.match(r"^(?:why|what|how|which)\b", line, re.I)):
            if not options["curiosity"] and _words(line) != _words(options["scene"]):
                options["curiosity"] = line
        elif not options["scene"] and _SCENE.search(line) and _words(line) != _words(options["curiosity"]):
            options["scene"] = line


def _example(lines: list[str], title: str) -> list[str]:
    """Pick a contiguous demonstration. Do not stitch unrelated passages together."""
    keywords = {w for w in _words(title) if len(w) > 4}
    best: list[str] = []
    best_score = -1
    for i, line in enumerate(lines):
        if len(line) > 200 or len(_words(line)) < 3:
            continue
        if re.match(r"^(?:but|and|so|because|which|it|they|that|then)\b", line, re.I):
            continue
        # Prefer an explicit example with a follow-through, then the concrete
        # action most relevant to the title. Keep the surrounding sentences.
        score = 10 * bool(_EXAMPLE.search(line)) + 3 * bool(_SCENE.search(line))
        score += 2 * len(keywords.intersection(_words(line)))
        window = []
        for part in lines[i:i + 5]:
            if len(part) > 200 or len(" ".join([*window, part])) > 590:
                break
            if window and _EXAMPLE.search(part):
                break
            window.append(part)
            if len(window) >= 3 and part.endswith((".", "!", "?")):
                break
        if len(window) < 2:
            continue
        score += 2 * bool(_ACTION.search(" ".join(window)))
        score += int(window[-1].endswith((".", "!", "?")))
        if score > best_score:
            best_score, best = score, window
    return best


def _drafts(lines: list[str], title: str, frame: str) -> tuple[dict[str, str], list[str]]:
    """Copy a short lesson or a contiguous passage around its example."""
    excerpt = len(" ".join(lines)) > 700 or len(lines) > 9 or any(len(s) > 200 for s in lines)
    if excerpt:
        lines = _example(_units(lines), title)
        if not lines or not all(_safe(line) for line in lines):
            return {}, []
    headline = title if title and len(title) <= 86 else lines[0]
    body = lines[1:] if _words(headline) == _words(lines[0]) else lines
    paragraph = ""
    for line in body if excerpt else reversed(body):
        candidate = (f"{paragraph} {line}" if excerpt else f"{line} {paragraph}").strip()
        if len(candidate) > 245:
            break
        paragraph = candidate
    story = {}
    if paragraph and len(headline) <= 86:
        story = {"headline": headline, "paragraph": paragraph.rstrip(",;:"), "frame": frame}
    cards = [headline]
    for i, line in enumerate(body):
        if i > 0 and not excerpt and len(cards[-1]) + len(line) < 145 and (
            len(cards[-1]) < 36 or len(cards) >= 6
        ):
            cards[-1] += " " + line
        else:
            cards.append(line)
    if len(cards) > 10 or any(len(card) > 200 for card in cards):
        cards = []
    elif cards:
        cards[-1] = cards[-1].rstrip(",;:")
    return story, cards


def creative_kit(
    *,
    title: str,
    owner: bool = False,
    spoken_text: str = "",
    packet: Any = None,
    assigned_style: str | None = None,
    footage: Iterable[Mapping[str, Any]] = (),
    original_id: str = "",
    edit_id: str = "",
) -> dict[str, Any]:
    """Return preview-only companion copy, alternate instructions and missing shots.

    Pass the authenticated owner scope, never an owner flag from a request.
    A supplied final cut takes precedence even when its words cannot be reused.
    """
    result: dict[str, Any] = {
        "ready": False, "visual_ready": False, "preview_only": True, "source": "",
        "reason": "Owner preview only.", "first_frame": "", "shot_list": [], "reused": [],
        "story": {}, "stories": [], "carousel": [], "payoff": "", "variants": [],
        "openings": {"scene": "", "curiosity": ""}, "assigned_style": "",
        "actual_style": "", "changed": None,
    }
    if owner is not True:
        return result
    title = _text(title)
    title = title if _safe(title) else ""
    safety = _get(packet, "public_safety")
    if (_get(packet, "status") not in (None, "ready", "exported")
            or (safety is not None and _get(safety, "status") != "clean")):
        packet = None
    raw = _get(packet, "script_phrases")
    phrases = [_text(p) for p in raw] if isinstance(raw, (list, tuple)) else []
    final = _text(spoken_text)
    copy = final or (" ".join(phrases) if all(phrases) else "")
    if not _safe(copy):
        copy = ""
    assigned = _style(assigned_style)
    result.update(assigned_style=assigned, original_id=str(original_id), edit_id=str(edit_id))
    if not title and not copy:
        result["reason"] = "A cleared title or approved recording is needed for a preview."
        return result

    frame, shots = _visuals(title, copy)
    reused = _reuse(footage or (), str(original_id), title)
    missing = [
        shot for kind, shot in zip(("wide", "detail", "demo"), shots, strict=False)
        if kind not in reused
    ]
    result.update(
        first_frame=frame, visual_ready=True, shot_list=missing, reused=list(reused.values()),
        source="title" if not copy else ("final_edit" if final else "packet"),
    )
    if not copy:
        result["reason"] = "Visual directions only. The spoken copy needs public approval."
        return result
    options, matched = _openings(packet, copy)
    result.update(openings=options, actual_style=matched if final else "")
    if final and assigned:
        result["changed"] = matched != assigned
    lines = _BREAK.split(copy)
    if len(lines) < 2 and not final and len(phrases) > 1:
        lines = phrases
    if len(lines) < 2:
        result["reason"] = "Keep the opening and finish the lesson before making companion drafts."
        return result
    units = _units(lines)
    _suggest(options, units, title)
    story, cards = _drafts(lines, title, frame)
    variants = []
    primary = matched if final else assigned or matched
    if primary and all(options.values()):
        other = "curiosity" if primary == "scene" else "scene"
        variants.append({
            "style": other, "opening": options[other],
            "instruction": (
                "Record just this opening on a separate take. Cut on the breath before the body. "
                "Keep the original picture, timing, captions after the opening and final line. "
                "Check the join in preview and retain the original edit."
            ),
            "original_id": str(original_id), "edit_id": str(edit_id), "preview_only": True,
        })
    result.update(
        ready=True, reason="" if story and cards else "Review the length before laying out the copy.",
        story=story, stories=[story] if story else [], carousel=cards, variants=variants,
        payoff=units[-1],
    )
    return result
