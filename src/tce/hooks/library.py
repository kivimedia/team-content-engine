"""His hook library: favorites and the hooks picked for each week (T-25210).

Kept as one small file per workspace beside its recordings
(`<evidence_upload_dir>/<workspace>/hooks.json`), so the library needs no change to
the database. Writes are atomic (a temporary file, then a rename) and go one at a
time through a lock.

Shape:
    {"favorites": ["big-number", ...],
     "weeks": {"2026-11-23": [{"hook_id", "candidate_id", "why", "chosen_by", "at"}]}}

`chosen_by` is "tce" when TCE put the hook on a video, "owner" when he moved it.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tce.hooks.catalog import BY_ID, HOOKS, PREREQUISITES, WAITING, Hook, matches
from tce.settings import settings

_LOCK = asyncio.Lock()
KEEP_WEEKS = 12

# T-25711: his color for every hook and headline in the Creatorz edit. Only light,
# saturated colors the editor's 3D letters stay readable in (the letter's side is the
# same color at 58 percent), so the choice is from swatches, not any color.
SWATCHES: tuple[tuple[str, str], ...] = (
    ("#2EA3F2", "Kivi blue"),
    ("#F0E2BC", "Sand"),
    ("#FFE280", "Butter"),
    ("#B2E4FF", "Ice"),
    ("#FF8A6B", "Coral"),
    ("#7FE0B5", "Mint"),
)
SWATCH_BY_HEX = {hex_: name for hex_, name in SWATCHES}


class HookError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def store_path(ws: uuid.UUID) -> Path:
    return Path(settings.evidence_upload_dir) / str(ws) / "hooks.json"


def read_store(ws: uuid.UUID) -> dict[str, Any]:
    path = store_path(ws)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError):
        # A damaged file must not take the page down; it is rewritten on the next save.
        data = {}
    favorites = [h for h in data.get("favorites", []) if h in BY_ID]
    weeks = data.get("weeks") if isinstance(data.get("weeks"), dict) else {}
    out: dict[str, Any] = {"favorites": favorites, "weeks": weeks}
    if isinstance(data.get("style"), dict) and data["style"].get("accent") in SWATCH_BY_HEX:
        out["style"] = {"accent": data["style"]["accent"]}
    if isinstance(data.get("studio_research"), dict):
        out["studio_research"] = data["studio_research"]
    # T-25711: the trending video studio's last look and the videos he sent to be proved
    if isinstance(data.get("trending"), dict):
        out["trending"] = data["trending"]
    if isinstance(data.get("proposals"), list):
        out["proposals"] = [p for p in data["proposals"] if isinstance(p, dict) and p.get("video_id")]
    # T-25834: the trend formats picked for each week and their looked-up examples
    # T-26074: his yes or no on each trend ("format_wants"); a key missing here is erased on the next save
    # T-28289: "opening_lists" is his ordered openings per video, up to three
    # T-28433: "no_visual" is the videos he said should have no visual hook
    # T-29568: "trend_suggestions" is TCE's own ready idea for each trend he has not decided on
    for key in ("format_weeks", "format_examples", "format_wants", "format_packets", "video_openings",
                "opening_lists", "no_visual", "trend_suggestions", "studio_intents"):
        if isinstance(data.get(key), dict):
            out[key] = data[key]
    return out


def write_store(ws: uuid.UUID, data: dict[str, Any]) -> None:
    path = store_path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    weeks = data.get("weeks", {})
    if len(weeks) > KEEP_WEEKS:
        data["weeks"] = {k: weeks[k] for k in sorted(weeks)[-KEEP_WEEKS:]}
    fd, tmp = tempfile.mkstemp(prefix=".hooks-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def week_videos(lineup: dict[str, Any]) -> list[dict[str, Any]]:
    """The videos a hook can go on: this week's, not filmed yet, in recording order.
    With none of those, the spares; with none at all, an empty list."""
    primary = [i for i in lineup.get("primary") or [] if not i.get("filmed")]
    if primary:
        return primary
    return [i for i in lineup.get("reserve") or [] if not i.get("filmed")]


def _topic_text(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k) or "") for k in ("title", "big_idea", "reason"))


def place(hook: Hook, videos: list[dict[str, Any]], taken: set[str]) -> tuple[str | None, str]:
    """Which of the week's videos this hook goes on, and why, in one line."""
    if not videos:
        return None, "There is no video this week to put it on yet. Choose topics first."
    if hook.fits:
        for pool in ([v for v in videos if v["candidate_id"] not in taken], videos):
            for video in pool:
                word = matches(hook, _topic_text(video))
                if word:
                    return video["candidate_id"], f"Its topic says “{word}”: {hook.fit_reason}."
    free = [v for v in videos if v["candidate_id"] not in taken]
    if free:
        return free[0]["candidate_id"], "This hook works on any opening line, and this video had no hook yet."
    return videos[0]["candidate_id"], "This hook works on any opening line; every video already has one, so it is first in your order."


