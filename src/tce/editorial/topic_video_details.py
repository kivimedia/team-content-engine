"""Read-only video details for the owner's Topics and This week cards."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial import video_formats
from tce.editorial.recording_length import recording_length
from tce.hooks import catalog, formats, library
from tce.models.editorial import RecordingPacket, TopicCandidate


async def page_packets(
    db: AsyncSession, ws: uuid.UUID, ids: list[uuid.UUID]
) -> dict[uuid.UUID, Any]:
    """Fetch the current opening and spoken lines in one query per page."""
    packet = RecordingPacket
    latest = (
        select(packet.candidate_id, func.max(packet.version).label("version"))
        .where(packet.workspace_id == ws, packet.candidate_id.in_(ids), packet.status != "superseded")
        .group_by(packet.candidate_id)
        .subquery()
    )
    result = await db.execute(
        select(packet.id, packet.candidate_id, packet.selected_hook_id, packet.hook_options, packet.script_phrases)
        .join(latest, (packet.candidate_id == latest.c.candidate_id) & (packet.version == latest.c.version))
        .where(packet.workspace_id == ws)
    )
    return {row.candidate_id: row for row in result}


def _spoken_idea(packet: Any) -> dict[str, Any] | None:
    """A script option is a spoken line, independent of a visual assignment."""
    first = None
    for option in getattr(packet, "hook_options", None) or ():
        if not isinstance(option, dict) or not isinstance(option.get("text"), str):
            continue
        text = option["text"].strip()
        if not text:
            continue
        selected = bool(packet.selected_hook_id and packet.selected_hook_id == option.get("id"))
        idea = {"kind": "spoken", "text": text, "selected": selected}
        if selected:
            return idea
        first = first or idea
    return first


def _trend_source(candidate: TopicCandidate) -> bool:
    draft = (candidate.gates or {}).get("_studio_draft")
    if isinstance(draft, dict):
        # A business starter can have a generic format even without trend evidence.
        if draft.get("source_kind") == "reviewed_trial" or draft.get("format_id") in formats.BY_ID:
            return True
    return any(isinstance(c, dict) and c.get("kind") == "trend" for c in candidate.citations_private or ())


def add_video_details(
    ws: uuid.UUID,
    week: str,
    rows: list[dict[str, Any]],
    candidates: dict[uuid.UUID, TopicCandidate],
    packets: dict[uuid.UUID, Any],
) -> None:
    """One workspace snapshot for the whole page. Never generate or move an opening."""
    if not rows:
        return
    data = library.read_store(ws)
    # Like edit_open.selected, an explicit null wins over an earlier weekly pick.
    active = dict(data.get("video_openings") or {})
    weeks = data.get("weeks") or {}
    for date in sorted(weeks, reverse=True):
        for pick in reversed(weeks[date] or []):
            if isinstance(pick, dict) and pick.get("hook_id") in catalog.BY_ID:
                active.setdefault(pick.get("candidate_id"), pick["hook_id"])

    # A Studio format follows revisions of that video. Ordinary format picks
    # apply only in the selected week, just as on the recording screen.
    snapshots = data.get("format_packets") or {}
    origins = {}
    for snapshot in snapshots.values():
        if isinstance(snapshot, dict) and snapshot.get("format_id") in formats.BY_ID:
            origins.setdefault(snapshot.get("candidate_id"), snapshot["format_id"])
    weekly = {}
    for pick in (data.get("format_weeks") or {}).get(week) or []:
        if isinstance(pick, dict) and pick.get("format_id") in formats.BY_ID:
            weekly.setdefault(pick.get("candidate_id"), pick["format_id"])

    for row in rows:
        cid = row["candidate_id"]
        key = uuid.UUID(cid)
        candidate = candidates.get(key)
        if candidate is None or candidate.workspace_id != ws:
            continue
        packet = packets.get(key)
        no_visual = cid in (data.get("no_visual") or {})
        visual = None if no_visual else catalog.BY_ID.get(active.get(cid))
        origin = origins.get(cid)
        snapshot = snapshots.get(str(packet.id)) if packet is not None else None
        if isinstance(snapshot, dict) and snapshot.get("candidate_id") == cid:
            origin = snapshot.get("format_id") or origin
        trend = formats.BY_ID.get(origin or weekly.get(cid))

        idea = None
        saved = (data.get("opening_lists") or {}).get(cid) or {}
        for item in saved.get("openings") or []:
            choice = library.opening_choice(item.get("id")) if isinstance(item, dict) else None
            if not choice or (choice["kind"] == "hook" and (visual or no_visual)):
                continue
            if choice["kind"] == "format" and trend:
                continue
            idea = {"kind": choice["kind"], "text": choice["name"], "selected": False}
            break

        row.update(length_details(candidate, packet, row))
        row.update(
            assigned_visual_hook_name=visual.name if visual else None,
            assigned_trend_name=trend.name if trend else None,
            trend_based=bool(origin) or _trend_source(candidate),
            hook_idea=idea or _spoken_idea(packet),
            no_visual_hook=no_visual,
        )


def length_details(candidate, packet, row=None) -> dict[str, Any]:
    """Resolve an owner card, keeping a recommendation distinct from a saved choice."""
    from tce.editorial import packets

    row = row or {}
    assigned = video_formats.assignment(candidate)
    pending = (row.get("script_request") or {}).get("pending")
    suggested = not assigned and packet is None and not pending
    topic = candidate
    if row.get("idea"):
        topic = SimpleNamespace(title=row["idea"], lesson=row.get("angle") or "", public_angle="")
    length = video_formats.preference(topic)[0] if suggested else recording_length(candidate, packet)
    timing = packets._timing(assigned or "untagged", list(getattr(packet, "script_phrases", None) or []))
    locked = bool(
        pending or row.get("filmed") or row.get("on_the_way") or row.get("frozen_reason")
        or row.get("decision") == "improve" or getattr(candidate, "status", None) in ("withdrawn", "published", "recorded", "rejected")
    )
    return {
        "video_format": assigned,
        "video_length": length,
        "video_length_suggested": suggested,
        "has_script": packet is not None,
        "packet_id": str(packet.id) if packet is not None else None,
        "length_locked": locked,
        "estimated_seconds": timing["seconds"],
        "length_in_range": timing["in_range"],
    }
