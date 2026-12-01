"""Resolve the creator's opening at capture, then render that version on the actual cut."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from tce.hooks import library
from tce.hooks.catalog import BY_ID, Hook

DRAWN = tuple(BY_ID)
RECIPE_VERSION = 2
OPENING_S = 4.0
EARLY_LINES = 3
SPEECH_OPTIONAL = {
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
_NUMBER = re.compile(r"^[$£€]?\d[\d,.]*(?:%|x|k|m)?$", re.I)
_SMALL = dict(
    zip(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),
        range(20),
    )
)
_TENS = dict(
    zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10))
)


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
            return version(hook_id, candidate_id, packet_id, hit.get("inputs") or {})
    return version(hook_id, candidate_id, packet_id, {})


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


def _clean(token):
    return str(token).strip(".,;:!?\"'()").casefold()


def _spoken_number(tokens):
    """Return the literal number shown and the index of its first spoken word."""
    for index, raw in enumerate(tokens):
        token = _clean(raw)
        if _NUMBER.fullmatch(token) and len(token) <= 9:
            value = token
            if (
                index + 1 < len(tokens)
                and _clean(tokens[index + 1]) in {"percent", "percentage"}
                and not value.endswith("%")
            ):
                value += "%"
            return value, index
        units = []
        for candidate in tokens[index:]:
            split = _clean(candidate).split("-")
            if not all(
                p in _SMALL or p in _TENS or p in {"hundred", "thousand", "million", "and"}
                for p in split
            ):
                break
            units.extend(split)
        if not units or units[0] == "and":
            continue
        total = group = 0
        for part in units:
            if part in _SMALL or part in _TENS:
                group += _SMALL.get(part, _TENS.get(part, 0))
            elif part == "hundred":
                group = max(1, group) * 100
            elif part in {"thousand", "million"}:
                total += max(1, group) * (1000 if part == "thousand" else 1000000)
                group = 0
        end = index
        while end < len(tokens) and all(
            p in _SMALL or p in _TENS or p in {"hundred", "thousand", "million", "and"}
            for p in _clean(tokens[end]).split("-")
        ):
            end += 1
        suffix = (
            "%" if end < len(tokens) and _clean(tokens[end]) in {"percent", "percentage"} else ""
        )
        return str(total + group) + suffix, index
    return None, None


def _timed_words(shots):
    return [
        {"text": str(w["text"]), "s": float(w["s"]), "e": float(w["e"])}
        for shot in shots
        for w in shot.get("owords", ())
        if w.get("text") and w.get("e") is not None and w.get("s") is not None
    ]


def recipe(hook: Hook, shots, pictures=(), inputs=None):
    """Build an output-timeline opening. Only the creator's words, pictures and marked beats are used."""
    inputs = dict(inputs or {})
    all_words = _timed_words(shots)
    words = [w for w in all_words if w["s"] < OPENING_S][:14]
    duration = max((float(s.get("out_out", 0)) for s in shots), default=0.0)
    end = min(3.0, duration)
    title = str(inputs.get("title") or "").strip()[:90]
    tokens = [w["text"] for w in words]
    if not title:
        title = " ".join(tokens[:5])
    keywords = [w for w in words[:8] if len(_clean(w["text"])) >= 4]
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
    if hid not in SPEECH_OPTIONAL and not words:
        return need("Transcribe the opening so the effect can follow the spoken words.")
    if hid == "big-number":
        number, index = _spoken_number(tokens)
        # 1-Dec (QC call): the number on screen is the one in the system (his, when he
        # typed one in the studio), never guessed; the spoken word only times it.
        typed = str(inputs.get("number") or "").strip()
        if index is None and typed and key:
            index = next((i for i, w in enumerate(words) if w is key), 0)
        if index is None:
            return need(
                "Record or select an opening with the real number in its first four seconds."
            )
        out.update(
            number=typed or number, cue_s=words[index]["s"],
            end_s=min(duration, words[index]["s"] + 1.2),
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
    if hid == "hands-sound-first" and inputs.get("original_action_audio") is not True:
        return need("Confirm the take contains the original sound of the action.")
    cue_fields = {
        "payoff-rewind": ("result_s",),
        "blind-ab": ("a_s", "b_s"),
        "mistake-replay": ("mistake_s", "correction_s"),
        "hands-sound-first": ("action_s",),
        "beat-the-clock": ("challenge_start_s", "challenge_end_s"),
        "split-screen": ("before_s", "after_s"),
    }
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
        if not math.isfinite(value) or value < 0 or value >= duration:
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
        if out["challenge_start_s"] > 0.2:
            return need("Trim the cut to begin where the timed challenge starts.")
        out["end_s"] = out["challenge_end_s"]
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
            number, i = _spoken_number(tokens)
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
