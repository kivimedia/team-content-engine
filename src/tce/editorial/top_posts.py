"""The three published videos doing best, for the card at the top of the Library.

17-Dec (Angel): "in the tce/library, create a stats of the 3 posts with the most engagement
and views as the top most card, and it should refresh whenever that top 3 changes."

What counts, per video, summed over its platforms:
- views: YouTube's and Facebook's own view counts (production.post_stats), plus the people
  Instagram says it reached (hooks.opening_readback; Instagram gives reach, not views);
- engagement: likes (Facebook reactions), comments and shares.
A video ranks by views + engagement (each like, comment or share counts as one more view),
then by engagement alone, then by its title so the order never flickers on a tie.

Only numbers TCE already read are shown; like the Library, a visit starts the background read
(production.post_stats) of posts whose numbers are older than its six hours. An archived
video, or one with no numbers yet, is left out. `key` names the three in order, so the page
can tell when the top 3 changed and draw the card again.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

TOP = 3
ENGAGEMENT = ("likes", "comments", "shares")


def _n(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def video_totals(
    platforms: list[str], stats: dict[str, dict[str, Any]], instagram: dict[str, Any] | None
) -> dict[str, Any] | None:
    """One video's views and engagement over its posts, or None when nothing was read.

    `platforms` lists its posted platforms; `stats` maps a platform to the numbers
    post_stats read for that post; `instagram` is its opening_readback row, if any.
    """
    views = engagement = 0
    parts = dict.fromkeys(ENGAGEMENT, 0)
    shown: list[str] = []
    read_on: list[str] = []
    for platform in platforms:
        numbers = stats.get(platform)
        if not numbers:
            continue
        views += _n(numbers.get("views"))
        for k in ENGAGEMENT:
            parts[k] += _n(numbers.get(k))
        shown.append(platform)
        if numbers.get("read_on"):
            read_on.append(str(numbers["read_on"]))
    if "instagram" in platforms and instagram and instagram.get("reach") is not None:
        views += _n(instagram.get("reach"))
        shown.append("instagram")
        if instagram.get("observed_on"):
            read_on.append(str(instagram["observed_on"]))
    if not shown:
        return None
    engagement = sum(parts.values())
    return {
        "views": views,
        "engagement": engagement,
        **parts,
        "platforms": shown,
        "read_on": max(read_on) if read_on else None,
    }


def rank(rows: list[dict[str, Any]], top: int = TOP) -> dict[str, Any]:
    """The `top` best rows (each from video_totals plus upload_id and title), and their key."""
    best = sorted(
        rows,
        key=lambda r: (-(r["views"] + r["engagement"]), -r["engagement"], r["title"], r["upload_id"]),
    )[:top]
    for place, row in enumerate(best, start=1):
        row["place"] = place
    dates = [r["read_on"] for r in best if r.get("read_on")]
    return {"posts": best, "key": ",".join(r["upload_id"] for r in best), "read_on": max(dates) if dates else None}


async def top_posts(db: AsyncSession, ws: uuid.UUID) -> dict[str, Any]:
    """The three published videos with the most views and engagement in this workspace."""
    from tce.editorial.library import technical_candidate_ids
    from tce.hooks import opening_readback
    from tce.models.editorial import RecordingUpload, TopicCandidate, VideoPublication
    from tce.production import post_stats

    rows = await db.execute(
        select(VideoPublication)
        .join(RecordingUpload, RecordingUpload.id == VideoPublication.upload_id)
        .where(
            VideoPublication.workspace_id == ws,
            VideoPublication.status == "posted",
            RecordingUpload.workspace_id == ws,
            RecordingUpload.archived_at.is_(None),
            RecordingUpload.candidate_id.notin_(technical_candidate_ids(ws)),
        )
    )
    pubs = list(rows.scalars().all())
    stats_read = post_stats.cached(ws)
    # Numbers older than post_stats.READ_EVERY are read again in the background, so the
    # card the page keeps checking moves when a platform's numbers do.
    post_stats.start_refresh(ws, pubs)
    by_upload: dict[uuid.UUID, dict[str, dict[str, Any]]] = {}
    platforms: dict[uuid.UUID, list[str]] = {}
    for pub in pubs:
        platforms.setdefault(pub.upload_id, []).append(pub.platform)
        numbers = post_stats.for_card(stats_read, pub.id)
        if numbers:
            by_upload.setdefault(pub.upload_id, {})[pub.platform] = numbers
    if not platforms:
        return rank([])
    instagram = opening_readback.for_library(ws)
    totals: dict[uuid.UUID, dict[str, Any]] = {}
    for upload_id, names in platforms.items():
        got = video_totals(sorted(names), by_upload.get(upload_id, {}), instagram.get(str(upload_id)))
        if got:
            totals[upload_id] = got
    if not totals:
        return rank([])
    found = await db.execute(
        select(RecordingUpload.id, TopicCandidate.title)
        .join(TopicCandidate, TopicCandidate.id == RecordingUpload.candidate_id, isouter=True)
        .where(RecordingUpload.id.in_(list(totals)))
    )
    titles = {upload_id: title for upload_id, title in found.all()}
    return rank(
        [
            {"upload_id": str(uid), "title": titles.get(uid) or "(untitled recording)", **numbers}
            for uid, numbers in totals.items()
        ]
    )