async def set_accent(ws: uuid.UUID, accent: str | None) -> dict[str, Any] | None:
    """Save his color (one of SWATCHES), or None to let each video pick from its footage."""
    if accent is not None:
        accent = accent.upper()
        if accent not in SWATCH_BY_HEX:
            raise HookError("unknown_color", "That color is not one of the readable ones on the list.", status=400)
    async with _LOCK:
        data = read_store(ws)
        if accent is None:
            data.pop("style", None)
        else:
            data["style"] = {"accent": accent}
        write_store(ws, data)
        return data.get("style")


def style_payload(data: dict[str, Any]) -> dict[str, Any]:
    """His color and the readable swatches, for the Settings page and the hook page."""
    return {
        "accent": (data.get("style") or {}).get("accent"),
        "swatches": [{"hex": h, "name": n} for h, n in SWATCHES],
    }


def style(ws: uuid.UUID) -> dict[str, Any]:
    """15-Dec QC, Ziv: the video color is a setting, so Settings reads it on its own."""
    return style_payload(read_store(ws))


def accent_rgb(ws: uuid.UUID) -> list[int] | None:
    """His color as [r, g, b] for the editor, or None (the editor picks from the footage)."""
    accent = (read_store(ws).get("style") or {}).get("accent")
    if not accent:
        return None
    return [int(accent[i:i + 2], 16) for i in (1, 3, 5)]


async def save_trending(ws: uuid.UUID, trending: dict[str, Any]) -> None:
    async with _LOCK:
        data = read_store(ws)
        data["trending"] = trending
        write_store(ws, data)


async def add_proposal(ws: uuid.UUID, proposal: dict[str, Any]) -> None:
    """A trending video he wants considered as a new hook (once each), newest first."""
    async with _LOCK:
        data = read_store(ws)
        kept = [p for p in data.get("proposals", []) if p.get("video_id") != proposal["video_id"]]
        data["proposals"] = [{**proposal, "at": _now()}, *kept][:30]
        write_store(ws, data)


async def toggle_favorite(ws: uuid.UUID, hook_id: str, on: bool) -> list[str]:
    if hook_id not in BY_ID:
        raise HookError("unknown_hook", "That hook is not in the library.", status=404)
    async with _LOCK:
        data = read_store(ws)
        favorites = [h for h in data["favorites"] if h != hook_id]
        if on:
            favorites.append(hook_id)
        data["favorites"] = favorites
        write_store(ws, data)
        return favorites


def intent(data, request_id, payload, current):
    """Reject an old network retry after a newer selection, even if the hook matches again."""
    if not request_id:
        return False
    import hashlib
    signature = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    seen = data.setdefault("studio_intents", {})
    if request_id in seen:
        if seen[request_id]["signature"] != signature or not current:
            raise HookError("changed_since", "This choice changed. Refresh before trying again.")
        return True
    if len(seen) >= 512:
        del seen[min(seen, key=lambda key: seen[key]["at"])]
    seen[request_id] = {"at":_now(), "signature":signature}
    return False


