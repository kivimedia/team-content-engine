"""How each posted video is doing, per platform, read from the platforms themselves.

15-Dec QC call (Ziv): "views/stats per platform (YouTube, Instagram, Facebook page,
LinkedIn) ... we want to know what works." Until now only Instagram had numbers on a
Library card, from KM BOT's weekly view report (hooks.opening_readback).

What is read, and how:
- YouTube: the public Data API (videos.list, part=statistics) with TCE's own YouTube key,
  the one the trending studio already uses. Views, likes, comments. Up to 50 videos in a
  single request; no sign-in needed for a public video.
- Facebook: one Graph GET per video with the page token the Facebook skill already holds,
  run inside the skill's own folder exactly the way post_status asks whether a post went
  out. Views from the video's own insights when Facebook gives them, and reactions,
  comments and shares from the post.
- Instagram: stays on KM BOT's report (opening_readback); nothing new is asked here.
- LinkedIn: kmboards holds the LinkedIn connection and TCE has no way to read a post's
  numbers, so a LinkedIn post says so in plain words.

Only GETs. Nothing is posted, changed or deleted on any platform. Each post is read at
most every READ_EVERY; the Library starts a read in the background and shows what was
read last, so a slow platform never holds the page.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tce.settings import settings

READ_EVERY = timedelta(hours=6)
# A YouTube read takes one request for up to 50 videos; a Facebook read is one node run
# per video, so only a few are read per Library visit.
FACEBOOK_AT_ONCE = 4
YT_BATCH = 50
READ_PLATFORMS = ("youtube", "facebook")
_running: set[str] = set()
_tasks: set[asyncio.Task] = set()
_YT_ID = re.compile(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{11})")
_FB_ID = re.compile(r"facebook\.com/(?:reel/|[^/?#]+/videos/|watch/?\?v=)?([0-9]{5,30})(?:[/?#]|$)")


def _now() -> datetime:
    return datetime.now(UTC)


def _path(ws: Any) -> Path:
    return Path(settings.evidence_upload_dir) / "post_stats" / f"{ws}.json"


def cached(ws: Any) -> dict[str, dict[str, Any]]:
    """Publication id -> the newest numbers read for it. Empty when nothing was read."""
    try:
        data = json.loads(_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(ws: Any, data: dict[str, dict[str, Any]]) -> None:
    path = _path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _count(value: Any) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def native_id(platform: str, external_id: str | None, url: str | None) -> str | None:
    """The platform's own id of the post, or None (a Hootsuite booking keeps none)."""
    ext = str(external_id or "").strip()
    if ext.startswith("hootsuite:"):
        ext = ""
    if platform == "youtube":
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", ext):
            return ext
        m = _YT_ID.search(url or "")
        return m.group(1) if m else None
    if platform == "facebook":
        if re.fullmatch(r"[0-9_]{5,80}", ext):
            return ext
        # 17-Dec: a reel booked through Hootsuite keeps a booking id; its link has the video id.
        m = _FB_ID.search(url or "")
        return m.group(1) if m else None
    return None


def due(pubs: list[Any], stored: dict[str, dict[str, Any]], now: datetime | None = None) -> list[Any]:
    """The posted YouTube and Facebook posts whose numbers are missing or older than READ_EVERY."""
    now = now or _now()
    out = []
    for pub in pubs:
        if pub.status != "posted" or pub.platform not in READ_PLATFORMS:
            continue
        if not native_id(pub.platform, pub.external_id, pub.url):
            continue
        last = (stored.get(str(pub.id)) or {}).get("tried_at")
        try:
            if last and now - datetime.fromisoformat(last) < READ_EVERY:
                continue
        except ValueError:
            pass
        out.append(pub)
    return out


async def youtube_numbers(video_ids: list[str]) -> dict[str, dict[str, int | None]]:
    """Views, likes and comments per public YouTube video. Empty when YouTube cannot be asked."""
    import httpx

    from tce.hooks import trending

    key = trending.youtube_key()
    if not key or not video_ids:
        return {}
    out: dict[str, dict[str, int | None]] = {}
    async with httpx.AsyncClient(timeout=15) as client:
        for i in range(0, len(video_ids), YT_BATCH):
            batch = video_ids[i:i + YT_BATCH]
            resp = await client.get(
                f"{trending.YT_BASE}/videos",
                params={"part": "statistics", "id": ",".join(batch), "key": key},
            )
            resp.raise_for_status()
            for item in resp.json().get("items", []):
                s = item.get("statistics") or {}
                out[item.get("id")] = {
                    "views": _count(s.get("viewCount")),
                    "likes": _count(s.get("likeCount")),
                    "comments": _count(s.get("commentCount")),
                }
    return out


