"""Count first publications and platform outcomes for the owner's recording formats."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from statistics import fmean
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial.common import week_bounds, week_source_window
from tce.editorial import news_rules
from tce.hooks import library, studio_research
from tce.models.editorial import (
    PublicationReceipt,
    RecordingUpload,
    TopicCandidate,
    VideoPublication,
)

_FORMATS = ("short", "medium", "regular", "unassigned")
_BUSINESS = ("qualified_conversations", "strategy_sessions_booked")
# Native metrics are only comparable at the same age and with the same paid status.
_Metric = tuple[str, int | None, bool | None]


@dataclass
class _Post:
    candidate: str
    platform: str
    at: datetime
    url: str | None
    metrics: dict[_Metric, float] = field(default_factory=dict)


def _url(url: str | None, platform: str) -> str | None:
    if url and platform in studio_research.PLATFORMS:
        try:
            return studio_research.clean_url(url, platform)
        except library.HookError:
            pass
    return None


async def _posts(db: AsyncSession, ws: UUID, end: datetime, now: datetime) -> list[_Post]:
    """Combine manual receipts with confirmed video posts, including reconciled LinkedIn."""
    vp, up, c, r = VideoPublication, RecordingUpload, TopicCandidate, PublicationReceipt
    # Match the exclusions in the owner's news mix. Avoid reading transcripts or full edits.
    scope = (
        c.workspace_id == ws,
        c.origin != "technical_validation",
        ~func.lower(c.title).startswith("technical validation"),
    )
    fields = (c.id.label("candidate"), c.gates["_technical_validation"].label("validation"))
    video = (
        select(
            *fields,
            vp.platform,
            vp.external_id,
            vp.url,
            vp.posted_at.label("at"),
            vp.scheduled_for,
        )
        .select_from(vp)
        .join(up, vp.upload_id == up.id)
        .join(c, c.id == func.coalesce(vp.candidate_id, up.candidate_id))
        .where(
            *scope,
            vp.workspace_id == ws,
            up.workspace_id == ws,
            vp.status == "posted",
            vp.posted_at < end,
            vp.posted_at <= now,
        )
    )
    receipts = (
        select(
            *fields,
            r.platform,
            r.external_post_id.label("external_id"),
            r.url,
            r.published_at.label("at"),
            r.outcome,
        )
        .select_from(r)
        .join(c, c.id == r.candidate_id)
        .where(*scope, r.workspace_id == ws, r.published_at < end, r.published_at <= now)
    )
    posts: list[_Post] = []
    by_id: dict[tuple[str, str], _Post] = {}
    by_url: dict[tuple[str, str], _Post] = {}
    for query in (video, receipts):
        for row in (await db.execute(query)).mappings():
            if row["validation"]:
                continue
            # library.settle_due_schedules may guess success if it cannot ask the scheduler.
            if row.get("scheduled_for") == row["at"] and not row["url"]:
                continue
            candidate, platform = str(row["candidate"]), row["platform"]
            external, url = row["external_id"], _url(row["url"], platform)
            post = by_id.get((platform, external)) if external else None
            if post is None and url:
                post = by_url.get((platform, url))
            if post is None:
                post = _Post(candidate, platform, row["at"], url)
                posts.append(post)
            elif post.candidate != candidate:
                continue  # Never credit a different idea's outcomes to this post.
            post.at = min(post.at, row["at"])
            if external:
                by_id[platform, external] = post
            if url:
                post.url = url
                by_url[platform, url] = post
            for name in _BUSINESS:
                value = (row.get("outcome") or {}).get(name)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    post.metrics[name, None, None] = value
    return posts


def _attach_observations(ws: UUID, posts: list[_Post], today: date) -> None:
    """An observation alone cannot establish that a video went out."""
    linked = {(p.platform, p.url): p for p in posts if p.url}
    if not linked:
        return
    for row in (studio_research.stored(ws).get("outcomes") or {}).values():
        platform, metric = row.get("platform"), row.get("metric")
        if metric not in studio_research.PLATFORMS.get(platform, ()):
            continue
        post = linked.get((platform, _url(row.get("post_url"), platform)))
        if post is None or row.get("candidate_id") != post.candidate:
            continue
        try:
            published = date.fromisoformat(row["published_on"])
            observed = date.fromisoformat(row["observed_on"])
        except (KeyError, TypeError, ValueError):
            continue
        if published != post.at.date() or not published <= observed <= today:
            continue
        value, organic = row.get("value"), row.get("organic")
        if (
            not isinstance(organic, bool)
            or not isinstance(value, (int, float))
            or isinstance(value, bool)
        ):
            continue
        if math.isfinite(value) and value >= 0:
            post.metrics[metric, (observed - published).days, organic] = value


def _platform(platform: str, posts: list[_Post]) -> dict[str, Any]:
    groups: dict[_Metric, list[float]] = defaultdict(list)
    for post in posts:
        for key, value in post.metrics.items():
            groups[key].append(value)
    return {
        "platform": platform,
        "posts": len(posts),
        "metrics": [
            {
                "metric": metric,
                "mean": round(fmean(values), 2),
                "samples": len(values),
                "age_days": age,
                "organic": organic,
            }
            for (metric, age, organic), values in sorted(groups.items())
        ],
    }


async def format_outcomes(
    db: AsyncSession,
    ws: UUID,
    week: date,
    assignments: Mapping[str, str],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Count each candidate in its first published week and each post in its own week.

    Pass candidate IDs mapped to saved formats across weeks. Without an assignment,
    an original remains unassigned. Never infer its format from its current duration.
    """
    if not news_rules.owner_policy(ws):
        return {"enabled": False}
    now = now or datetime.now(UTC)
    if now.tzinfo is not None:
        now = now.astimezone(UTC).replace(tzinfo=None)
    monday, following = week_bounds(week)
    start, end = week_source_window(week)
    posts = await _posts(db, ws, end, now)
    prior = {p.candidate for p in posts if p.at < start}
    current = [p for p in posts if p.at >= start]
    _attach_observations(ws, current, now.date())
    grouped: dict[str, dict[str, list[_Post]]] = {key: defaultdict(list) for key in _FORMATS}
    for post in current:
        key = assignments.get(post.candidate, "unassigned")
        grouped[key if key in grouped else "unassigned"][post.platform].append(post)
    formats: dict[str, dict[str, Any]] = {}
    for key, platforms in grouped.items():
        candidates = {p.candidate for rows in platforms.values() for p in rows}
        formats[key] = {
            "published_originals": len(candidates - prior),
            "platform_posts": sum(map(len, platforms.values())),
            "platforms": [_platform(name, rows) for name, rows in sorted(platforms.items())],
        }
    return {
        "week_start": monday.date().isoformat(),
        "week_end": following.date().isoformat(),
        "published_originals": sum(row["published_originals"] for row in formats.values()),
        "platform_posts": len(current),
        "formats": formats,
    }
