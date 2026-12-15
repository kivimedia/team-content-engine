"""Choosing a topic for the week starts its script (Ziv, 15-Dec-2026).

"As soon as I approve some idea, scripting should start automatically", so he
never has "fifteen videos that I approved and none of them are scripted and the
day goes by". Good / Put in this week, the week planner and the voice call all
start the script the way the Write script button does, at the length already
planned for the topic (the packet reads it from the topic itself).

Only the owner's workspaces: a client workspace still asks for its scripts
itself. A topic that has a script, has one on its way, or is already filmed is
left alone, so choosing again never writes a second one.

The scheduler tick is the backstop: a chosen topic on this week's list that
never had a script asked for (chosen before this rule, or a restart between the
choice and the start) gets one, a few at a time and only while the worker is up.
A topic whose earlier script failed is never retried by the tick; his own press
starts a fresh one.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import structlog

from tce.editorial import status as job_status

logger = structlog.get_logger()

# Scripts the tick starts at once in this process, so a backlog of chosen topics
# goes to the worker a few at a time rather than all in one go.
TICK_AT_ONCE = 2

_BACKGROUND: set[Any] = set()
_AUTO: set[tuple[str, str]] = set()


def owner(ws: uuid.UUID) -> bool:
    from tce.editorial import news_rules
    from tce.settings import settings

    return bool(settings.editorial_auto_script) and news_rules.owner_policy(ws)


async def plan(db: Any, ws: uuid.UUID, cid: uuid.UUID, *, sweep: bool = False) -> dict[str, Any] | None:
    """What to start for this chosen topic, or None when nothing should start.

    Answers {"resume_job_id": <uuid or None>}: a script written and not saved is
    saved from its own job (no new model call); otherwise a fresh one is asked.
    The tick (`sweep`) only starts topics that never had a script asked for.
    """
    from tce.editorial.lineup import filmed_candidate_ids
    from tce.editorial.voice_agent import current_packet
    from tce.models.editorial import TopicCandidate

    if not owner(ws):
        return None
    cand = await db.get(TopicCandidate, cid)
    if cand is None or cand.workspace_id != ws or cand.status in ("rejected", "withdrawn"):
        return None
    if job_status.is_running(ws, "packet", str(cid)):
        return None
    if await current_packet(db, ws, cid) is not None:
        return None
    if cid in await filmed_candidate_ids(db, ws, [cid]):
        return None
    previous = await job_status.latest_packet_job(db, ws, cid)
    if previous is not None:
        if sweep:
            return None
        if previous["state"] == "waiting":
            # Asked already and still on its way (or written, and the tick saves it).
            return None
        if previous["resumable"]:
            return {"resume_job_id": uuid.UUID(previous["job_ids"][0])}
    return {"resume_job_id": None}


def begin(sm: Any, ws: uuid.UUID, cid: uuid.UUID, plan: dict[str, Any], *, by: str) -> bool:
    """Start it in the background, the way the Write script button does."""
    key = str(cid)
    if job_status.is_running(ws, "packet", key):
        return False
    resume = plan.get("resume_job_id")
    job_status.start(
        ws,
        "packet",
        key,
        "Resuming interrupted packet" if resume else "Queued packet",
        candidate_id=key,
        resumed_job_id=str(resume) if resume else None,
        started_by=f"chosen:{by}",
    )
    _AUTO.add((str(ws), key))
    task = asyncio.create_task(_run(sm, ws, cid, resume))
    _BACKGROUND.add(task)

    def _done(t: Any) -> None:
        _BACKGROUND.discard(t)
        _AUTO.discard((str(ws), key))

    task.add_done_callback(_done)
    logger.info("editorial.auto_script_started", workspace_id=str(ws), candidate_id=key, by=by)
    return True


async def _run(sm: Any, ws: uuid.UUID, cid: uuid.UUID, resume: uuid.UUID | None) -> None:
    from tce.api.routers.editorial import _run_packet

    await _run_packet(sm, ws, cid, resume)


async def start_if_wanted(db: Any, sm: Any, ws: uuid.UUID, cid: uuid.UUID, *, by: str) -> bool:
    """For a caller that just chose the topic and committed: start its script."""
    wanted = await plan(db, ws, cid)
    return begin(sm, ws, cid, wanted, by=by) if wanted is not None else False


def _auto_running(ws: uuid.UUID) -> int:
    return sum(
        1 for w, key in _AUTO if w == str(ws) and job_status.is_running(ws, "packet", key)
    )


async def sweep(sm: Any, ws: uuid.UUID, *, worker_online: bool) -> list[str]:
    """The tick's backstop: chosen topics on this week's list with no script ever asked."""
    from tce.editorial import lineup as lineup_service
    from tce.editorial.common import open_session
    from tce.editorial.inbox import get_decision

    if not owner(ws) or not worker_online:
        return []
    room = TICK_AT_ONCE - _auto_running(ws)
    if room <= 0:
        return []
    started: list[str] = []
    async with open_session(sm) as db:
        week = await lineup_service.current_lineup(db, ws)
        items = await lineup_service.list_items(db, ws, week.id)
        plans: list[tuple[uuid.UUID, dict[str, Any]]] = []
        for item in items:
            if len(plans) >= room:
                break
            decision = await get_decision(db, ws, item.candidate_id)
            if decision is None or decision.decision != "this_week":
                continue
            wanted = await plan(db, ws, item.candidate_id, sweep=True)
            if wanted is not None:
                plans.append((item.candidate_id, wanted))
        await db.commit()
    for cid, wanted in plans:
        if begin(sm, ws, cid, wanted, by="schedule_tick"):
            started.append(str(cid))
    return started