# Runs with `node -e` inside the Facebook skill's folder: argv is [node, post id]. Prints one
# JSON line. Reads only: the page token the skill already uses, then Graph GETs.
FB_STATS_JS = r"""
require('dotenv/config');
(async () => {
  const id = process.argv[1];
  const creds = await require('./dist/lib/cred-resolver').resolveFbCredentials(null);
  const v = process.env.META_GRAPH_API_VERSION || 'v24.0';
  const get = async (path) => {
    const r = await fetch(`https://graph.facebook.com/${v}/${path}&access_token=${encodeURIComponent(creds.accessToken)}`);
    const j = await r.json().catch(() => ({}));
    return j.error ? null : j;
  };
  const out = {};
  // 17-Dec check on the server: the page token has no read_insights, so video_insights is
  // refused (#200); the video's own views field reads. Reactions and shares sit on its post.
  const video = await get(`${encodeURIComponent(id)}?fields=views,post_id,likes.summary(total_count).limit(0),comments.summary(total_count).limit(0)`);
  const total = (o, k) => o && o[k] && o[k].summary ? o[k].summary.total_count : undefined;
  if (video) {
    out.views = video.views;
    out.likes = total(video, 'likes');
    out.comments = total(video, 'comments');
  }
  if (out.views === undefined) {
    const views = await get(`${encodeURIComponent(id)}/video_insights?metric=total_video_views`);
    const row = views && (views.data || []).find((m) => m.name === 'total_video_views');
    if (row && row.values && row.values.length) out.views = row.values[row.values.length - 1].value;
  }
  const postId = video && video.post_id && creds.pageId ? `${creds.pageId}_${video.post_id}` : (video ? null : id);
  const post = postId && await get(`${encodeURIComponent(postId)}?fields=reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0),shares`);
  if (post) {
    out.likes = total(post, 'reactions') ?? out.likes;
    out.comments = total(post, 'comments') ?? out.comments;
    out.shares = post.shares ? post.shares.count : 0;
  }
  process.stdout.write(JSON.stringify(out) + '\n');
})().catch((e) => { process.stdout.write(JSON.stringify({ error: String(e.message || e).slice(0, 200) }) + '\n'); });
"""


async def facebook_numbers(post_id: str, *, timeout: float = 25) -> dict[str, int | None] | None:
    """Views, reactions, comments and shares of one Facebook post. None when it could not be asked."""
    from tce.production.publishing import SKILLS

    cwd = Path(settings.production_skills_dir) / SKILLS["facebook"]
    if not (cwd / "dist" / "lib" / "cred-resolver.js").is_file():
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "node", "-e", FB_STATS_JS, post_id, cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return None
    return read_facebook(out.decode(errors="replace"))


def read_facebook(stdout: str) -> dict[str, int | None] | None:
    """The numbers in the node run's one JSON line, or None when it gave none."""
    for line in reversed((stdout or "").splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("error"):
            return None
        numbers = {k: _count(data.get(k)) for k in ("views", "likes", "comments", "shares")}
        return numbers if any(v is not None for v in numbers.values()) else None
    return None


async def refresh(ws: Any, pubs: list[Any], *, now: datetime | None = None,
                  youtube=youtube_numbers, facebook=facebook_numbers) -> int:
    """Read the numbers of every due post and keep them. Returns how many were read."""
    key = str(ws)
    if key in _running:
        return 0
    _running.add(key)
    try:
        now = now or _now()
        stored = cached(ws)
        todo = due(pubs, stored, now)
        if not todo:
            return 0
        stamp = now.isoformat(timespec="seconds")
        read = 0
        yt = [p for p in todo if p.platform == "youtube"]
        if yt:
            ids = {str(p.id): native_id("youtube", p.external_id, p.url) for p in yt}
            try:
                got = await youtube(sorted(set(ids.values())))
            except Exception:  # noqa: BLE001 - a refusal or no network is "not read", never a crash
                got = None
            for pub in yt:
                entry = stored.setdefault(str(pub.id), {"platform": "youtube"})
                entry["tried_at"] = stamp
                numbers = (got or {}).get(ids[str(pub.id)])
                if numbers:
                    entry.update(numbers=numbers, read_at=stamp)
                    read += 1
        for pub in [p for p in todo if p.platform == "facebook"][:FACEBOOK_AT_ONCE]:
            entry = stored.setdefault(str(pub.id), {"platform": "facebook"})
            entry["tried_at"] = stamp
            try:
                numbers = await facebook(native_id("facebook", pub.external_id, pub.url))
            except Exception:  # noqa: BLE001
                numbers = None
            if numbers:
                entry.update(numbers=numbers, read_at=stamp)
                read += 1
        _save(ws, stored)
        return read
    finally:
        _running.discard(key)


def for_card(stored: dict[str, dict[str, Any]], pub_id: Any) -> dict[str, Any] | None:
    """What a Library card shows for one post: its numbers and the day they were read."""
    entry = stored.get(str(pub_id)) or {}
    if not entry.get("numbers") or not entry.get("read_at"):
        return None
    return {**entry["numbers"], "read_on": entry["read_at"][:10]}


def start_refresh(ws: uuid.UUID, pubs: list[Any]) -> None:
    """Read due numbers in the background; the page shows what was read last meanwhile."""
    if not due(pubs, cached(ws)):
        return
    snapshot = [_Pub(p) for p in pubs]
    try:
        task = asyncio.get_running_loop().create_task(refresh(ws, snapshot))
    except RuntimeError:
        return
    # The loop keeps only a weak reference to a task; hold it until it ends.
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


class _Pub:
    """The few fields a read needs, copied so the task never touches a closed session."""

    __slots__ = ("id", "platform", "status", "external_id", "url")

    def __init__(self, pub: Any) -> None:
        self.id, self.platform, self.status = pub.id, pub.platform, pub.status
        self.external_id, self.url = pub.external_id, pub.url
