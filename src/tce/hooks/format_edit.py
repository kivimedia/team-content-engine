"""The edit follows the trend format picked for the topic (T-25834).

For good, better, best the Creatorz edit puts each of the three words on screen in
big letters at the moment he says it: GOOD and BETTER in white, BEST in his color,
each taking the caption's place for one beat (a headline at "chest").

The writer of the moments is told first. Then each word is put in by rule at the
first place he says it, in order (good, then better, then best), where it starts a
sentence before anywhere else, so a "best" said in passing in the close does not
steal the third point. Anything the writer put on the same word in
the middle of the screen gives way. A word he never says in the take is named on
the status line.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from typing import Any

from tce.hooks import format_library
from tce.hooks.formats import Format

_EDGE = re.compile(r"^[^\w]+|[^\w]+$")
_MIDDLE = {"pair", "bubble", "card_grid", "card_list", "card_stat", "insert"}


def _norm(token: str) -> str:
    return _EDGE.sub("", token).lower()


def format_on(ws: Any, candidate_id: Any, packet_id: Any = None, packet_lines: list[str] | None = None) -> Format | None:
    """The format picked onto this topic, from the newest week that has one."""
    found = format_library.format_on(ws, candidate_id, packet_id)
    if not found:
        return None
    fmt, pick = found
    script = pick.get("script") or {}
    lines = (script.get("lines") or {}) if script.get("state") == "approved" else {}
    if packet_id is not None and pick.get("packet_id") and str(packet_id) != str(pick["packet_id"]):
        # The creator may have rewritten a newer packet. Only that exact version can anchor its take.
        lines = format_library.inherit(fmt, (pick.get("script") or {}).get("lines"), packet_lines)
    if lines:
        fmt = replace(fmt, approved_lines=tuple((s.id, str(lines[s.id])) for s in fmt.steps if lines.get(s.id)))
        post = script.get("post") or {}
        asked = tuple((s.id, str((post.get(s.id) or {}).get("asks") or "").strip()) for s in fmt.steps
                      if s.asks and lines.get(s.id) and isinstance(post.get(s.id), dict) and (post[s.id].get("asks") or "").strip())
        if asked:
            fmt = replace(fmt, approved_asks=asked)
    if fmt.id == "sourced-reaction":
        return replace(fmt, asset_mode=pick.get("asset_mode", "native"), source_credit=pick.get("source_credit", ""))
    return fmt


def directive(fmt: Format | None) -> str:
    """The lines added to the moments prompt, or "" with no format."""
    if fmt is None:
        return ""
    if not fmt.beats:
        return f"\n\nThis video's format is {fmt.name}. {fmt.edit} Use only values present in the recording."
    first = [b for b in fmt.beats if b.round <= 1]
    parts = ", ".join(f'"{b.word.upper()}" ({"accent" if fmt.accent(b) else "white"})' for b in first)
    again = " every time he says them, once per round," if fmt.rounds else ""
    return (
        f"\n\nThis video is the trend format “{fmt.name}”: {fmt.what} Put a headline with place"
        f" \"{fmt.word_place}\" on each of these words{again} at the word itself where he says it: {parts}."
        " Put nothing else in the middle of the screen on those words."
    )


_SENTENCE_END = (".", "!", "?", ":")


def _find(shots: list[dict[str, Any]], word: str, after: tuple[int, int]) -> tuple[int, str, tuple[int, int]] | None:
    """The first place after `after` (shot index, token index) where he says `word`.
    Where it starts a sentence ("... a package. Good: an hourly rate") wins over where
    it is only inside one ("I pick the best one"); a shot can start mid-sentence, so
    the line's own start counts only after an ending."""
    spoken = [(i, s) for i, s in enumerate(shots) if s.get("text")]
    for leading in (True, False):
        before = ""
        for i, shot in spoken:
            for t, raw in enumerate(str(shot["text"]).split()):
                starts = not before or before.rstrip("\"')”’").endswith(_SENTENCE_END)
                before = raw
                if (i, t) <= after or (leading and not starts):
                    continue
                if _norm(raw) == word:
                    return shot["pick"], raw, (i, t)
    return None


