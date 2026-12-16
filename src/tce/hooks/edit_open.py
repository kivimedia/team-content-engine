"""Resolve the creator's opening at capture, then render that version on the actual cut."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from tce.hooks import hook_number, library
from tce.hooks.hook_number import _clean
from tce.hooks.catalog import BY_ID, Hook

DRAWN = tuple(BY_ID)
RECIPE_VERSION = 5
OPENING_S = 4.0
EARLY_LINES = 3
_NUMBER_UNITS = set((
    "second seconds minute minutes hour hours day days week weeks month months year years "
    "dollar dollars cent cents pound pounds euro euros shekel shekels mile miles metre metres "
    "meter meters km kilogram kilograms kg gram grams ounce ounces liter liters litre litres "
    "point points degree degrees time times"
).split())
SPEECH_OPTIONAL = {
    "word-behind",
    "split-screen",
    "proof-pop",
    "background-jump",
    "comment-answer",
    "payoff-rewind",
    "blind-ab",
    "mistake-replay",
    "hands-sound-first",
    "beat-the-clock",
}


def selected(ws, candidate_id):
    if candidate_id is None:
        return None
    cid = str(candidate_id)
    data = library.read_store(ws)
    active = data.get("video_openings") or {}
    if cid in active:
        return active[cid]
    for week in sorted(data["weeks"], reverse=True):
        for entry in reversed(data["weeks"][week]):
            if entry.get("candidate_id") == cid and entry.get("hook_id") in BY_ID:
                return entry["hook_id"]
    return None


def hook_on(ws, candidate_id) -> Hook | None:
    return BY_ID.get(selected(ws, candidate_id))


def binding(ws, candidate_id, packet_id):
    from tce.hooks.auto_inputs import attach_choice
    hook_id = selected(ws, candidate_id)
    data = library.read_store(ws)
    for week in sorted(data["weeks"], reverse=True):
        hit = next(
            (
                p
                for p in reversed(data["weeks"][week])
                if p.get("hook_id") == hook_id and p.get("candidate_id") == str(candidate_id)
            ),
            None,
        )
        if hit is not None:
            return version(hook_id, candidate_id, packet_id, attach_choice(ws, candidate_id, hook_id, hit.get("inputs") or {}))
    return version(hook_id, candidate_id, packet_id, attach_choice(ws, candidate_id, hook_id, {}))


def version(hook_id, candidate_id, packet_id, inputs):
    data = {
        "hook_id": hook_id,
        "candidate_id": str(candidate_id) if candidate_id else None,
        "packet_id": str(packet_id) if packet_id else None,
        "recipe_version": RECIPE_VERSION,
        "inputs": dict(inputs),
    }
    data["opening_version"] = hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]
    return data


def frozen(upload):
    value = (getattr(upload, "edit_plan", None) or {}).get("studio_opening")
    if isinstance(value, dict):
        return dict(value)
    src = getattr(upload, "storage_path", None)
    if not src:
        return None
    try:
        return json.loads(_snapshot_path(src).read_text(encoding="utf8"))
    except FileNotFoundError:
        return None


def _snapshot_path(src):
    path = Path(src)
    return path.with_name("." + path.name + "-studio-opening.json")


def capture(src, chosen):
    """Capture before a transcript exists without creating a fake edit plan."""
    target = _snapshot_path(src)
    with NamedTemporaryFile(
        dir=target.parent, prefix=".studio-opening-", mode="w", encoding="utf8", delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            json.dump(chosen, handle, ensure_ascii=False)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def for_upload(ws, upload):
    chosen = frozen(upload)
    return (
        BY_ID.get(chosen.get("hook_id")) if chosen is not None else hook_on(ws, upload.candidate_id)
    )


def directive(hook: Hook | None, pictures=()):
    if hook is None:
        return ""
    if hook.id == "proof-pop" and not pictures:
        return ""
    return f"\n\nThis video opens with the visual hook “{hook.name}”: {hook.what} The editor applies this opening. Start the body moments after the opening."


def _timed_words(shots):
    return [
        {"text": str(w["text"]), "s": float(w["s"]), "e": float(w["e"])}
        for shot in shots
        for w in shot.get("owords", ())
        if w.get("text") and w.get("e") is not None and w.get("s") is not None
    ]


def clock_suggestion(words, duration):
    """Suggest only an unambiguous spoken deadline. Never infer a win."""
    line = " ".join(w["text"] for w in words[:28])
    found = list(re.finditer(r"\b(seconds?|secs?|minutes?|mins?)\b", line, re.I))
    if len(found) != 1:
        return {}
    unit = found[0]
    before = line[:unit.start()].split()
    seconds = None
    for n in range(min(len(before), 3), 0, -1):
        phrase = before[-n:]
        value, idx = hook_number.display_number(phrase)
        if idx == 0 and value and value.isdigit() and all(
            item.isdigit() or hook_number._is_number_word(item) for item in phrase
        ):
            seconds = int(value) * (60 if unit.group(0).lower().startswith("m") else 1)
            break
    if not seconds:
        return {}
    task = " ".join(before[:-n]).strip(" !?,.")
    task = re.sub(r"(?i)^(?:can|could|will) (?:i|we|you) ", "", task)
    task = re.sub(r"(?i)\s+(?:in|within|under|before)(?: just| only)?$", "", task)
    return {"challenge_start_s": 0, "challenge_end_s": seconds, "target": task[:1].upper() + task[1:60]}


def _replay_marks(words, mistake, correction):
    """Replay one complete speech group, then keep the explanation intact.

    Saved marks may land mid-syllable or in the silence after an exclamation.
    Use the nearest phrase and a little real air on both sides of the cut.
    A genuinely visual mistake keeps its original marker.
    """
    fallback = (mistake, min(correction - mistake, 0.65), correction)
    if not words:
        return fallback
    breaks = [0]
    for i, (left, right) in enumerate(zip(words, words[1:]), 1):
        pause = right["s"] - left["e"]
        if pause >= 0.42 or re.search(r"[.!?][\x22'\u2019\u201d]*$", left["text"]):
            breaks.append(i)
    breaks.append(len(words))
    candidates = [
        (max(0.0, words[a]["s"] - mistake, mistake - words[b - 1]["e"]), a, b)
        for a, b in zip(breaks, breaks[1:]) if words[a]["s"] < correction
    ]
    if not candidates:
        return fallback
    distance, first, stop = min(candidates)
    if distance > 0.45:
        return fallback
    # If both marks belong to one continuous sentence, split at the
    # correction word. A later correction never discards an intervening line.
    split = next((i for i, w in enumerate(words) if w["e"] > correction), len(words))
    stop = min(stop, split)
    if stop <= first:
        return mistake, 0.0, correction
    start = max(0, words[first]["s"] - 0.15)
    if first:
        start = max(words[first - 1]["e"], start)
    elif words[first]["s"] <= 0.25:
        start = 0.0
    end = words[stop - 1]["e"]
    if stop < len(words):
        following = words[stop]["s"]
        air = max(0.0, following - end) / 2
        end = min(end + min(0.18, air), following)
        resume = following - min(0.15, air)
    else:
        end = min(correction, end + 0.18)
        resume = correction
    return start, end - start, resume


def _spoken_ab_reveal(words, winner):
    """Time a confirmed choice without treating an ordinal or article as a vote."""
    options = {"A": {"a", "first"}, "B": {"b", "second"}}
    tokens = [_clean(w["text"]).casefold() for w in words]
    for i, word in enumerate(tokens):
        if word not in options[winner]:
            continue
        lead = " ".join(tokens[max(0, i - 5):i])
        if re.search(r"\b(?:winner is|prefer|pick|picked|choose|chose)(?: the)?(?: option)?$", lead):
            if word == "a" and not (lead.endswith("option") or words[i]["text"].strip(".,!?") == "A"):
                continue
            return words[i]["s"]
    return None


def recipe(hook: Hook, shots, pictures=(), inputs=None):
    """Build an output-timeline opening. Only the creator's words, pictures and marked beats are used."""
    from tce.hooks.auto_inputs import prepare

    inputs = prepare(hook.id, shots, pictures, inputs)
    all_words = _timed_words(shots)
    words = [w for w in all_words if 0 <= w["s"] < OPENING_S]
    duration = max((float(s.get("out_out", 0)) for s in shots), default=0.0)
    end = min(3.0, duration)
    title = str(inputs.get("title") or "").strip()[:90]
    tokens = [w["text"] for w in words]
    if not title and hook.id != "window-grow":
        title = " ".join(tokens[:5])
    keywords = [w for w in words[:8] if len(_clean(w["text"])) >= 4]
    # A question often opens with several long filler words. Keep the
    # recorder and render fallback on a concrete word when one is available.
    if hook.id == "punch-in":
        filler = {
            "what", "when", "which", "would", "have", "your", "that", "this",
            "everything", "anything", "something", "knew", "about", "could",
            "should", "really", "with", "from", "here", "there", "these",
        }
        keywords = [w for w in keywords if _clean(w["text"]) not in filler
                    and duration - w["s"] >= 0.25] or keywords
    key = next((w for w in words if _clean(w["text"]) == _clean(inputs.get("keyword", ""))), None)
    key = key or (keywords[0] if keywords else (words[0] if words else {}))
    out = {
        "id": hook.id,
        "state": "ready",
        "reason": "",
        "version": RECIPE_VERSION,
        "cue_s": min(end * 0.65, max(0.0, float(key.get("s", 0.35)))),
        "end_s": end,
        "words": words,
        "title": title,
        "keyword": str(key.get("text") or title.split(" ")[0]).strip(".,!?"),
        "duration": duration,
    }

    def need(reason):
        return {**out, "state": "needs_input", "reason": reason}

    if end < 0.4:
        return need("Add at least half a second of kept footage.")
    hid = hook.id
    if hid == "word-behind" and not words and not title:
        return need("Type one title word for this silent shot.")
    if hid not in SPEECH_OPTIONAL and not words:
        return need("Transcribe the opening so the effect can follow the spoken words.")
    if hid in {"punch-in", "bw-to-color", "freeze-stamp", "background-jump"}:
        # Anchor the selected occurrence to this take, never to a previous timestamp.
        explicit = _clean(inputs.get("keyword") or "")
        occurrence = 1
        if explicit:
            matches = [w for w in words if _clean(w["text"]) == explicit]
            if len(matches) > 1 and not inputs.get("keyword_occurrence"):
                return need("That word appears twice or more. Select which one to emphasize.")
            try:
                occurrence = int(inputs.get("keyword_occurrence", 1))
            except (TypeError, ValueError):
                occurrence = 0
            if not 1 <= occurrence <= len(matches):
                return need("Select a word heard in the first four seconds of this take.")
            key = matches[occurrence - 1]
        elif key and hid == "bw-to-color" and key["s"] < 0.2:
            # Leave a visible monochrome lead when the creator has not selected a cue.
            key = next((w for w in words if w["s"] >= 0.2), key)
            occurrence = sum(_clean(w["text"]) == _clean(key["text"]) and w["s"] <= key["s"] for w in words)
        cue = max(0.0, float(key.get("s", 0.35)))
        if hid == "freeze-stamp" and not explicit:
            # Give the expression a moment to settle. Stay inside the same
            # spoken word with room to return smoothly to the moving take.
            cue += max(0.0, min(0.18, key["e"] - cue - 1/30, duration - cue - 0.75))
        if hid == "bw-to-color" and cue < 0.06:
            return need("Choose a later word so the black and white lead is visible.")
        if duration - cue < (0.75 if hid == "freeze-stamp" else 0.2):
            return need("Choose an earlier word or keep more footage after this cue.")
        out.update(cue_s=cue, keyword_occurrence=occurrence,
                   keyword=str(key.get("text") or out["keyword"]).strip(".,!?"),
                   end_s=min(duration, max(end, cue + (1.4 if hid == "background-jump" else 0.95))))
    if hid == "big-number":
        # 1-Dec (QC call): the number on screen is the one in the system (his, when he
        # typed one in the studio), never guessed; the spoken word only times it.
        typed = str(inputs.get("number") or "").strip()
        number, index = hook_number.display_number(tokens, typed)
        if index is None and typed and key:
            index = next((i for i, w in enumerate(words) if w is key), 0)
        if index is None:
            return need(
                "Record or select an opening with the real number in its first four seconds."
            )
        # The headline takes the place of only the number and its spoken
        # unit. Keep every other word, including a different figure nearby.
        value = typed or number
        last = index
        if number:
            for stop in range(index + 1, len(tokens) + 1):
                if hook_number.uses_number(" ".join(tokens[index:stop]), number):
                    last = stop
                    break
        label = value
        if (index < last < len(tokens) and _clean(tokens[last]) in _NUMBER_UNITS
                and words[last]["s"] - words[last - 1]["e"] < 0.30):
            unit = _clean(tokens[last])
            if not (value.startswith(("$", "\u00a3", "\u20ac"))
                    and unit in {"dollar", "dollars", "pound", "pounds", "euro", "euros"}):
                label = f"{value} {unit}"
            last += 1
        out.update(
            number=value, number_label=label, cue_s=words[index]["s"],
            number_word_times=[w["s"] for w in words[index:last]],
            end_s=min(duration, max(words[index]["s"] + 1.2, words[max(index, last - 1)]["e"])),
        )
    if hid in {"proof-pop", "background-jump"}:
        field = "proof_picture" if hid == "proof-pop" else "background_picture"
        ids = [str(p["id"]) for p in pictures if p.get("id")]
        chosen = str(inputs.get(field) or (ids[0] if len(ids) == 1 else ""))
        if chosen not in ids:
            return need(
                "Choose the proof picture for this claim."
                if hid == "proof-pop"
                else "Choose the replacement background picture."
            )
        out["picture"] = chosen
    if hid == "comment-answer":
        quote = str(inputs.get("comment") or "").strip()
        if not quote:
            return need("Add the viewer question you have permission to show.")
        out["comment"] = quote[:170]
    if hid == "blind-ab":
        winner = str(inputs.get("winner") or "").strip().upper()
        if winner not in {"A", "B"}:
            return need("Choose the actual result, A or B.")
        out["winner"] = winner
        reveal = _spoken_ab_reveal(all_words, winner)
        if reveal is not None:
            out.update(ab_reveal_s=reveal, end_s=min(duration, max(end, reveal + 2.25)))
    if hid == "hands-sound-first" and inputs.get("original_action_audio") is not True:
        return need("Confirm the take contains the original sound of the action.")
    cue_fields = {
        "payoff-rewind": ("setup_s", "result_s"),
        "blind-ab": ("a_s", "b_s"),
        "mistake-replay": ("mistake_s", "correction_s"),
        "hands-sound-first": ("action_s",),
        "beat-the-clock": ("challenge_start_s", "challenge_end_s"),
        "split-screen": ("before_s", "after_s"),
    }
    if hid == "beat-the-clock":
        suggestion = clock_suggestion(all_words, duration)
        for field, value in suggestion.items():
            inputs.setdefault(field, value)
        if suggestion:
            out["clock_suggestion"] = suggestion
    if hid == "payoff-rewind":
        inputs.setdefault("setup_s", 0)
    if hid == "split-screen" and len(shots) >= 2:
        inputs.setdefault("before_s", shots[0]["out_in"])
        inputs.setdefault("after_s", shots[-1]["out_in"])
    for field in cue_fields.get(hid, ()):
        try:
            value = float(inputs[field])
        except (KeyError, ValueError, TypeError):
            return need(
                "Mark the " + field.removesuffix("_s").replace("_", " ") + " in the kept footage."
            )
        # A stated deadline may coincide with the final decoded sample.
        outside = value > duration + 1/30 if field == "challenge_end_s" else value >= duration
        if not math.isfinite(value) or value < 0 or outside:
            return need(
                "The "
                + field.removesuffix("_s").replace("_", " ")
                + " falls outside this cut. Mark it again."
            )
        out[field] = value
    for first, second in (
        ("before_s", "after_s"),
        ("a_s", "b_s"),
        ("mistake_s", "correction_s"),
        ("challenge_start_s", "challenge_end_s"),
    ):
        if (
            first in out
            and second in out
            and (
                out[second] <= out[first]
                if hid != "blind-ab"
                else abs(out[second] - out[first]) < 0.04
            )
        ):
            return need("Choose two distinct moments in the required order.")
    if hid == "hands-sound-first" and out["action_s"] > 0.2:
        return need(
            "Trim the cut to start on the original action sound, then mark it at the start."
        )
    if hid == "beat-the-clock":
        start, stop = out["challenge_start_s"], out["challenge_end_s"]
        if stop - start < 0.35:
            return need("Mark the start and end of the timed task.")
        target = " ".join(str(inputs.get("target") or title).split())
        if not target:
            return need("Name the task the viewer will see before the timer runs out.")
        out.update(target=target[:60], end_s=min(duration, stop + 0.75))
    if hid == "mistake-replay":
        start, length, resume = _replay_marks(all_words, out["mistake_s"], out["correction_s"])
        if length < 0.15 or resume - start < 0.15:
            return need("Mark the mistake and correction in two separate phrases.")
        out.update(mistake_s=start, correction_s=resume, mistake_length=length)
    if hid == "payoff-rewind":
        if abs(out["result_s"] - out["setup_s"]) < 0.1:
            return need("Choose a separate view of the finished result and the first step.")
    if hid in {"payoff-rewind", "mistake-replay"}:
        from tce.production.creatorz.engine.creatorz_reel import replay

        out["end_s"] = replay.prefix_end(out)
    if hid == "whip-in":
        out["cue_s"] = words[0]["s"]
    return out


