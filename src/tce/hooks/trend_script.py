"""An accepted trend script becomes the video's own script (T-29310).

Ziv, 15-Dec-2026: the ranking video ("No AI agent wins every job") was meant as a
good, better, best video, but its script never said good, better, best, because
the trend's script was only a side draft on the trend page and the prompter read
the topic's own script. So when he accepts the trend's script on one of the
week's videos, those lines become a new version of that video's script: the
prompter shows exactly his lines of the trend, in order, and nothing the
interviewer's voice says. The edit reads the same lines (and the questions and
icons kept beside them) to put GOOD, BETTER and BEST above his head every round.

Nothing changes on a video that is filmed or has a take running, or while a
script is being written for it: his accepted lines stay on the trend page and the
detail says why. The version before stays readable, as with any script change.
"""

from __future__ import annotations

import uuid
from typing import Any

import structlog

from tce.hooks import format_library, library
from tce.hooks.formats import BY_ID

logger = structlog.get_logger()

PROMPT_VERSION = "trend-script.v1"


def _lines_in_order(format_id: str, lines: dict[str, Any]) -> list[str]:
    fmt = BY_ID[format_id]
    return [str(lines[s.id]) for s in format_library.spoken_steps(fmt, lines) if str(lines.get(s.id) or "").strip()]


async def put_on_video(sm: Any, ws: uuid.UUID, week: str, format_id: str) -> dict[str, Any]:
    """Make the accepted trend script the script of the video it is on.

    Returns {"state": "applied" | "same" | "kept", "detail": ..., "packet_id": ...}.
    "kept" means the video's script was not changed, with the reason in detail."""
    from sqlalchemy import select

    from tce.editorial import inbox, packets
    from tce.editorial import status as job_status
    from tce.editorial.common import open_session
    from tce.editorial.voice_agent import current_packet, take_in_progress
    from tce.models.editorial import RecordingPacket, TopicCandidate

    entry = format_library.current(ws, week, format_id)
    script = (entry or {}).get("script") or {}
    if not entry or not entry.get("candidate_id") or script.get("state") != "approved":
        return {"state": "kept", "detail": "There is no accepted script on a video yet."}
    lines = script.get("lines") if isinstance(script.get("lines"), dict) else {}
    spoken = _lines_in_order(format_id, lines)
    if not spoken:
        return {"state": "kept", "detail": "The accepted script has no lines."}
    cid = uuid.UUID(str(entry["candidate_id"]))
    if job_status.is_running(ws, "packet", str(cid)):
        return {"state": "kept", "detail": "A script is being written for this video. Accept again when it is done."}
    async with open_session(sm) as db:
        candidate = await db.scalar(
            select(TopicCandidate).where(TopicCandidate.workspace_id == ws, TopicCandidate.id == cid).with_for_update()
        )
        if candidate is None or candidate.status in ("withdrawn", "published", "recorded", "rejected"):
            return {"state": "kept", "detail": "This video is closed, so its script was not changed."}
        if (
            await take_in_progress(db, ws, cid) is not None
            or cid in await inbox.taken_candidate_ids(db, ws, [cid])
            or cid in await inbox.filmed_candidate_ids(db, ws, [cid])
        ):
            return {"state": "kept", "detail": "This video already has a recording, so its script was not changed."}
        packet = await current_packet(db, ws, cid)
        if packet is not None and list(packet.script_phrases or []) == spoken:
            packet_id = packet.id
            state = "same"
        else:
            version = (packet.version if packet else 0)
            highest = await db.scalar(
                select(RecordingPacket.version)
                .where(RecordingPacket.workspace_id == ws, RecordingPacket.candidate_id == cid)
                .order_by(RecordingPacket.version.desc())
                .limit(1)
            )
            fields = {"bullets": spoken, "script_phrases": spoken}
            safety = await packets.scan_packet_safety(db, ws, fields, candidate_id=cid)
            fresh = RecordingPacket(
                workspace_id=ws,
                candidate_id=cid,
                version=max(version, highest or 0) + 1,
                bullets=spoken,
                script_phrases=spoken,
                facebook_post=packet.facebook_post if packet else None,
                linkedin_post=packet.linkedin_post if packet else None,
                interviewer_prompt=packet.interviewer_prompt if packet else None,
                # The trend's own first line is the opening now; the opening list stays
                # so he can still choose one (which writes its own whole script).
                hook_options=packet.hook_options if packet else None,
                selected_hook_id=None,
                beats=[],
                citations_private=packet.citations_private if packet else [],
                public_safety=safety,
                status=packets.status_for_safety(safety),
                prompt_version=PROMPT_VERSION,
            )
            db.add(fresh)
            if packet is not None:
                packet.status = "superseded"
            await db.flush()
            packet_id = fresh.id
            state = "applied"
        await db.commit()
    async with library._LOCK:
        data = library.read_store(ws)
        data.setdefault("format_packets", {})[str(packet_id)] = {
            "format_id": format_id, "candidate_id": str(cid), "packet_id": str(packet_id),
            "script": {"state": "approved", "lines": dict(lines), "post": script.get("post") or {}},
        }
        library.write_store(ws, data)
    logger.info("hooks.trend_script_on_video", format=format_id, candidate=str(cid), state=state)
    return {"state": state, "packet_id": str(packet_id),
            "detail": "It is this video's script now: Record shows these lines, and only these."}
