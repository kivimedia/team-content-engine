"""Read a single owner snapshot and suggest complete pairs. No database writes."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import load_only

from tce.editorial import inbox, lineup, video_formats
from tce.models.editorial import (
    PublicationReceipt,
    RecordingPacket,
    RecordingUpload,
    TopicCandidate,
    VideoPublication,
)
from tce.models.editorial_workspace import TopicDecision
from tce.models.news import NewsItem
from tce.models.recording_session import RecordingChunk, RecordingClip, RecordingSession

GROUP = ("audience", "topic", "format", "length_bucket")
THEMES = (
    (
        "follow-up",
        r"\b(follow[ -]?up|reply|replies|inquir\w*|lead[s]?|reminder[s]?|prospect[s]?|ghost\w*)\b",
    ),
    (
        "pricing",
        r"\b(pric\w*|quotes?|proposal[s]?|packages?|cost[s]?|discount\w*|charg\w*|budget\w*|fees?)\b",
    ),
    (
        "automation",
        r"\b(automation|automat\w*|ai|chatgpt|claude|bots?|workflow[s]?|agent[s]?|software)\b",
    ),
    (
        "delivery",
        r"\b(events?|booking[s]?|deliver\w*|staff|team|handoff[s]?|venue[s]?|crew|service)\b",
    ),
)


def _utc(value):
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _labels(t, packet, news):
    """Use the saved length first. Format is a suggested recording treatment."""
    text = " ".join((t.title, t.public_angle, t.lesson))
    topic = next((key for key, pattern in THEMES if re.search(pattern, text, re.I)), "other")
    demo = re.search(
        r"\b(screen|screenshot|on screen|click|open the|dashboard|show how|demo)\b", text, re.I
    )
    walk = re.search(r"\b(walk|walking)\b", text, re.I)
    audience = {"event_owners": "events", "events": "events", "coaches": "coaches", "both": "both"}
    length = video_formats.version_length(t, packet) if packet else None
    words = len(" ".join(str(x) for x in (packet.script_phrases or [])).split()) if packet else 0
    return {
        "topic": "news" if news else topic,
        "audience": audience.get(t.audience),
        "format": "demo" if demo else "walk" if walk else "talking-head",
        "length_bucket": length
        or ("short" if words <= 75 else "medium" if words <= 155 else "regular"),
    }


async def inventory(db, ws):
    """One SELECT, including the latest non-superseded packet and correlated exclusions."""
    t, p, u, v = TopicCandidate, RecordingPacket, RecordingUpload, VideoPublication
    s, clip, chunk = RecordingSession, RecordingClip, RecordingChunk
    n, d, receipt = NewsItem, TopicDecision, PublicationReceipt
    latest = (
        select(p.id)
        .where(p.workspace_id == ws, p.candidate_id == t.id, p.status != "superseded")
        .order_by(p.version.desc())
        .limit(1)
        .correlate(t)
        .scalar_subquery()
    )
    posted = select(v.id).where(v.workspace_id == ws, v.candidate_id == t.id).exists()
    published = (
        select(receipt.id).where(receipt.workspace_id == ws, receipt.candidate_id == t.id).exists()
    )
    linked = select(v.id).where(v.workspace_id == ws, v.upload_id == u.id).exists()
    taken = (
        select(u.id)
        .where(u.workspace_id == ws, u.candidate_id == t.id, or_(u.archived_at.is_(None), linked))
        .exists()
    )
    active = (
        select(s.id)
        .where(
            s.workspace_id == ws, s.candidate_id == t.id, s.status.in_(("recording", "finalizing"))
        )
        .exists()
    )
    cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=lineup._ON_THE_WAY_DAYS)
    arriving = (
        select(s.id)
        .join(clip, clip.session_id == s.id)
        .join(chunk, chunk.clip_id == clip.id)
        .where(
            s.workspace_id == ws,
            s.candidate_id == t.id,
            s.created_at >= cutoff,
            s.status.in_(lineup._TAKE_SET_OPEN),
        )
        .exists()
    )
    blocked = (
        select(d.id)
        .where(
            d.workspace_id == ws,
            d.candidate_id == t.id,
            d.decision.in_(("improve", "away", "later", "discuss")),
        )
        .exists()
    )
    query = (
        select(
            t,
            p,
            or_(posted, published),
            taken,
            or_(active, arriving),
            blocked,
            and_(n.matched.is_(True), n.primary_url.is_not(None), n.published_at.is_not(None)),
        )
        .select_from(t)
        .outerjoin(p, p.id == latest)
        .outerjoin(n, and_(n.workspace_id == ws, n.id == t.news_item_id))
        .options(
            load_only(p.id, p.version, p.status, p.script_phrases, p.public_safety, p.news_block)
        )
        .where(
            t.workspace_id == ws,
            t.origin.notin_(inbox.HIDDEN_ORIGINS),
            t.status.notin_(("rejected", "withdrawn")),
            ~t.origin.ilike("%calibrat%"),
            ~t.title.ilike("technical validation%"),
            ~t.title.ilike("calibration%"),
        )
        .order_by(t.created_at.desc(), t.id)
    )
    result = []
    for c, packet, used, filmed, busy, refused, linked_news in (await db.execute(query)).all():
        ready = lineup._script_state(packet) == "ready"
        safety = (packet.public_safety or {}) if packet else {}
        news = bool(c.news_item_id) and lineup.news_kind(c) == "ai"
        labels = _labels(c, packet, news)
        expires = _utc(c.expires_at) if c.expires_at else None
        reason = ""
        if used or c.status == "published":
            reason = "Already published or in the publishing queue."
        elif busy or filmed or c.status == "recorded":
            reason = "Already recorded or a take is in progress."
        elif refused or c.status not in ("selected", "proposed"):
            reason = "This topic is unavailable or under review."
        elif not ready or not any(str(x).strip() for x in packet.script_phrases or []):
            reason = "No ready script."
        elif (
            safety.get("checked") is not True
            or safety.get("status") != "clean"
            or safety.get("issues")
        ):
            reason = "Script safety review is incomplete."
        elif c.news_item_id or c.freshness_role == "news" or packet.news_block:
            if not (news and linked_news and expires):
                reason = "News needs a current, verified AI source."
            elif isinstance(packet.news_block, dict) and packet.news_block.get("expires_at"):
                try:
                    expires = min(
                        expires, _utc(datetime.fromisoformat(packet.news_block["expires_at"]))
                    )
                except (ValueError, TypeError):
                    reason = "Check the news expiration date."
        result.append(
            {
                "candidate_id": str(c.id),
                "title": c.title,
                "status": c.status,
                "source": lineup.source_category_label(c) or "",
                "origin": c.origin,
                "news": news,
                "prepared": ready,
                "used": bool(used),
                "packet_id": str(packet.id) if packet else None,
                "reason": reason,
                "expires": expires.isoformat() if expires else None,
                **labels,
            }
        )
    return result


def _reason(row, slot, now):
    if not row:
        return "This topic is no longer available."
    if row["reason"]:
        return row["reason"]
    if row.get("expires") and datetime.fromisoformat(row["expires"]) <= max(
        now, datetime.fromisoformat(slot["scheduled_at"])
    ):
        return "The source expires before this slot. Refresh the topic."
    return ""


def readiness(slots, state, topics, now):
    lookup = {c["candidate_id"]: c for c in topics}
    result = {}
    for slot in slots:
        key = slot["slot_id"]
        assigned = state["assignments"].get(key, {})
        cid = assigned.get("candidate_id")
        row = lookup.get(cid)
        reason = _reason(row, slot, now) if cid else "No lesson assigned."
        if row and not reason and not (assigned.get("audience") or row["audience"]):
            reason = "Check the intended audience."
        if key in state["confirmed"]:
            reason = "Already confirmed."
        elif datetime.fromisoformat(slot["scheduled_at"]) <= now:
            reason = "This recording slot has passed."
        elif state["review"].get("paused"):
            reason = "The campaign is paused."
        result[key] = {
            "recordable": not reason,
            "reason": reason,
            "candidate_id": cid,
            "packet_id": row["packet_id"] if row else None,
        }
    return result


def propose(slots, state, topics, now):
    """Complete existing half-pairs first. Never start a new pair without both lessons."""
    assigned = state["assignments"]
    used = {row["candidate_id"] for row in assigned.values()}
    groups = {}
    for slot in slots:
        groups.setdefault(slot["pair_id"], []).append(slot)
    added, unfilled = {}, {}
    pool = [
        row
        for row in topics
        if row["audience"] and not row["reason"] and row["candidate_id"] not in used
    ]

    def group(row):
        return tuple(row.get(k) for k in GROUP)

    def choices(slot):
        return [
            row for row in pool if row["candidate_id"] not in used and not _reason(row, slot, now)
        ]

    def place(slot, row):
        used.add(row["candidate_id"])
        added[slot["slot_id"]] = {
            **{k: row[k] for k in GROUP},
            "candidate_id": row["candidate_id"],
            "assigned_at": now.astimezone(UTC).isoformat(),
        }

    for pair in sorted(
        groups.values(), key=lambda pair: sum(s["slot_id"] not in assigned for s in pair)
    ):
        openings = [s for s in pair if s["slot_id"] not in assigned]
        if not openings:
            continue
        if any(
            datetime.fromisoformat(s["scheduled_at"]) <= now or s["slot_id"] in state["confirmed"]
            for s in openings
        ):
            for s in openings:
                unfilled[s["slot_id"]] = "The paired recording window is closed."
            continue
        if len(openings) == 1:
            fixed = next(assigned[s["slot_id"]] for s in pair if s["slot_id"] in assigned)
            match = next((c for c in choices(openings[0]) if group(c) == group(fixed)), None)
            if match:
                place(openings[0], match)
            else:
                unfilled[openings[0]["slot_id"]] = (
                    "No matching ready script for the assigned lesson."
                )
            continue
        first, second = openings
        later = {}
        for row in choices(second):
            later.setdefault(group(row), []).append(row)
        options = []
        for a in choices(first):
            b = next(
                (
                    r
                    for r in later.get(group(a), [])
                    if r["candidate_id"] != a["candidate_id"]
                    and r["title"].casefold().strip() != a["title"].casefold().strip()
                ),
                None,
            )
            if b:
                options.append((a, b))
        if not options:
            for s in pair:
                unfilled[s["slot_id"]] = "No two matching ready scripts valid on both dates."
            continue
        # Keep the AI news mix near a quarter when fresh pairs exist.
        news_count = sum(x["topic"] == "news" for x in [*assigned.values(), *added.values()])
        a, b = min(options, key=lambda ab: abs(news_count + 2 * ab[0]["news"] - len(slots) / 4))
        place(first, a)
        place(second, b)
    return added, unfilled