async def pick(
    ws: uuid.UUID, week: str, hook_id: str, lineup: dict[str, Any], candidate_id: str | None = None,
    inputs: dict[str, Any] | None = None, *, start_script: bool = False, move_from: str | None = None,
    keep_words: bool = False, request_id: str | None = None,
) -> dict[str, Any]:
    """One active opening per video. A weekly pick can still be moved explicitly."""
    hook = BY_ID.get(hook_id)
    if hook is None:
        raise HookError("unknown_hook", "That hook is not in the library.", status=404)
    videos = week_videos(lineup)
    async with _LOCK:
        data = read_store(ws)
        old = data["weeks"].get(week, [])
        current = next((p for p in old if p.get("request_id") == request_id and request_id), None)
        if intent(data,request_id,["hook",week,hook_id,candidate_id,inputs,move_from,keep_words],current):
            return {**current, "start_writer":False}
        if keep_words and candidate_id:
            from tce.hooks import edit_open, format_library
            if (edit_open.selected(ws, candidate_id) or no_visual(ws, candidate_id)
                    or format_library.format_on(ws, candidate_id)):
                raise HookError("changed_since", "This opening has changed. Refresh before recording.")
        # A hook is a reusable recipe. A pick is owned by a video. Moving it from
        # another video requires that exact source, never infer a move from the recipe.
        source = next((p for p in old if move_from is not None and (p.get("candidate_id") or "") == move_from
                       and p.get("hook_id") == hook_id), None)
        if move_from is not None and (not candidate_id or not source):
            raise HookError("changed_since", "This opening has changed. Refresh before moving it.")
        picks = [p for p in old if p is not source]
        if candidate_id is not None:
            if candidate_id not in {v["candidate_id"] for v in videos}:
                raise HookError("not_this_week", "That video is not on this week's list to record.", status=400)
            chosen, why, by = candidate_id, "You put it on this video.", "owner"
        else:
            taken = {p.get("candidate_id") for p in picks if p.get("candidate_id")}
            existing = next((p for p in picks if p.get("hook_id") == hook_id), None)
            if existing and (inputs is None or (existing.get("inputs") or {}) == inputs):
                if request_id:
                    existing["request_id"] = request_id
                    write_store(ws, data)
                return {**existing, "start_writer": False} if start_script else existing
            taken.update(data.get("no_visual") or {})
            targets = [v for v in videos if v["candidate_id"] not in taken]
            if videos and not targets:
                raise HookError("choose_video", "Every video has a choice. Select a video to replace its opening.")
            chosen, why = place(hook, targets, taken)
            by = "tce"
        entry = {"hook_id": hook_id, "candidate_id": chosen, "why": why, "chosen_by": by, "at": _now()}
        previous_pick = next((p for p in old if p.get("hook_id") == hook_id and p.get("candidate_id") == chosen), {})
        entry["inputs"] = dict(inputs if inputs is not None else previous_pick.get("inputs") or {})
        if request_id:
            entry["request_id"] = request_id
        if keep_words:
            entry["prepared"] = True
            entry["script"] = {"state": "fitted", "detail": "Using the words in your approved script.", "at": _now()}
        if start_script and chosen:
            script = previous_pick.get("script") or {}
            recently_writing = False
            if script.get("state") == "writing":
                try:
                    age = datetime.now(UTC) - datetime.fromisoformat(script["at"])
                    recently_writing = age.total_seconds() < 1200
                except (KeyError, TypeError, ValueError):
                    pass
            same = previous_pick.get("chosen_by") == by and (previous_pick.get("inputs") or {}) == entry["inputs"]
            if not move_from and same and (recently_writing or script.get("state") == "fitted"):
                if request_id:
                    previous_pick["request_id"] = request_id
                    write_store(ws, data)
                return {**previous_pick, "start_writer": False}
            detail = ("Choosing the best video for it, then writing an opening for it."
                      if by == "tce" else "Writing an opening for this hook.")
            entry["generation"] = str(uuid.uuid4())
            entry["script"] = {"state":"writing", "detail":detail, "at":_now()}
        bindings = data.setdefault("video_openings", {})
        if move_from and move_from != chosen and bindings.get(move_from, hook_id) == hook_id:
            bindings[move_from] = None
        if chosen:
            picks = [p for p in picks if p.get("candidate_id") != chosen]
            bindings[chosen] = hook_id
            # T-28433: picking a hook for a video undoes an earlier "no visual hook" on it
            (data.get("no_visual") or {}).pop(str(chosen), None)
        picks.append(entry)
        data["weeks"][week] = picks
        write_store(ws, data)
        return {**entry, "start_writer":True} if start_script and chosen else entry