def _is_beat(moment: dict[str, Any], text: str) -> bool:
    return moment.get("type") == "headline" and str(moment.get("text") or "").strip().casefold() == text.casefold()


def _same_word(moment: dict[str, Any], pick: int, raw: str) -> bool:
    at = moment.get("at")
    return isinstance(at, dict) and at.get("pick") == pick and _norm(str(at.get("word") or "")) == _norm(raw)


def _middle(moment: dict[str, Any]) -> bool:
    kind = moment.get("type")
    return kind in _MIDDLE or (kind == "headline" and moment.get("place") in ("chest", "low"))


def _phrase_word(raw: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", raw.casefold()) if c.isalnum())


def _word_cue(shots: list[dict[str, Any]], i: int, j: int, raw: str) -> dict[str, Any]:
    """The compositor scopes each occurrence number to its pick, including earlier shots."""
    pick = shots[i]["pick"]
    cue = {"pick": pick, "word": raw}
    key = re.sub(r"[^\w']", "", raw.lower())
    nth = sum(re.sub(r"[^\w']", "", word.lower()) == key for k, shot in enumerate(shots[:i + 1])
              if shot["pick"] == pick for word in str(shot.get("text") or "").split()[:j + 1 if k == i else None])
    if nth > 1:
        cue["nth"] = nth
    return cue


def _approved_cue(shots: list[dict[str, Any]], line: str, after: tuple[int, int]) -> tuple[dict[str, Any], tuple[int, int]] | None:
    """Anchor one complete, unique approved utterance in the remaining cut, across shot boundaries."""
    wanted = [word for raw in line.split() if (word := _phrase_word(raw))]
    if not wanted:
        return None
    tokens = [(i, j, raw, word) for i, shot in enumerate(shots) for j, raw in enumerate(str(shot.get("text") or "").split())
              if (i, j) > after and (word := _phrase_word(raw))]
    actual = [t[3] for t in tokens]
    starts = [n for n in range(len(actual) - len(wanted) + 1) if actual[n:n + len(wanted)] == wanted]
    if len(starts) != 1:
        return None
    start = starts[0]
    i, j, raw, _ = tokens[start]
    return _word_cue(shots, i, j, raw), tokens[start + len(wanted) - 1][:2]


def finishing(fmt: Format, shots: list[dict[str, Any]], pictures: list[dict[str, Any]],
              checked: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """Explicit permissions and deterministic effects live outside the subscription writer."""
    if fmt.id == "beat-montage" and shots:
        end = float(shots[-1].get("out_out", 0))
        moments = []
        for n in range(1, min(int(end * 2), 120)):
            if n % 4 == 0:
                moments.append({"type": "whip", "at": n / 2, "sound": "tick", "gain": -13})
            else:
                moments.append({"type": "sound", "at": n / 2, "name": "tick", "gain": -18})
        return moments, "Original 120 BPM beat grid. Add platform-only music in the native editor."
    if fmt.id != "sourced-reaction":
        return [], ""
    native = "Native finish required: add the original in the platform's Remix editor."
    if fmt.asset_mode != "owned":
        return [], native
    if not pictures:
        return [], "Source image missing: attach your cleared source image and render again."
    if not shots:
        return [], "Source image waiting for an editable take."
    source = next((m["at"] for m in checked if _is_beat(m, "SOURCE")), None)
    if source is None:
        return [], "Source image waiting: say Source where it belongs and render again."
    insert = {"type": "insert", "at": source, "picture": str(pictures[0]["id"]), "source_credit": fmt.source_credit}
    take = next((m["at"] for m in checked if _is_beat(m, "TAKE")), None)
    if isinstance(source, dict) and isinstance(take, dict) and source.get("pick") == take.get("pick"):
        insert["until"] = take
    return [insert], "Source picture and credit requested."


_HOUR = r"(?:1[0-2]|[1-9]|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_TIME = re.compile(rf"\b(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*[ap]\.?m\.?)?\b|\b{_HOUR}\s*(?:[ap]\.?m\b|o'clock\b|in the (?:morning|afternoon|evening)\b)|\b(?:noon|midnight)\b", re.I)
_NUMBER_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)"
_AMOUNT = rf"(?:\d[\d,]*(?:\.\d{{1,2}})?|{_NUMBER_WORD}(?:[- ](?:and )?{_NUMBER_WORD})*)"
_COST = re.compile(rf"(?:[$€£₪]\s?\d[\d,]*(?:\.\d{{1,2}})?|\b{_AMOUNT}\s*(?:dollars?|euros?|pounds?|shekels?|USD|EUR|GBP|ILS|שקלים|שקל|דולר|דולרים)\b)", re.I)
_BOOK = re.compile(r"(?<!\w)([A-Zא-ת])(?!\w)\s*(?:[:,-]\s*|(?:is\s+)?for\s+|as in\s+|is\s+)([^.!?;,]+?)(?=\s+(?:because|which|is about|[A-Z]\s+(?:is\s+)?for)\b|[.!?;,]|$)", re.I)
_TOTAL = re.compile(r"(?:total(?:led|ed|s)?|altogether|in all|בסך הכל|סך הכל|סה\"כ)\s*(?:is|was|comes to|of|הוא)?\s*[:=]?\s*$", re.I)
_DYNAMIC = {"book-alphabet": (_BOOK, "letters and book titles"), "day-in-the-life": (_TIME, "clock times"),
            "what-it-costs": (_COST, "prices and total")}


def _dynamic_beats(fmt: Format, shots: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Map the actual transcript, across shot boundaries, back to the engine's word anchors."""
    pattern, description = _DYNAMIC[fmt.id]
    tokens = [(i, j, word) for i, shot in enumerate(shots)
              for j, word in enumerate(str(shot.get("text") or "").split())]
    transcript = " ".join(word for _, _, word in tokens)
    positions = list(re.finditer(r"\S+", transcript))
    beats = []
    for match in pattern.finditer(transcript):
        pos = next((n for n, token in enumerate(positions) if token.end() > match.start()), None)
        if pos is None:
            continue
        i, j, word = tokens[pos]
        label = match.group().strip()
        if fmt.id == "book-alphabet":
            title = match.group(2).strip()
            if not title or len(title.split()) > 12:
                continue
            label = f"{match.group(1).upper()}: {title}"
        elif fmt.id == "what-it-costs" and _TOTAL.search(transcript[max(0, match.start() - 32):match.start()]):
            label = "TOTAL " + label
        elif fmt.id == "day-in-the-life":
            label = re.sub(r"\s*([AP])\.?M\.?$", r" \1M", label.upper())
        if len(label) > 40:
            continue
        beat = {"type": "headline", "text": label, "color": "white", "place": "chest",
                "at": _word_cue(shots, i, j, word)}
        beats.append(beat)
    if beats:
        beats[-1]["color"] = "accent"
    missing = [] if beats else [description]
    if fmt.id == "what-it-costs" and beats and not any(b["text"].startswith("TOTAL ") for b in beats):
        missing.append("spoken total")
    return beats, missing


def price_cards(moments, shots, pictures):
    """Only pair correctly timed labels with one uniquely named item on this upload."""
    from tce.hooks import formats

    speech = " ".join(str(s.get("text") or "") for s in shots)
    speech = " ".join(speech.split())
    beats, _ = _dynamic_beats(formats.BY_ID["what-it-costs"], shots)
    amounts = list(_COST.finditer(speech))
    linked = []
    if len(amounts) == len(beats):
        previous = 0
        for match, beat in zip(amounts, beats, strict=True):
            clause = re.split(r"[?!.,;:\n]", speech[previous:match.start()])[-1]
            previous = match.end()
            if beat["text"].startswith("TOTAL "):
                continue
            names = re.findall(r"\w+", clause.casefold())[-8:]
            terms = " " + " ".join(names) + " "
            ids = []
            for pic in pictures:
                item = " ".join(re.findall(r"\w+", str(pic.get("note") or "").casefold()))
                if pic.get("id") and len(item) >= 3 and f" {item} " in terms:
                    ids.append(pic["id"])
            if len(ids) == 1:
                linked.append((beat, ids[0]))
    result = []
    for original in moments:
        row = {k: v for k, v in original.items() if k not in ("price_image", "price_picture")}
        for beat, picture in linked:
            if row.get("at") == beat["at"] and _is_beat(row, beat["text"]):
                row["price_picture"] = picture
        result.append(row)
    return result


def _total_conflicts(labels):
    from decimal import Decimal

    if len(labels) < 3 or not labels[-1].startswith("TOTAL "):
        return False
    amounts = [re.fullmatch(r"([$€£₪])\s?(\d+(?:,\d{3})*(?:\.\d{1,2})?)", label)
               for label in [*labels[:-1], labels[-1].removeprefix("TOTAL ")]]
    if not all(amounts) or len({m[1] for m in amounts}) != 1:
        return False
    values = [Decimal(m[2].replace(",", "")) for m in amounts]
    return sum(values[:-1]) != values[-1]


def ensure_beats(
    moments: list[dict[str, Any]], shots: list[dict[str, Any]], fmt: Format | None, *, keep_first: bool = False
) -> tuple[list[dict[str, Any]], str, list[str]]:
    """The moments with each beat word on screen, one plain sentence on how the edit
    follows the format, and the words put in. `keep_first` keeps moment 0 first (the
    hook opening); the beats go in right after it."""
    if fmt is None:
        return moments, "", []
    beats: list[dict[str, Any]] = []
    missing: list[str] = []
    after = (-1, -1)
    approved = dict(fmt.approved_lines)
    # T-29310: beats go in by group. A required beat stands alone; a later round is one
    # group that lands whole or not at all, so a "best" in the close never reads as a
    # round he did not say.
    groups: list[list[Any]] = []
    for beat in fmt.beats:
        if beat.optional and groups and groups[-1][0].optional and groups[-1][0].round == beat.round:
            groups[-1].append(beat)
        else:
            groups.append([beat])
    for group in groups:
        optional = group[0].optional
        if optional and approved and not any(approved.get(b.id) for b in group):
            continue  # a round his script does not have
        placed: list[dict[str, Any]] = []
        lost: list[str] = []
        cursor = after
        for beat in group:
            text = beat.word.upper()
            line = approved.get(beat.id)
            match = _approved_cue(shots, line, cursor) if line else None
            if match:
                at, cursor = match
            elif not line and (found := _find(shots, beat.word, cursor)):
                _, raw, cursor = found
                at = _word_cue(shots, *cursor, raw)
            else:
                lost.append(text)
                continue
            placed.append({
                "type": "headline", "text": text, "color": "accent" if fmt.accent(beat) else "white",
                "place": fmt.word_place, "at": at,
            })
        if optional and not approved and lost:
            continue  # with no approved script, a later round he did not say whole is left out
        beats.extend(placed)
        missing.extend(lost)
        after = cursor
    if fmt.id in _DYNAMIC:
        beats, missing = _dynamic_beats(fmt, shots)
    if approved:
        # A creative writer's incidental headline cannot stand in for an unanchored approved step.
        moments = [m for m in moments if not any(_is_beat(m, label) for label in missing)]
    if not beats:
        return moments, said(fmt, [], missing), []
    # A fast speaker may reach the next cue before the first headline's default hold expires.
    for current, following in zip(beats, beats[1:]):
        if current["at"]["pick"] == following["at"]["pick"] and current["at"] != following["at"]:
            current["until"] = following["at"]
    first = moments[0] if keep_first and moments else None
    rest = [
        m for m in moments
        if m is not first
        and not any(_is_beat(m, b["text"]) for b in beats)
        and not any(_middle(m) and _same_word(m, b["at"]["pick"], b["at"]["word"]) for b in beats)
    ]
    out = ([first] if first is not None else []) + beats + rest
    # a strike names a headline by its place in the list, and the list changed
    place = {id(m): n for n, m in enumerate(out)}
    final: list[dict[str, Any]] = []
    for m in out:
        if m.get("type") == "strike":
            target = m.get("target")
            old = moments[target] if isinstance(target, int) and 0 <= target < len(moments) else None
            if old is None or id(old) not in place:
                continue
            m = {**m, "target": place[id(old)]}
        final.append(m)
    landed = [b["text"] for b in beats]
    return final, said(fmt, landed, missing), landed


def said(fmt: Format, landed: list[str], missing: list[str]) -> str:
    if not landed and fmt.id in _DYNAMIC:
        return f"Could not place {', '.join(missing)} in {fmt.name}. Check the transcript before exporting."
    if not landed:
        return f"The edit could not follow {fmt.name}: none of its words is said in this take."
    if not missing:
        return f"Cut to {fmt.name}: {_join(landed)} on screen as you say them."
    verb = "is" if len(missing) == 1 else "are"
    return f"Cut to {fmt.name}: {_join(landed)} on screen; {_join(missing)} {verb} not, as the word is not said in this take."


def _leftover(expected: list[str], labels: list[str]) -> list[str]:
    """The expected labels not on screen, counting repeats (GOOD three times is three)."""
    pool = list(labels)
    out = []
    for label in expected:
        if label in pool:
            pool.remove(label)
        else:
            out.append(label)
    return out


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def receipt(fmt: Format, shots: list[dict[str, Any]], moments: list[dict[str, Any]]) -> dict[str, Any]:
    """Describe the treatment actually passed to the renderer, including any missing inputs."""
    if fmt.id in _DYNAMIC:
        beats, missing = _dynamic_beats(fmt, shots)
        expected = [m["text"] for m in beats]
        if fmt.id == "what-it-costs" and _total_conflicts(expected):
            missing.append("a total that matches the stated prices")
    else:
        approved = dict(fmt.approved_lines)
        expected = [b.word.upper() for b in fmt.beats if not b.optional or b.id in approved]
        if not approved:
            # T-29310: a later round counts once he says it (it then has to land whole).
            _, _, landed = ensure_beats([], shots, fmt)
            extra = landed[len(expected):] if len(landed) > len(expected) else []
            expected = expected + extra
        missing = []
    # The approved source cutaway prints "Source: <credit>" in its own band.
    source_credited = fmt.id == "sourced-reaction" and any(
        m.get("type") == "insert" and m.get("source_credit") for m in moments
    )
    verified, _, _ = ensure_beats([], shots, fmt)
    labels = [label for label in expected if any(_is_beat(beat, label) and any(
        m.get("at") == beat["at"] and (_is_beat(m, label) or
        (label == "SOURCE" and source_credited and m.get("type") == "insert" and m.get("source_credit")))
        for m in moments) for beat in verified)]
    if fmt.rounds:
        # A word said once per round is counted per round, so a lost BEST in round 2 shows.
        on_screen = [m for m in moments if any(_is_beat(m, b["text"]) and m.get("at") == b["at"] for b in verified)]
        landed = [m["text"] for m in on_screen]
        labels, pool = [], list(landed)
        for label in expected:
            if label in pool:
                pool.remove(label)
                labels.append(label)
    missing.extend(_leftover(expected, labels))
    result = {"id": fmt.id, "name": fmt.name, "state": "applied", "labels": labels, "detail": ""}
    details = ["On screen: " + ", ".join(labels) + "."] if labels else []
    if missing:
        result["state"] = "needs_input"
        details.append("Check the recording or transcript for " + ", ".join(missing) + " and render again.")
        approved = dict(fmt.approved_lines)
        absent = [approved[s.id] for s in fmt.beats if s.word.upper() in missing and s.id in approved]
        if absent:
            details.append("Say each approved line once and in order: " + " / ".join(absent))
    if fmt.id == "sourced-reaction":
        if fmt.asset_mode != "owned":
            result["native_finish"] = True
            if not missing:
                result["state"] = "native_finish"
            details.append("Add the original in the platform's Remix editor.")
        elif source_credited:
            details.append("Your cleared source image and credit are on screen.")
        else:
            result["state"] = "needs_input"
            details.append("Attach your cleared source image, say Source at the insert, and render again.")
    elif fmt.id == "beat-montage":
        if any(m.get("sound") == "tick" or m.get("name") == "tick" for m in moments):
            details.append("Cut to the original 120 BPM rhythm.")
        else:
            result["state"] = "needs_input"
            details.append("A longer take is needed to place the original rhythm.")
    return {**result, "detail": " ".join(details)}