def ensure_opening(moments, shots, hook, pictures=()):
    """Keep legacy timed moments valid. The full visual opening is composited separately."""
    if hook is None:
        return moments, ""
    first = next((s for s in shots if s.get("text")), None)
    if not first:
        return moments, f"The edit could not open with {hook.name}: it has no lines."
    cue = {"pick": first["pick"], "at": "start"}
    if hook.id == "big-number":
        for shot in (s for s in shots if s.get("out_in", 0) < OPENING_S):
            tokens = str(shot.get("text") or "").split()
            number, i = hook_number.display_number(tokens)
            if number is None:
                continue
            existing = next(
                (
                    m
                    for m in moments
                    if m.get("type") == "card_stat"
                    and str(m.get("text")) == number
                    and isinstance(m.get("at"), dict)
                    and m["at"].get("pick") == shot["pick"]
                ),
                None,
            )
            moment = existing or {
                "type": "card_stat",
                "text": number,
                "label": "",
                "at": {"pick": shot["pick"], "word": tokens[i]},
            }
            return [
                moment,
                *[m for m in moments if m is not existing],
            ], f"Opens with {hook.name}" + ("." if existing else f": {number}.")
        return (
            moments,
            f"The edit could not open with {hook.name}: no number is said in the opening lines.",
        )
    if hook.id == "whip-in":
        return [
            {"type": "whip", "at": cue},
            *[m for m in moments if m.get("type") != "whip" or m.get("at") != cue],
        ], f"Opens with {hook.name}."
    if hook.id == "proof-pop" and not pictures:
        return (
            moments,
            f"The edit could not open with {hook.name}: no picture is attached to this video.",
        )
    return moments, f"Selected opening: {hook.name}."