async def repoint(ws: uuid.UUID, week: str, hook_id: str, expected: str, chosen: str, why: str) -> bool:
    """Move a pick TCE placed to the video the AI chose (T-25711), with its reason.
    Nothing moves when he placed it himself or it moved since."""
    async with _LOCK:
        data = read_store(ws)
        for entry in data["weeks"].get(week, []):
            if entry.get("hook_id") != hook_id or entry.get("candidate_id") != expected:
                continue
            if entry.get("chosen_by") != "tce" or chosen in (data.get("no_visual") or {}):
                return False
            if any(other is not entry and other.get("candidate_id") == chosen for other in data["weeks"].get(week, [])):
                return False
            if chosen != expected:
                bindings = data.setdefault("video_openings", {})
                if bindings.get(expected, hook_id) == hook_id:
                    bindings[expected] = None
                bindings[chosen] = hook_id
            entry.update({"candidate_id": chosen, "why": f"TCE chose it: {why}", "chosen_by": "tce", "at": _now()})
            if chosen != expected:
                if (entry.get("script") or {}).get("state") != "writing":
                    entry["script"] = None
                if not entry.get("request_id"):
                    entry["inputs"] = {}
                entry.pop("prepared", None)
            write_store(ws, data)
            return True
    return False


async def set_script(
    ws: uuid.UUID, week: str, hook_id: str, candidate_id: str, state: str, detail: str, **extra: Any
) -> bool:
    """Write how the script follows this pick (T-25711). Only on the pick that is
    still on that video: a pick moved meanwhile is not overwritten by a stale run."""
    async with _LOCK:
        data = read_store(ws)
        picks = data["weeks"].get(week, [])
        for entry in picks:
            if entry.get("hook_id") == hook_id and entry.get("candidate_id") == candidate_id:
                generation = extra.pop("_generation", None)
                if generation and generation != entry.get("generation"):
                    return False
                entry["script"] = {"state": state, "detail": detail, "at": _now(), **extra}
                write_store(ws, data)
                return True
    return False


async def update_number(
    ws: uuid.UUID, week: str, hook_id: str, candidate_id: str, value: str | None, *, rewrite: bool = False,
) -> str | None:
    """Update this video's number or mark its existing choice for a script rewrite."""
    async with _LOCK:
        data = read_store(ws)
        if data.get("video_openings", {}).get(candidate_id, hook_id) != hook_id:
            return None
        for key_week in sorted((k for k in data["weeks"] if k <= week), reverse=True):
            for entry in reversed(data["weeks"][key_week]):
                if entry.get("hook_id") == hook_id and entry.get("candidate_id") == candidate_id:
                    if rewrite:
                        entry["script"] = {"state": "writing", "detail": "Checking the source for the opening.", "at": _now()}
                    else:
                        inputs = dict(entry.get("inputs") or {})
                        if value is None:
                            inputs.pop("number", None)
                        else:
                            inputs["number"] = value
                        entry["inputs"] = inputs
                    write_store(ws, data)
                    return key_week
    return None


async def unpick(ws: uuid.UUID, week: str, hook_id: str, candidate_id: str | None = None) -> None:
    """Remove just the selected assignment. Older clients can omit an unambiguous target."""
    async with _LOCK:
        data = read_store(ws)
        picks = data["weeks"].get(week, [])
        matches = [p for p in picks if p.get("hook_id") == hook_id
                   and (candidate_id is None or (p.get("candidate_id") or "") == candidate_id)]
        if len(matches) > 1:
            raise HookError("choose_video", "Choose which video to remove this opening from.")
        if not matches:
            return
        cid = matches[0].get("candidate_id")
        bindings = data.setdefault("video_openings", {})
        if cid and bindings.get(cid, hook_id) == hook_id:
            bindings[cid] = None
        data["weeks"][week] = [p for p in picks if p is not matches[0]]
        write_store(ws, data)


