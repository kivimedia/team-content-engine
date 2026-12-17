"""Ground opening choices in this topic's approved materials and kept speech.

Never transfer timing numbers between recordings. Find cues on the final timeline,
then let edit_open validate the same constraints as an explicitly marked edit.
"""
from __future__ import annotations

import re

from tce.hooks.catalog import PREREQUISITES

_MARKERS = {
    "before_s": r"\bbefore\b(?:\s*[:,]|\s+(?:we|i|the|this|it|you)\b)|\bhere(?:'s| is) the before\b|לפני השינוי",
    "after_s": r"\bafter\b(?:\s*[:,]|\s+(?:we|i|the|this|it|you)\b)|\bhere(?:'s| is) the after\b|אחרי השינוי",
    "result_s": r"\b(?:here(?:'s| is)|this is|look at|you can see|check out) (?:the |our |your )?(?:finished (?:result|product|setup|room|job)|final (?:result|version|reveal|look)|end result|result|payoff|finished)\b|\bhere(?:'s| is) how it turned out\b|הנה התוצאה",
    "mistake_s": r"\b(?:here(?:'s| is)|this is|watch|look at) (?:the |my |our )?(?:mistake|error|wrong way|problem)\b|\bmistake\s*[:.](?:\s|$)|הנה הטעות",
    "correction_s": r"\b(?:here(?:'s| is)|this is|watch|look at) (?:the |my |our )?(?:fix|correction|right way|solution)\b|\b(?:fix|correction)\s*[:.](?:\s|$)|הנה התיקון",
    "a_s": r"\b(?:option|choice|version|example|sample) a\b",
    "b_s": r"\b(?:option|choice|version|example|sample) b\b",
}
_WIN = re.compile(r"\b(?:the winner is|i pick|i choose|we picked|we chose) (?:option )?([ab])\b|\boption ([ab]) wins\b", re.I)
_BUSINESS = ("proof-pop", "comment-answer", "payoff-rewind", "mistake-replay", "split-screen", "blind-ab")


def _find(text):
    normalized = text.lower().replace("’", "'")
    found = {}
    for field, pattern in _MARKERS.items():
        hits = list(re.finditer(pattern, normalized))
        if len(hits) == 1:
            found[field] = hits[0].start()
    winners = {next(x for x in m.groups() if x).upper() for m in _WIN.finditer(normalized)}
    return found, next(iter(winners)) if len(winners) == 1 else None


def _query(text):
    # Only a question the speaker actually says. No name, attribution or invented quote.
    q = re.match(r"""^\s*(?:[“"])?((?:how|what|why|which|when|can|where|do|does|is|should|could|would|will)\b[^.?!\n]{6,152}\?)""", text, re.I)
    if q and not re.search(r"@|(?:https?|www)[.:]|\d{6,}", q[1]):
        return q[1]
    return None


def preferred(prepared):
    return [hid for hid in _BUSINESS if can_prepare(hid, prepared)]


def can_prepare(hook_id, prepared):
    required = PREREQUISITES.get(hook_id, ())
    return all(prepared.get(k) or k in prepared.get("_cues", ()) for k in required)


def _terms(line):
    return set(re.findall(r"[^\W_]{4,}", line.casefold())) - {
        "here", "what", "that", "this", "your", "from", "have", "look", "about",
        "picture", "with", "show", "screenshot", "proof", "there", "these", "which",
    }


def match_picture(text, pictures):
    """Only pick among attachments of this cut, never another client's media."""
    terms = _terms(text)
    hits = []
    for p in pictures:
        if not p.get("id"):
            continue
        hint = " ".join(str(p.get(k) or "") for k in ("description", "caption", "label", "note", "name"))
        common = terms & _terms(hint)
        if len(common) >= 2:
            hits.append((len(common), str(p["id"])))
    hits.sort(reverse=True)
    if hits and (len(hits) == 1 or hits[0][0] > hits[1][0]):
        return hits[0][1]
    return None


def for_candidate(ws, candidate_id, text):
    """The same-topic preflight. Only cue names, never times guessed from a script."""
    from tce.hooks import library

    text = str(text or "")[:20000]
    cues, winner = _find(text)
    for first, second in (("before_s", "after_s"), ("mistake_s", "correction_s")):
        if first in cues and second in cues and cues[first] >= cues[second]:
            cues.pop(second)
    ready = {"_cues": tuple(cues)}
    if winner:
        ready["winner"] = winner
    question = _query(text)
    if question:
        ready["comment"] = question
    # A question previously authorized for this exact video can be reused if it
    # still occurs in the current script. Never import a private thread.
    if ws and candidate_id:
        approved = approved_id(ws, candidate_id)
        if approved:
            ready["proof_picture"] = approved
        data = library.read_store(ws)
        for week in sorted(data.get("weeks", {}), reverse=True):
            picks = [entry for entry in data["weeks"][week]
                     if str(entry.get("candidate_id")) == str(candidate_id)]
            if not picks:
                continue
            pick = picks[-1]
            comment = str((pick.get("inputs") or {}).get("comment") or "").strip()
            if pick.get("hook_id") == "comment-answer" and comment and comment in text:
                ready["comment"] = comment
            break
    return ready


