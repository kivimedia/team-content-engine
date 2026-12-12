"""Source receipts, native platform metrics and research context for the creator's studio."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from tce.db.workspace_filter import owner_workspace_ids, workspace_language
from tce.editorial import lane_profile, voice_retrieval
from tce.editorial.common import open_session
from tce.hooks import library
from tce.models.editorial import RecordingUpload
from tce.models.workspace_context import WorkspaceTrendFocus

PLATFORMS = {
    "youtube": {"stayed_to_watch", "average_percentage_viewed", "views", "shares"},
    "instagram": {"skip_rate", "average_watch_seconds", "shares", "saves", "views"},
    "tiktok": {"completion_rate", "average_watch_seconds", "views", "shares", "saves"},
    "facebook": {"three_second_views", "average_watch_seconds", "views", "shares"},
    "linkedin": {"average_watch_seconds", "views", "shares"},
}
RATES = {"stayed_to_watch", "completion_rate", "skip_rate", "average_percentage_viewed"}
PER_THOUSAND = {"qualified_inquiries", "bookings", "shares", "saves", "three_second_views"}
for _available in PLATFORMS.values():
    _available.update({"qualified_inquiries", "bookings", "creator_minutes"})
COMPARABLE = RATES | PER_THOUSAND | {"average_watch_seconds", "creator_minutes"}
_DOMAINS = {
    "youtube": ("youtube.com", "youtu.be"),
    "instagram": ("instagram.com",),
    "tiktok": ("tiktok.com",),
    "facebook": ("facebook.com", "fb.watch"),
    "linkedin": ("linkedin.com",),
}
# Dated editorial leads. The observations are limited to what each linked report measured.
_LEADS = (
    dict(
        id="tiktok-whimsy-2026",
        kind="trend",
        platform="tiktok",
        region="US",
        observed_on="2026-11-17",
        expires_on="2026-12-25",
        title="Whimsy Christmas decorating",
        tags=["florist", "flower", "balloon", "decor", "event"],
        observation="TikTok named playful handmade decorations a seasonal aesthetic and highlighted searches for hydrangea Christmas trees.",
        url="https://newsroom.tiktok.com/holidays-happen-on-tiktok-your-guide-to-the-2026-season",
    ),
    dict(
        id="youtube-serial-2026",
        kind="trend",
        platform="youtube",
        region="APAC",
        observed_on="2026-10-27",
        expires_on="2026-12-15",
        title="A story told across short episodes",
        tags=["story", "storytelling", "theatre", "performer", "creative"],
        observation="YouTube documented serialized vertical microdramas and creator examples from Japan and India. Audience figures describe the genre, not this channel.",
        url="https://blog.youtube/culture-and-trends/the-evolution-of-web-series-on-youtube-microdramas/",
    ),
    dict(
        id="youtube-maker-2026",
        kind="evergreen",
        platform="youtube",
        region="Global",
        observed_on="2026-10-31",
        expires_on=None,
        title="Hands and natural sound in a process video",
        tags=["craft", "balloon", "florist", "flower", "maker"],
        observation="YouTube profiled confectioners using natural process sound and close-up craft tutorials. This is a reusable reference.",
        url="https://blog.youtube/culture-and-trends/youtube-candy-makers-halloween-yoodle/",
    ),
)


def _day() -> date:
    return datetime.now(UTC).date()


def _fail(message: str, status: int = 400) -> None:
    raise library.HookError("studio_research", message, status=status)


def clean_url(value: str, platform: str | None = None) -> str:
    """Store public references only. Never fetch, embed or retain incoming query secrets."""
    try:
        parts = urlsplit(value.strip())
        host = (parts.hostname or "").lower().rstrip(".")
        if (
            parts.scheme != "https"
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
        ):
            raise ValueError
        if (
            "." not in host
            or host.endswith((".local", ".internal", ".localhost"))
            or not re.fullmatch(r"[a-z0-9.-]+", host)
        ):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError
    except ValueError:
        _fail("Enter a public HTTPS source link.")
    if platform and not any(host == d or host.endswith("." + d) for d in _DOMAINS[platform]):
        _fail("Use the public post URL from the platform you selected.")
    path = parts.path.rstrip("/")
    if host in ("youtu.be", "www.youtu.be") or (
        host in ("youtube.com", "www.youtube.com", "m.youtube.com") and path == "/watch"
    ):
        vid = (
            path.strip("/")
            if host.endswith("youtu.be")
            else parse_qs(parts.query).get("v", [""])[0]
        )
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            _fail("Enter a complete YouTube video link.")
        return "https://youtu.be/" + vid
    youtubepath = re.fullmatch(r"/(?:shorts|live)/([A-Za-z0-9_-]{11})", path)
    if host in ("www.youtube.com", "youtube.com", "m.youtube.com") and youtubepath:
        return "https://youtu.be/" + youtubepath[1]
    if platform:
        shapes = {
            "youtube": r"/(?:shorts|live)/[\w-]{11}",
            "instagram": r"/(?:p|reel|reels)/[\w-]+",
            "tiktok": r"/@[\w.-]+/video/\d+",
            "facebook": r"/(?:\d+(?:_\d+)?|reel/\d+|[^/]+/(?:posts|videos)/[^/]+|share/[rv]/[^/]+)",
            "linkedin": r"/(?:posts/[^/]+|feed/update/urn:li:[\w:-]+)",
        }
        if not re.fullmatch(shapes[platform], path):
            _fail("Use the full URL of the individual post.")
        host = _DOMAINS[platform][0]
        if platform == "instagram":
            path = path.replace("/reels/", "/reel/", 1)
    return urlunsplit(("https", host, path, "", ""))


def stored(ws: uuid.UUID) -> dict:
    return library.read_store(ws).get("studio_research") or {}


def profile(ws: uuid.UUID) -> dict:
    cfg = lane_profile.profile_for(ws)
    language = workspace_language(ws)
    if cfg:
        return {
            "language": language,
            "profile": cfg.name,
            "pillars": [p.label for p in cfg.lanes],
            "audience": cfg.audience_label or "",
            "queries": list(cfg.research_seeds[:6]),
        }
    if ws in owner_workspace_ids():
        from tce.editorial.lineup import LANE_LABELS

        return {
            "language": language,
            "profile": "owner",
            "pillars": [LANE_LABELS[k] for k in ("build", "coaching", "ai_news")],
            "audience": "Coaches and event-business owners",
            "queries": [],
        }
    return {"language": language, "profile": None, "pillars": [], "audience": "", "queries": []}


def signals(ws: uuid.UUID) -> list[dict]:
    shelf = library.read_store(ws)
    data = shelf.get("studio_research") or {}
    p = profile(ws)
    context = " ".join([p["profile"] or "", p["audience"], *p["pillars"], *p["queries"]]).casefold()
    entries = [
        dict(s, origin="platform report", fits=any(t in context for t in s["tags"])) for s in _LEADS
    ]
    entries.extend(dict(s, fits=True) for s in data.get("signals", {}).values())
    feed = shelf.get("trending") or {}
    observed = str(feed.get("at") or "")[:10]
    if observed:
        try:
            expires = (date.fromisoformat(observed) + timedelta(days=7)).isoformat()
        except ValueError:
            expires = observed
        for v in feed.get("videos") or []:
            if not re.fullmatch(r"[\w-]{11}", str(v.get("video_id") or "")):
                continue
            entries.append(
                dict(
                    id="yt-" + v["video_id"],
                    title=v["title"],
                    kind="trend",
                    platform="youtube",
                    region=feed.get("region") or "Unspecified",
                    observed_on=observed,
                    expires_on=expires,
                    url="https://youtu.be/" + v["video_id"],
                    fits=True,
                    origin="YouTube Data API",
                    observation=f"{int(v.get('views') or 0):,} total views across markets when observed. Lifetime average {v.get('views_per_hour', 0)} views/hour.",
                )
            )
    # Weekly discovery runs outside the API. Keep manual search IDs and any
    # selected sources valid even when both paths found the same public video.
    from tce.hooks import discovery
    entries.extend(discovery.signals(ws))
    today = _day().isoformat()
    for s in entries:
        s["expired"] = bool(s.get("expires_on") and s["expires_on"] < today)
    return sorted(
        entries, key=lambda s: (not s["expired"], s["fits"], s["observed_on"]), reverse=True
    )


def selected_signals(ws: uuid.UUID, source_ids: list[str] | None) -> list[dict]:
    ids = list(dict.fromkeys(source_ids or []))
    if len(ids) > 10:
        _fail("Use up to ten sources on one video.")
    available = {s["id"]: s for s in signals(ws)}
    if any(i not in available or available[i]["expired"] for i in ids):
        _fail(
            "A selected source has expired or is unavailable in this workspace. Refresh the reference.",
            409,
        )
    return [available[i] for i in ids]


async def import_signal(ws: uuid.UUID, item: dict) -> dict:
    url = clean_url(item["url"])
    observed = date.fromisoformat(str(item["observed_on"]))
    limit = date.fromisoformat(str(item["expires_on"])) if item.get("expires_on") else None
    if observed > _day() or (limit and limit < observed) or (item["kind"] == "trend" and not limit):
        _fail("A current signal needs an observation date and an expiry on or after that date.")
    if not item["title"].strip() or not item["observation"].strip() or not item["region"].strip():
        _fail("Add the source title, what you observed and the market where you saw it.")
    key = (
        "source-"
        + hashlib.sha256(
            f"{url}|{observed}|{item['kind']}|{item['region'].strip().lower()}|{item['title'].strip().lower()}".encode()
        ).hexdigest()[:20]
    )
    record = {
        "id": key,
        "origin": "creator reference",
        "url": url,
        "title": item["title"].strip(),
        "observation": item["observation"].strip(),
        "platform": item["platform"],
        "region": item["region"].strip(),
        "kind": item["kind"],
        "observed_on": str(observed),
        "expires_on": str(limit) if limit else None,
    }
    async with library._LOCK:
        data = library.read_store(ws)
        data.setdefault("studio_research", {}).setdefault("signals", {})[key] = record
        library.write_store(ws, data)
    return record


def measure(row: dict) -> float:
    if row["metric"] in PER_THOUSAND:
        return 1000 * row["value"] / row["exposures"]
    return row["value"]


def compare(outcomes: list[dict], *, limit: int | None = 40) -> list[dict]:
    """Compare matched same-age observations; one pair of posts is an observation, never causal proof."""
    grouped: dict[tuple, list[dict]] = {}
    for row in outcomes:
        if (
            (not row.get("exposures") and row["metric"] != "creator_minutes")
            or row["metric"] not in COMPARABLE
            or not row.get("candidate_id")
        ):
            continue
        age = (
            date.fromisoformat(row["observed_on"]) - date.fromisoformat(row["published_on"])
        ).days
        key = (row["candidate_id"], row["platform"], row["metric"], age, row["organic"])
        grouped.setdefault(key, []).append(row)
    results = []
    for group in grouped.values():
        for a, b in combinations(group, 2):
            if (
                a["render_ref"] == b["render_ref"]
                or a["hook_id"] == b["hook_id"]
                or a["post_url"] == b["post_url"]
            ):
                continue
            a, b = sorted((a, b), key=lambda r: (r["observed_on"], r["post_url"]))
            difference = round(measure(b) - measure(a), 4)
            lower = b["metric"] in {"skip_rate", "creator_minutes"}
            winner = (b if (difference > 0) != lower else a)["hook_id"] if difference else None
            results.append(
                {
                    "first": a,
                    "second": b,
                    "metric": b["metric"],
                    "difference": difference,
                    "winner": winner,
                    "unit": "per 1,000 views" if b["metric"] in PER_THOUSAND else
                    "minutes" if b["metric"] == "creator_minutes" else
                    "seconds" if b["metric"] == "average_watch_seconds"
                    else "percentage points",
                    "next_experiment": "Try these openings again on the next comparable video and keep the body and measurement window the same.",
                }
            )
    results.sort(key=lambda c: c["second"]["observed_on"])
    return results[-limit:] if limit else results


async def search_context(sm: Any, ws: uuid.UUID) -> dict:
    ctx = profile(ws)
    if sm is not None:
        async with open_session(sm) as session:
            try:
                override = (
                    await session.execute(
                        select(WorkspaceTrendFocus.queries).where(
                            WorkspaceTrendFocus.workspace_id == ws
                        )
                    )
                ).scalar_one_or_none() or {}
                raw = [
                    q.strip()
                    for k in ("youtube_queries", "topical_queries", "source_queries")
                    for q in override.get(k, [])
                    if isinstance(q, str) and q.strip()
                ]
                region = str(override.get("region") or "").strip().upper()
                if raw:
                    ctx["queries"] = list(dict.fromkeys(raw))[:6]
                if re.fullmatch("[A-Z]{2}", region):
                    ctx["region"] = region
            except (SQLAlchemyError, OSError):
                await session.rollback()
    if not ctx["queries"] and ctx["profile"] != "owner":
        ctx["queries"] = [
            a["title"]
            for a in signals(ws)
            if a["origin"] == "creator reference" and not a["expired"]
        ][:6] or ctx["pillars"][:6]
    return ctx


async def creator_context(sm: Any, ws: uuid.UUID, title: str, topics: list[str]) -> dict:
    p = profile(ws)
    observed = list(stored(ws).get("outcomes", {}).values())
    comparisons = []
    for pair in compare(observed)[-4:]:
        comparisons.append(
            {
                "platform": pair["first"]["platform"],
                "metric": pair["metric"],
                "unit": pair["unit"],
                "difference": pair["difference"],
                "first": {
                    k: pair["first"][k] for k in ("hook_id", "value", "exposures", "observed_on")
                },
                "second": {
                    k: pair["second"][k] for k in ("hook_id", "value", "exposures", "observed_on")
                },
            }
        )
    ctx = {**p, "voice": "", "voice_meta": {}, "recordings": [], "comparisons": comparisons}
    if sm is None:
        return ctx
    async with open_session(sm) as session:
        try:
            focus = (
                await session.execute(
                    select(WorkspaceTrendFocus.queries).where(
                        WorkspaceTrendFocus.workspace_id == ws
                    )
                )
            ).scalar_one_or_none() or {}
            terms = [
                q.strip()
                for k in ("topical_queries", "source_queries")
                for q in focus.get(k, [])
                if isinstance(q, str) and q.strip()
            ]
            if terms:
                ctx["queries"] = list(dict.fromkeys(terms))[:6]
        except SQLAlchemyError:
            await session.rollback()
        ctx["voice"], ctx["voice_meta"] = await voice_retrieval.block_for_idea(
            session, ws, title=title, lesson=" ".join(topics[:3])
        )
        # Existing retrieval uses owner-specific display copy; use the workspace's own samples and language.
        ctx["voice"] = ctx["voice"].replace("HOW ZIV TALKS", "HOW THIS CREATOR TALKS")
        try:
            rows = (
                await session.execute(
                    select(RecordingUpload.id, RecordingUpload.transcript)
                    .where(
                        RecordingUpload.workspace_id == ws,
                        RecordingUpload.transcript.is_not(None),
                        RecordingUpload.source.is_distinct_from("agent_talk"),
                    )
                    .order_by(RecordingUpload.created_at.desc())
                    .limit(4)
                )
            ).all()
            for row in rows:
                excerpt = " ".join(
                    str(w.get("text") or "")
                    for w in (row.transcript or [])
                    if isinstance(w, dict) and not w.get("sound")
                ).strip()[:420]
                if excerpt:
                    ctx["recordings"].append({"id": str(row.id), "excerpt": excerpt})
        except SQLAlchemyError:
            await session.rollback()
    return ctx