async def library(ws: uuid.UUID, week: str, lineup: dict[str, Any], preview_url: Any) -> dict[str, Any]:
    """The page's whole read: every hook (favorites first), this week's picks with the
    video each one is on, and the videos he can move one to.

    A pick whose video has left the week (taken out, or filmed) is put on another
    video and saved, and its line says so: nothing silently points at a gone video."""
    videos = week_videos(lineup)
    # A filmed video remains bound for its edit. Only potential new targets exclude it.
    scheduled = list(lineup.get("primary") or []) + list(lineup.get("reserve") or [])
    titles = {v["candidate_id"]: v.get("title") or "" for v in scheduled}
    async with _LOCK:
        data = read_store(ws)
        picks = data["weeks"].get(week, [])
        changed = False
        # Reserve valid placements before repairing stale ones so that an old
        # missing video can never steal an assignment, or a previous opt-out.
        taken = {p.get("candidate_id") for p in picks if p.get("candidate_id") in titles}
        taken.update(data.get("no_visual") or {})
        kept: list[dict[str, Any]] = []
        # Earlier stores could contain two openings on one video. The last pick wins.
        latest = {p.get("candidate_id"): p for p in picks if p.get("candidate_id")}
        for entry in picks:
            if entry.get("candidate_id") and latest.get(entry["candidate_id"]) is not entry:
                changed = True
                continue
            hook = BY_ID.get(entry.get("hook_id"))
            if hook is None:
                changed = True
                continue
            if entry.get("candidate_id") not in titles:
                free = [v for v in videos if v["candidate_id"] not in taken]
                chosen, why = place(hook, free, taken)
                if chosen != entry.get("candidate_id"):
                    left = "Its video left this week's list. " if entry.get("candidate_id") else ""
                    original = entry.get("candidate_id")
                    bindings = data.setdefault("video_openings", {})
                    if original and bindings.get(original, hook.id) == hook.id:
                        bindings[original] = None
                    if chosen:
                        bindings[chosen] = hook.id
                    entry = {**entry, "candidate_id": chosen, "why": left + why, "chosen_by": "tce", "at": _now(), "script": None, "inputs": {}, "prepared": False}
                    changed = True
            if entry.get("candidate_id"):
                taken.add(entry["candidate_id"])
            kept.append(entry)
        if changed:
            data["weeks"][week] = kept
            write_store(ws, data)
    favorites = data["favorites"]
    def view(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "candidate_id": entry.get("candidate_id"),
            "title": titles.get(entry.get("candidate_id") or "", ""),
            "why": entry.get("why", ""),
            "chosen_by": entry.get("chosen_by", "tce"),
            "script": entry.get("script"),
            "inputs": entry.get("inputs") or {},
            "request_id": entry.get("request_id"),
        }

    by_hook: dict[str, list[dict[str, Any]]] = {}
    for entry in kept:
        by_hook.setdefault(entry["hook_id"], []).append(view(entry))
    order = sorted(HOOKS, key=lambda h: (h.id not in favorites, HOOKS.index(h)))
    hooks = []
    for hook in order:
        assignments = by_hook.get(hook.id, [])
        hooks.append({
            "id": hook.id,
            "name": hook.name,
            "what": hook.what,
            "record": hook.record,
            "preview_url": preview_url(hook.id),
            "inputs": list(PREREQUISITES.get(hook.id, ())),
            "has_example_footage": hook.preview.is_file(),
            "editable": True,
            "favorite": hook.id in favorites,
            "pick": assignments[-1] if assignments else None,
            "picks": assignments,
        })
    featured = None
    if videos:
        from tce.hooks import edit_open, format_library
        first = videos[0]
        cid = first["candidate_id"]
        selected = edit_open.selected(ws, cid)
        if selected in BY_ID:
            featured = selected
        elif not format_library.format_on(ws, cid):
            suggestion = recommend(ws, cid, _topic_text(first))
            featured = suggestion["id"] if suggestion else None
    return {
        "featured_hook_id": featured,
        "week_start": week,
        "hooks": hooks,
        "picked": len(kept),
        "favorites": len(favorites),
        "videos": [{"candidate_id": v["candidate_id"], "title": v.get("title") or ""} for v in videos],
        "proved": sum(h.preview.is_file() for h in HOOKS),
        "available": len(HOOKS),
        # T-26347: openings still waiting for a proof clip; read only, never pickable.
        "waiting": [
            {"id": h.id, "name": h.name, "what": h.what, "record": h.record,
             "coach": list(h.coach), "waiting_for": h.waiting_for}
            for h in WAITING
        ],
        "style": style_payload(data),
    }


