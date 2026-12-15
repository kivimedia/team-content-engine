"""How the owner's published openings really did on Instagram.

The weekly view report (KM BOT, Marketing) reads Instagram's own numbers for every
video TCE published and keeps them in one small file per day. This module only reads
those files. It starts no network request and reads nobody's comments.

Two uses:
- the Library card of a posted video says how many people left in the first 3 seconds;
- the script writer sees his best and worst opening lines before it writes new ones.

First read, 15-Dec-2026: 33 videos, about 7 in 10 people gone within 3 seconds. Openings
that began with something that happened kept more people than flat corrections ("Your X
is not..."). Each video reached only 20 to 90 people, so this is a direction to follow
and keep checking, never proof.
"""

from __future__ import annotations

import re
from typing import Any

from tce.hooks import hook_readbacks as readbacks

# Below this many people one viewer moves the number by more than 5 points.
MIN_REACH = 20
# Fewer videos than this say nothing about how he should open.
MIN_VIDEOS = 12
SHOWN = 4
LINE_WORDS = 16


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return float(value)


def readings() -> dict[str, dict[str, Any]]:
    """Upload id -> its newest Instagram numbers. Empty when nothing was ever read."""
    registry = readbacks._items(
        readbacks._read(readbacks._VIEW_ROOT / "registry.json"), "videos"
    )
    uploads = {r.get("key"): str(r.get("upload") or "") for r in registry if r.get("key")}
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(
        (readbacks._VIEW_ROOT / "snapshots").glob("????-??-??.json"), reverse=True
    )[:8]:
        snapshot = readbacks._read(path)
        if snapshot.get("date") != path.stem:
            continue
        for row in readbacks._items(snapshot, "videos"):
            upload, numbers = uploads.get(row.get("key")), row.get("ig_insights")
            if not upload or upload in found or not isinstance(numbers, dict):
                continue
            skip, watched, reach = (
                _number(numbers.get(k)) for k in ("skip_rate", "avg_watch_s", "reach")
            )
            if skip is None or skip > 100 or reach is None:
                continue
            found[upload] = {
                "skip_rate": round(skip),
                "avg_watch_s": round(watched, 1) if watched is not None else None,
                "reach": int(reach),
                "line": " ".join(str(row.get("line") or "").split()[:LINE_WORDS]),
                "observed_on": path.stem,
            }
    return found


def is_owner(ws: Any) -> bool:
    """The view report covers one workspace: his own."""
    return ws in readbacks.owner_workspace_ids() and str(ws) == str(
        readbacks.settings.editor_default_workspace_id
    )


def for_library(ws: Any) -> dict[str, dict[str, Any]]:
    """What a Library card shows, without the spoken line."""
    if not is_owner(ws):
        return {}
    return {
        upload: {k: v for k, v in row.items() if k != "line"}
        for upload, row in readings().items()
    }


def prompt_block(ws: Any) -> str:
    """His own openings with what they did, for the script writer. Empty when thin."""
    if not is_owner(ws):
        return ""
    rows = [r for r in readings().values() if r["reach"] >= MIN_REACH and r["line"]]
    if len(rows) < MIN_VIDEOS:
        return ""
    rows.sort(key=lambda r: (r["skip_rate"], r["line"]))

    def shown(items: list[dict[str, Any]]) -> str:
        return "\n".join(
            f'- {r["skip_rate"]} of 100 left: "{re.sub(chr(34), chr(39), r["line"])}"'
            for r in items
        )

    return (
        f"HOW HIS OWN OPENINGS DID ON INSTAGRAM ({len(rows)} videos, small audiences, so a "
        "direction and not proof). The number is how many of every 100 viewers left in the "
        "first 3 seconds; lower is better. Learn the SHAPE that kept people. Never reuse "
        "these words, examples or situations.\n"
        "Kept the most people:\n" + shown(rows[:SHOWN])
        + "\nLost the most people:\n" + shown(rows[-SHOWN:][::-1])
    )
