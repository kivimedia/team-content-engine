"""Run an explicitly requested owner rewrite through the subscription queue.

The request and its input snapshot live on the candidate. Only its own research
and model job can advance it. The scheduler can resume either step after a restart.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select

from tce.editorial import news_rules, pitch_prompt, pitch_revision
from tce.editorial.common import open_session
from tce.llm import provider, queue
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import IdeaResearch, TopicDecision
from tce.models.llm_job import LLMJob

logger = structlog.get_logger()


def request_for(candidate: TopicCandidate) -> dict[str, Any]:
    return (candidate.gates or {}).get("_pitch_request") or {}


def _set(candidate: TopicCandidate, request: dict[str, Any], **changes: Any) -> None:
    candidate.gates = {**(candidate.gates or {}), "_pitch_request": {**request, **changes}}


async def current_script(db, ws, cid):
    return await db.scalar(
        select(RecordingPacket)
        .where(RecordingPacket.workspace_id == ws, RecordingPacket.candidate_id == cid,
               RecordingPacket.status != "superseded")
        .order_by(RecordingPacket.version.desc()).limit(1).with_for_update()
        .execution_options(populate_existing=True)
    )


def _signature(packet) -> dict | None:
    if packet is None:
        return None
    # In-place workshop edits may share the original version and timestamp.
    from tce.editorial.voice_agent import _script_values

    snapshot = json.dumps(_script_values(packet), sort_keys=True, ensure_ascii=False)
    return {"id": str(packet.id), "version": packet.version,
            "content": hashlib.sha256(snapshot.encode()).hexdigest()}


async def start(db, candidate: TopicCandidate, decision: TopicDecision, research: IdeaResearch) -> None:
    packet = await current_script(db, candidate.workspace_id, candidate.id)
    _set(candidate, {}, id=str(uuid.uuid4()), research_id=str(research.id), state="research",
         title=candidate.title, lesson=candidate.lesson, public_angle=candidate.public_angle,
         note=decision.note, base_script=_signature(packet))


def _matches_input(candidate, decision, request):
    return request.get("note") == decision.note and all(
        request.get(key) == getattr(candidate, key) for key in ("title", "lesson", "public_angle")
    )


async def _queue_script(db, candidate, packet, request, revised, *, repair=False):
    from tce.editorial import pitch_script_prompt

    provider.ensure_policy()
    try:
        prompt = pitch_script_prompt.build_request(
            candidate, packet, revised, note=request["note"], request_id=request["id"] + "-script", repair=repair
        )
    except ValueError:
        _set(candidate, request, state="script_failed", revised=revised)
        return
    job = await queue.enqueue(db, prompt)
    _set(candidate, request, state="script", revised=revised, job_id=str(job.id), script_repair=repair)


async def retry_script(db, candidate, decision) -> bool:
    """Reuse the validated pitch on a manual retry unless its source has changed."""
    request = request_for(candidate)
    if (request.get("state") != "script_failed" or not request.get("revised")
            or not _matches_input(candidate, decision, request)):
        return False
    packet = await current_script(db, candidate.workspace_id, candidate.id)
    if not packet or _signature(packet) != request.get("base_script"):
        return False
    await _queue_script(db, candidate, packet, {**request, "id": str(uuid.uuid4())}, request["revised"])
    return True


async def _finish_script(db, candidate, request, job):
    from tce.editorial import pitch_script

    ws, cid = candidate.workspace_id, candidate.id
    packet = await current_script(db, ws, cid)
    if (not packet or _signature(packet) != request["base_script"] or
            not job or job.status != "succeeded"):
        _set(candidate, request, state="script_failed")
        return
    # A failed draft must never expose a new pitch beside the previous script.
    try:
        async with db.begin_nested():
            applied = await pitch_revision.apply_revision(
                db, ws, cid, request_id=request["id"], **request["revised"]
            )
            if not applied:
                _set(candidate, request, state="script_failed")
                return
            fresh = await pitch_script.save_revision(
                db, ws, candidate, packet_id=packet.id, version=packet.version,
                result=job.result_json, job_id=job.id
            )
            mark_script(candidate, fresh)
            await db.flush()
    except ValueError:
        await db.refresh(candidate)
        if request.get("script_repair"):
            _set(candidate, request, state="script_failed")
        else:
            await _queue_script(db, candidate, packet, request, request["revised"], repair=True)


def mark_script(candidate, fresh):
    gates = dict(candidate.gates)
    history = list(gates["_pitch_revisions"])
    history[-1] = {**history[-1], "packet_id": str(fresh.id), "script_version": fresh.version}
    candidate.gates = {**gates, "_pitch_revisions": history}


async def _current(db, ws, cid):
    if not news_rules.owner_policy(ws):
        return None
    return (await db.execute(
        select(TopicCandidate, TopicDecision)
        .join(TopicDecision, TopicDecision.candidate_id == TopicCandidate.id)
        .where(TopicCandidate.workspace_id == ws, TopicCandidate.id == cid,
               TopicDecision.workspace_id == ws, TopicDecision.decision == "improve")
        .with_for_update().execution_options(populate_existing=True)
    )).one_or_none()


async def _advance(db, ws, cid):
    from tce.editorial.voice_agent import RESEARCH_STALE_AFTER

    pair = await _current(db, ws, cid)
    if pair is None:
        return
    candidate, decision = pair
    request = request_for(candidate)
    if request.get("state") not in ("research", "writing", "script"):
        return
    if not _matches_input(candidate, decision, request):
        _set(candidate, request, state="failed")
        return
    if request["state"] == "research":
        row = await db.scalar(select(IdeaResearch).where(
            IdeaResearch.id == uuid.UUID(request["research_id"]),
            IdeaResearch.workspace_id == ws, IdeaResearch.candidate_id == cid,
        ))
        if row and row.state == "running":
            if datetime.now(UTC).replace(tzinfo=None) - row.created_at < RESEARCH_STALE_AFTER:
                return
        # Even an unavailable search can leave a usable owner's brief and note.
        provider.ensure_policy()
        try:
            key = request["id"] + ("-repair" if request.get("repair") else "")
            prompt = pitch_prompt.build_request(candidate, row if row and row.state == "done" else None,
                                                request_id=key, note=decision.note)
            if request.get("repair"):
                prompt.system += (
                    "\nWrite a fresh alternative. The previous attempt failed validation. "
                    "Use a different specific example, no digits or claims, and one short visual instruction."
                )
        except ValueError:
            _set(candidate, request, state="failed")
            return
        job = await queue.enqueue(db, prompt)
        _set(candidate, request, state="writing", job_id=str(job.id))
        return
    writing_script = request["state"] == "script"
    kind = "pitch_script_rewrite" if writing_script else pitch_prompt.JOB_TYPE
    job = await db.scalar(select(LLMJob).where(
        LLMJob.workspace_id == ws, LLMJob.run_id == cid,
        LLMJob.id == uuid.UUID(request["job_id"]), LLMJob.job_type == kind,
    ))
    if job and job.status in ("queued", "leased", "waiting_capacity"):
        return
    if writing_script:
        await _finish_script(db, candidate, request, job)
        return
    if job and job.status == "succeeded":
        try:
            revised = pitch_prompt.parse_output(job.result_json, candidate)
        except ValueError:
            revised = None
        if revised:
            packet = await current_script(db, ws, cid)
            if "base_script" in request and _signature(packet) != request["base_script"]:
                _set(candidate, request, state="failed")
                return
            if packet:
                await _queue_script(db, candidate, packet, {**request, "base_script": _signature(packet)}, revised)
                return
            if await pitch_revision.apply_revision(db, ws, cid, request_id=request["id"], **revised):
                return
        if not revised and not request.get("repair"):
            _set(candidate, request, state="research", repair=True)
            await db.flush()
            await _advance(db, ws, cid)
            return
    _set(candidate, request, state="failed")


async def job_finished(db, job: LLMJob) -> None:
    if job.job_type not in (pitch_prompt.JOB_TYPE, "pitch_script_rewrite") or job.status not in ("succeeded", "failed", "cancelled"):
        return
    # Preserve the worker's receipt if a transient error blocks saving a pitch.
    try:
        async with db.begin_nested():
            await _advance(db, job.workspace_id, job.run_id)
    except Exception:
        logger.exception("pitch.save_deferred", job_id=str(job.id))


async def research_finished(sm, ws, research_id):
    if not news_rules.owner_policy(ws):
        return
    try:
        async with open_session(sm) as db:
            cid = await db.scalar(select(IdeaResearch.candidate_id).where(
                IdeaResearch.id == research_id, IdeaResearch.workspace_id == ws,
            ))
            if cid:
                await _advance(db, ws, cid)
                await db.commit()
    except Exception:
        logger.exception("pitch.enqueue_deferred", research_id=str(research_id))


async def recover(sm, ws):
    if not news_rules.owner_policy(ws):
        return
    async with open_session(sm) as db:
        ids = list(await db.scalars(select(TopicDecision.candidate_id).where(
            TopicDecision.workspace_id == ws, TopicDecision.decision == "improve"
        )))
    for cid in ids:
        try:
            async with open_session(sm) as db:
                await _advance(db, ws, cid)
                await db.commit()
        except Exception:
            logger.exception("pitch.recovery_deferred", candidate_id=str(cid))