# T-28289 (9-Dec): his ordered list of openings for one video, up to three. The first
# is the one he wants on the video; the second and third are next in line, in his
# order, for when the one before cannot be used. One opening may sit on several
# videos' lists. Each item may carry his note ("only if the
# script has a real number").
MAX_OPENINGS = 3


def _norm(text: Any) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in str(text or "").lower()).split())


def opening_choice(value: Any) -> dict[str, str] | None:
    """An opening by id or by its name as he says it: a hook, or a whole-video format."""
    from tce.hooks import formats

    key = str(value or "").strip()
    hook = BY_ID.get(key)
    if hook is not None:
        return {"id": hook.id, "name": hook.name, "kind": "hook"}
    fmt = formats.BY_ID.get(key)
    if fmt is not None:
        return {"id": fmt.id, "name": fmt.name, "kind": "format"}
    said = _norm(key)
    if not said:
        return None
    for hook in HOOKS:
        if _norm(hook.name) == said or _norm(hook.id) == said:
            return {"id": hook.id, "name": hook.name, "kind": "hook"}
    trimmed = said.removesuffix(" format").removesuffix(" trend").strip()
    for fmt in formats.FORMATS:
        if _norm(fmt.name) in (said, trimmed) or _norm(fmt.id) in (said, trimmed):
            return {"id": fmt.id, "name": fmt.name, "kind": "format"}
    return None


def all_opening_choices() -> list[dict[str, str]]:
    from tce.hooks import formats

    return ([{"id": h.id, "name": h.name, "kind": "hook"} for h in HOOKS]
            + [{"id": f.id, "name": f.name, "kind": "format"} for f in formats.FORMATS])


def clean_opening_list(items: Any) -> list[dict[str, str]]:
    """[id or name or {"id", "note"}] -> [{"id", "note"}], checked; raises HookError."""
    if not isinstance(items, list):
        raise HookError("bad_openings", "Send the openings as a list, first choice first.", status=422)
    if len(items) > MAX_OPENINGS:
        raise HookError("too_many", f"A video takes up to {MAX_OPENINGS} openings, in order.", status=422)
    out: list[dict[str, str]] = []
    for item in items:
        raw, note = (item.get("id"), item.get("note")) if isinstance(item, dict) else (item, None)
        choice = opening_choice(raw)
        if choice is None:
            raise HookError("unknown_opening", f"“{str(raw)[:60]}” is not an opening in the library.", status=422)
        if any(o["id"] == choice["id"] for o in out):
            raise HookError("repeated", f"{choice['name']} is on this video's list twice.", status=422)
        note = str(note or "").strip()
        if len(note) > 200:
            raise HookError("long_note", "Keep each opening's note under 200 characters.", status=422)
        out.append({"id": choice["id"], **({"note": note} if note else {})})
    return out


def opening_list(ws: uuid.UUID, candidate_id: str) -> dict[str, Any]:
    """His list for one video, with the names, and what is on the video right now."""
    from tce.hooks import edit_open, format_library

    data = read_store(ws)
    saved = (data.get("opening_lists") or {}).get(str(candidate_id)) or {}
    openings = []
    for place_no, item in enumerate(saved.get("openings") or [], start=1):
        choice = opening_choice(item.get("id")) if isinstance(item, dict) else None
        if choice is not None:
            openings.append({"place": place_no, **choice, "note": item.get("note") or ""})
    hook = BY_ID.get(edit_open.selected(ws, candidate_id))
    fmt = format_library.format_on(ws, candidate_id)
    on_video = []
    if fmt is not None:
        on_video.append({"id": fmt[0].id, "name": fmt[0].name, "kind": "format"})
    if hook is not None:
        on_video.append({"id": hook.id, "name": hook.name, "kind": "hook"})
    first = openings[0]["id"] if openings else None
    return {
        "candidate_id": str(candidate_id),
        "openings": openings,
        "on_video": on_video,
        "first_is_on": first is None or any(o["id"] == first for o in on_video),
        "set_by": saved.get("by"),
        "at": saved.get("at"),
    }