def prepare(hook_id, shots, pictures, inputs):
    """Infer only unambiguous evidence. User-supplied fields always win."""
    selected = dict(inputs or {})
    if hook_id not in _BUSINESS:
        return selected
    words = [(str(w["text"]), float(w["s"])) for shot in shots for w in shot.get("owords", ())
             if w.get("text") and w.get("s") is not None and w.get("e") is not None]
    line = " ".join(word for word, _ in words)
    if hook_id == "proof-pop" and not selected.get("proof_picture"):
        best = match_picture(" ".join(word for word, t in words if t < 5), pictures)
        if best:
            selected["proof_picture"] = best
    if hook_id == "comment-answer":
        question = _query(line)
        if question:
            selected.setdefault("comment", question)
    cues, winner = _find(line)
    if hook_id == "blind-ab" and winner:
        selected.setdefault("winner", winner)
    offsets = []
    offset = 0
    for word, t in words:
        offsets.append((offset, t))
        offset += len(word) + 1
    for field in PREREQUISITES.get(hook_id, ()):
        if field not in cues or field in selected:
            continue
        t = next((t for pos, t in reversed(offsets) if pos <= cues[field]), None)
        if t is not None:
            selected[field] = t
    return selected


def _folder(ws, candidate_id):
    from uuid import UUID
    from tce.hooks import library

    try:
        return library.store_path(UUID(str(ws))).parent / "approved-hook-pictures" / str(UUID(str(candidate_id)))
    except ValueError:
        return None


def approved_id(ws, candidate_id):
    folder = _folder(ws, candidate_id)
    if not folder:
        return None
    try:
        key = (folder / "active").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if re.fullmatch(r"proof-[a-f0-9]{32}", key) and (folder / (key + ".png")).is_file():
        return key
    return None


def picture(ws, candidate_id, key):
    """A removed proof can never be replaced silently on a captured take."""
    if not key or key != approved_id(ws, candidate_id):
        return None
    return _folder(ws, candidate_id) / (key + ".png")


def approve_picture(ws, candidate_id, content):
    import hashlib
    import io
    import os
    from tempfile import TemporaryDirectory
    from PIL import Image, ImageOps

    folder = _folder(ws, candidate_id)
    if not folder or not 0 < len(content) <= 10 * 1024 * 1024:
        raise ValueError("Use an image up to 10 MB.")
    try:
        with Image.open(io.BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > 16000000 or min(img.size) < 80:
                raise ValueError("Use a clear screenshot up to 16 megapixels.")
            photo = ImageOps.exif_transpose(img).convert("RGB")
            photo.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            photo.info.clear()
            data = io.BytesIO()
            photo.save(data, format="PNG")
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("Choose a JPEG, PNG or WebP image.") from exc
    key = "proof-" + hashlib.sha256(data.getvalue()).hexdigest()[:32]
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    previous = approved_id(ws, candidate_id)
    with TemporaryDirectory(dir=folder) as stage:
        from pathlib import Path
        tmp = Path(stage)
        (tmp / "image").write_bytes(data.getvalue())
        (tmp / "active").write_text(key, encoding="ascii")
        os.replace(tmp / "image", folder / (key + ".png"))
        os.replace(tmp / "active", folder / "active")
    if previous and previous != key:
        (folder / (previous + ".png")).unlink(missing_ok=True)
    return {"id": key}


def remove_picture(ws, candidate_id):
    folder = _folder(ws, candidate_id)
    key = approved_id(ws, candidate_id)
    if key:
        (folder / "active").unlink(missing_ok=True)
        (folder / (key + ".png")).unlink(missing_ok=True)


def studio_proof(ws, candidate_id, hook_id, inputs, pictures, *, preview=False):
    """Keep library photos separate from ordinary upload attachments."""
    if hook_id != "proof-pop":
        return None
    key = (inputs or {}).get("proof_picture")
    if preview and not key and not pictures:
        key = approved_id(ws, candidate_id)
    return picture(ws, candidate_id, key)


def attach_choice(ws, candidate_id, hook_id, inputs):
    result = dict(inputs)
    if hook_id == "proof-pop" and "proof_picture" not in result:
        key = approved_id(ws, candidate_id)
        if key:
            result["proof_picture"] = key
    return result
