"""Read only observations already collected for the owner's exact published video.

The integration never starts a network request or reads the text of audience comments.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from tce.db.workspace_filter import owner_workspace_ids
from tce.settings import settings

_VIEW_ROOT = Path.home() / ".local" / "state" / "kmbot-video-views"


def _read(path: Path) -> dict:
    try:
        if path.stat().st_size > 5_000_000:
            return {}
        data = json.loads(path.read_text(encoding="utf8"))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _items(data: dict, field: str):
    rows = data.get(field)
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _record(post: dict, views, observed, source: str, today: date) -> None:
    if type(views) is not int or views < 0 or not isinstance(observed, str):
        return
    try:
        day = date.fromisoformat(observed[:10])
        published = date.fromisoformat(post["published_on"])
    except (ValueError, TypeError, KeyError):
        return
    if published <= day <= today and str(day) > post.get("observed_on", ""):
        post.update(views=views, observed_on=str(day), reading_source=source)


def prefill(ws, posts: list[dict], today: date) -> None:
    """Enrich existing version-bound rows. Unlinked and cross-workspace rows are ineligible."""
    if (
        not posts
        or ws not in owner_workspace_ids()
        or str(ws) != str(settings.editor_default_workspace_id)
    ):
        return
    ids = {"youtube": ("yt", "id"), "instagram": ("ig", "code"), "facebook": ("fb", "id")}
    index = {str(r.get("upload")): r for r in _items(_read(_VIEW_ROOT / "registry.json"), "videos")}
    root = settings.production_backdrop_dir
    trial = _read(Path(root) / str(ws) / "trial-views.json").get("readings") if root else {}
    trial = trial if isinstance(trial, dict) else {}
    snapshots = []
    for path in sorted((_VIEW_ROOT / "snapshots").glob("????-??-??.json"), reverse=True)[:8]:
        snapshot = _read(path)
        if snapshot.get("date") != path.stem:
            continue
        values = {
            r.get("key"): r for r in _items(snapshot, "videos") if isinstance(r.get("key"), str)
        }
        snapshots.append((path.stem, values))
    for post in posts:
        platform, uid = post["platform"], post["upload_id"]
        if not post.get("render_ref") or platform not in ids or uid not in index:
            continue
        slot, field = ids[platform]
        external = index[uid].get(slot)
        if not isinstance(external, dict) or not external.get(field):
            continue
        if post["post_url"].rstrip("/").split("/")[-1] != str(external[field]):
            continue
        by_post = trial.get(uid)
        reading = by_post.get(platform) if isinstance(by_post, dict) else None
        if isinstance(reading, dict):
            _record(post, reading.get("views"), reading.get("at"), "TCE trial", today)
        key = index[uid].get("key")
        if isinstance(key, str) and key:
            for observed, values in snapshots:
                _record(post, values.get(key, {}).get(slot), observed, "Owner video views", today)