async def set_opening_list(
    ws: uuid.UUID, candidate_id: str, items: Any, *, by: str = "owner", expect: list[str] | None = None,
) -> list[dict[str, str]]:
    """Save his ordered list for one video and return the list it replaced.

    `expect` (the ids as last read) stops a stale write: when the list changed since,
    nothing is saved. An empty list clears it."""
    cleaned = clean_opening_list(items)
    async with _LOCK:
        data = read_store(ws)
        lists = data.setdefault("opening_lists", {})
        previous = list((lists.get(str(candidate_id)) or {}).get("openings") or [])
        if expect is not None and [p.get("id") for p in previous] != list(expect):
            raise HookError("changed_since", "This video's openings changed since they were read. Read them again.")
        if cleaned:
            lists[str(candidate_id)] = {"openings": cleaned, "by": by[:20], "at": _now()}
        else:
            lists.pop(str(candidate_id), None)
        write_store(ws, data)
        return previous


# T-28433 (10-Dec call): "I expect TCE to suggest a hook on every single video that I
# do, it should offer me a hook and should recommend a hook unless I already said which
# hook, or if I asked for no hooks. Visual hooks should be the norm, the standard and the
# default." A video with no visual hook gets one recommended on the recording screen.


def no_visual(ws: uuid.UUID, candidate_id: str) -> bool:
    """True when he said this video should have no visual hook."""
    return str(candidate_id) in (read_store(ws).get("no_visual") or {})


async def set_no_visual(ws: uuid.UUID, candidate_id: str, off: bool) -> None:
    """Record (or take back) his "no visual hook on this video"."""
    async with _LOCK:
        data = read_store(ws)
        marks = data.setdefault("no_visual", {})
        if off:
            marks[str(candidate_id)] = {"at": _now()}
        else:
            marks.pop(str(candidate_id), None)
        write_store(ws, data)


def recommend(ws: uuid.UUID, candidate_id: str, text: str, *, has_format: bool = False) -> dict[str, Any] | None:
    """The visual hook TCE recommends for a video that has none yet, with why, and two
    others he can take instead. None when the video already has a hook or a trend
    format, or he said no visual hook on it.

    Only offer openings whose required material is ready. Respect explicit
    preferences, then use the evidence, script, favorites and matched outcomes.
    A prepared viewer comment is the only approved field shared with the recorder."""
    from tce.hooks import auto_inputs, edit_open, hook_learning
    from tce.hooks.catalog import menu

    cid = str(candidate_id)
    data = read_store(ws)
    if has_format or cid in (data.get("no_visual") or {}) or BY_ID.get(edit_open.selected(ws, cid)):
        return None
    saved = ((data.get("opening_lists") or {}).get(cid) or {}).get("openings") or []
    listed = [item.get("id") for item in saved if isinstance(item, dict)]
    if listed and listed[0] not in BY_ID:
        return None  # his first choice is a whole-video format: he already said which
    on_other = {h for c, h in (data.get("video_openings") or {}).items() if h and c != cid}
    favorites = data.get("favorites") or []
    candidates = menu(text, limit=len(HOOKS))
    prepared = auto_inputs.for_candidate(ws, cid, text)
    evidence: dict[str, str] = {}
    for hid in auto_inputs.preferred(prepared):
        if hid in BY_ID and hid in PREREQUISITES and auto_inputs.can_prepare(hid, prepared):
            evidence[hid] = "TCE can prepare this visual from the script or approved material."
    for hid, why in evidence.items():
        hook = BY_ID[hid]
        candidates.append({"id": hid, "name": hook.name, "what": hook.what, "why": why})
    scores = hook_learning.ranking(ws)
    fitted = [item for item in candidates if item["why"] != "It fits any opening."]

    def order(item: dict[str, str]) -> tuple[bool, bool, bool, bool, float]:
        hid = item["id"]
        return (hid not in evidence, hid in on_other, item not in fitted,
                hid not in favorites, -scores.get(hid, 0.0))

    candidates.sort(key=order)
    first: dict[str, str] | None = None
    for hook_id in listed:
        hook = BY_ID.get(hook_id)
        if hook is not None and (not PREREQUISITES.get(hook_id) or hook_id in evidence):
            first = {"id": hook.id, "name": hook.name, "what": hook.what,
                     "why": "It is first on your own list of openings for this video."}
            break
    if first is None:
        if not candidates:
            return None
        first = dict(candidates[0])
        if first["id"] in favorites and first not in fitted:
            first["why"] = "One of your favorite hooks, and it fits any opening."
    hook = BY_ID[first["id"]]
    if hook.id in evidence:
        # Do not repeat a request to manually provide something the system has.
        record = "Read the opening as written. TCE will prepare the visual."
    else:
        record = hook.record
    others = [dict(item) for item in candidates if item["id"] != first["id"]][:2]
    def safe_fields(hid: str) -> dict[str, Any]:
        if hid == "comment-answer" and prepared.get("comment"):
            return {"inputs": {"comment": prepared["comment"]}}
        return {}

    for item in others:
        item.update(safe_fields(item["id"]))
    return {
        "id": hook.id,
        **safe_fields(hook.id),
        "name": hook.name,
        "what": hook.what,
        "record": record,
        "coach": [record] if hook.id in evidence else list(hook.coach) or [hook.record],
        "why": first["why"],
        "others": others,
    }


def hooks_for_week(ws: uuid.UUID, week: str) -> dict[str, list[str]]:
    """candidate_id -> the names of the hooks picked onto it this week (the week page)."""
    out: dict[str, list[str]] = {}
    for entry in read_store(ws)["weeks"].get(week, []):
        hook = BY_ID.get(entry.get("hook_id"))
        if hook is not None and entry.get("candidate_id"):
            out.setdefault(entry["candidate_id"], []).append(hook.name)
    return out


def for_video(ws: uuid.UUID, week: str, candidate_id: str) -> list[dict[str, Any]]:
    """The hooks picked onto one video this week, with what to do on camera (T-25711).

    The recording screen reads this before he presses record. Read only: a pick whose
    video left the week is moved by the library page, not here."""
    out: list[dict[str, Any]] = []
    from tce.hooks import edit_open
    active = edit_open.selected(ws, candidate_id)
    weeks = read_store(ws)["weeks"]
    dates = sorted((key for key in weeks if key <= week), reverse=True)
    entries = (entry for key in dates for entry in reversed(weeks[key]))
    for entry in entries:
        hook = BY_ID.get(entry.get("hook_id"))
        if hook is None or hook.id != active or entry.get("candidate_id") != candidate_id:
            continue
        ready = entry.get("prepared") and hook.id in PREREQUISITES
        record = "Read the opening as written. TCE will prepare the visual." if ready else hook.record
        out.append({
            "id": hook.id,
            "name": hook.name,
            "what": hook.what,
            "record": record,
            "request_id":entry.get("request_id"),
            "coach": [record] if ready else list(hook.coach) or [record],
            "inputs": entry.get("inputs") or {},
            "why": entry.get("why", ""),
            "chosen_by": entry.get("chosen_by", "tce"),
            "script": entry.get("script"),
        })
        break
    # An instant script has a permanent per-video choice, without taking
    # another candidate's slot in the week picker.
    if not out and active in BY_ID and not PREREQUISITES.get(active):
        hook = BY_ID[active]
        out.append({"id": hook.id, "name": hook.name, "what": hook.what,
                    "record": hook.record, "coach": list(hook.coach) or [hook.record],
                    "inputs": {}, "why": "Fits this script in a single take.", "ready_read": True,
                    "chosen_by": "tce", "script": None})
    return out
