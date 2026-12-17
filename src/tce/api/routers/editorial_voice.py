"""/editorial voice-agent routes: find, change, undo, restore, research, activity.

The voice agent's tools (mcp-server/tools/voice.mjs) call these. They are also
what the workspace's "Changes by voice" panel reads and what its Undo and Restore
buttons press, so the phone and the call share one contract.

Every write here takes `by` ("voice" or "ziv") and records it, so nothing the
agent does is anonymous.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from tce.api.private_access import require_private_workspace
from tce.api.routers.editorial import IdeaLengthRequest, _idea_lengths, get_editorial_sessionmaker
from tce.editorial import changes as change_service
from tce.editorial import inbox as inbox_service
from tce.editorial import lineup as lineup_service
from tce.editorial import voice_agent
from tce.editorial.common import open_session

router = APIRouter(prefix="/editorial", tags=["editorial-voice"])

ServiceError = (
    voice_agent.VoiceError,
    change_service.ChangeError,
    inbox_service.InboxError,
    lineup_service.LineupError,
)


def _http(error: Exception) -> HTTPException:
    payload: dict[str, Any] = {
        "code": getattr(error, "code", "error"),
        "message": getattr(error, "message", str(error)),
    }
    payload.update(getattr(error, "extra", {}) or {})
    return HTTPException(status_code=getattr(error, "status", 409), detail=payload)


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{what} is not a valid id") from None


class ByRequest(BaseModel):
    by: str = "voice"


class VoiceOperation(BaseModel):
    op: str = "set_field"
    field: str | None = None
    after: Any = None
    # The text the agent read back as current. A mismatch means someone changed
    # it since, and nothing is written.
    expect: str | None = None


class VoiceChangeRequest(BaseModel):
    # The topic's id or short id. Optional here only so that a missing one is
    # refused in words the voice agent can say, not as a validation list.
    candidate_id: str | None = None
    target: str  # brief | script | week
    operations: list[VoiceOperation] = Field(min_length=1)
    summary: str = "Changed by voice"
    by: str = "voice"


# ---------------------------------------------------------------- reading


@router.get("/voice/topic")
async def find_topic(
    q: str | None = Query(None, min_length=1, max_length=300),
    topic_id: str | None = Query(None, alias="id", min_length=1, max_length=64),
    strict: bool = Query(False),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """One topic in full (brief, script, openings), found by id, short id or title words.

    `q` (reading) takes words: ambiguous ones return the candidates, each with its
    title and short id, so the agent can read them back and ask which. `id` (the
    tools that write) takes an id or a short id only, and refuses words.
    """
    async with open_session(sm) as db:
        try:
            if topic_id is not None:
                candidate = await voice_agent.topic_by_id(db, ws, topic_id)
                detail = await voice_agent.topic_detail(db, ws, candidate)
                await db.commit()
                return {"status": "found", "topic": detail, "candidates": []}
            if q is None:
                raise voice_agent.VoiceError(
                    "empty", "say which topic: words to find it, or its id", status=400
                )
            found = await voice_agent.find_topics(db, ws, q, strict=strict)
            if found["status"] != "found":
                return {
                    "status": found["status"],
                    "topic": None,
                    "candidates": [
                        voice_agent.candidate_brief_json(c) for c in found["candidates"]
                    ],
                }
            detail = await voice_agent.topic_detail(db, ws, found["candidate"])
            # Reading seeds brief version 1 the first time; keep it.
            await db.commit()
            return {"status": "found", "topic": detail, "candidates": []}
        except ServiceError as error:
            raise _http(error) from error


@router.get("/voice/activity")
async def voice_activity(
    hours: int = Query(24, ge=1, le=24 * 14),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        return await voice_agent.activity(db, ws, hours=hours)


# ---------------------------------------------------------------- writing


@router.post("/voice/change")
async def voice_change(
    body: VoiceChangeRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> Any:
    """Propose and apply in one call. Undo it with /change-sets/{id}/undo.

    The topic is named by its id only; a missing or unknown one is refused in words.
    """
    async with open_session(sm) as db:
        try:
            candidate = await voice_agent.topic_by_id(db, ws, body.candidate_id)
            result = await voice_agent.apply_change(
                db,
                ws,
                candidate_id=candidate.id,
                target=body.target,
                operations=[op.model_dump() for op in body.operations],
                summary=body.summary,
                by=body.by,
            )
            await db.commit()
            return result
        except ServiceError as error:
            if getattr(error, "code", None) == "conflict":
                # A version conflict marks the proposal superseded; keep that record.
                await db.commit()
            else:
                # Anything else writes nothing: a move that failed halfway must not
                # leave the moves before it, or a proposal waiting for a yes or no.
                await db.rollback()
            if getattr(error, "code", None) == "hook_script_writing":
                await _start_hook_script(db, background, sm, ws, error)
                # Returned, not raised: a raised error drops the background write.
                from fastapi.responses import JSONResponse

                http = _http(error)
                return JSONResponse(status_code=http.status_code, content={"detail": http.detail})
            raise _http(error) from error


async def _start_hook_script(
    db: Any, background: BackgroundTasks, sm: Any, ws: uuid.UUID, error: Exception
) -> None:
    """A spoken pick of an opening with no whole script yet (T-24293): write it,
    then switch, the same way a tap on the phone does. Said plainly when the
    writer cannot run now."""
    from tce.api.routers import editorial as editorial_router
    from tce.editorial import status as job_status

    extra = getattr(error, "extra", {}) or {}
    pid = uuid.UUID(str(extra["packet_id"]))
    parked = await job_status.capacity_park(db)
    if parked is not None:
        error.message = editorial_router.hook_writer_parked_words(parked)  # type: ignore[attr-defined]
        error.code = "hook_script_parked"  # type: ignore[attr-defined]
        return
    if not job_status.is_running(ws, "choose_hook", str(pid)):
        job_status.start(ws, "choose_hook", str(pid), "Writing the whole script for this opening")
        background.add_task(
            editorial_router._run_choose_hook, sm, ws, pid, str(extra["hook_id"])
        )


@router.post("/change-sets/{change_set_id}/undo")
async def undo_change(
    change_set_id: str,
    body: ByRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    csid = _uuid(change_set_id, "change")
    async with open_session(sm) as db:
        try:
            result = await voice_agent.undo_change_set(
                db, ws, csid, by=(body.by if body else "voice")
            )
            await db.commit()
            return result
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error


@router.post("/topics/{candidate_id}/restore")
async def restore_topic(
    candidate_id: str,
    body: ByRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Bring a put-away idea back to where it was before."""
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            result = await voice_agent.restore_topic(db, ws, cid, by=(body.by if body else "voice"))
            await db.commit()
            return result
        except ServiceError as error:
            raise _http(error) from error


class UndoDecisionRequest(BaseModel):
    # The change id the decide answered with. What that write replaced and what it
    # did to a week's list are on its row. Optional only so that a missing one is
    # refused in words.
    change_id: str | None = None
    by: str = "voice"


@router.post("/topics/{candidate_id}/undo-decision")
async def undo_decision(
    candidate_id: str,
    body: UndoDecisionRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Take one decision write back, by its change id, and the week with it."""
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            result = await voice_agent.undo_decision(
                db, ws, cid, change_id=body.change_id, by=body.by
            )
            await db.commit()
            return result
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error


class RestoreScriptRequest(BaseModel):
    version: int = Field(ge=1)
    by: str = "voice"


class UndoRewriteRequest(BaseModel):
    rewrite_id: str
    # The version the call was told the rewrite replaces, so a missing record can
    # be told apart from a script that has moved on.
    replaced_version: int | None = None
    by: str = "voice"


@router.post("/candidates/{candidate_id}/script/undo-rewrite")
async def undo_rewrite(
    candidate_id: str,
    body: UndoRewriteRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Put back the script a rewrite replaced when it was saved, edits included."""
    cid = _uuid(candidate_id, "topic")
    rid = _uuid(body.rewrite_id, "rewrite")
    async with open_session(sm) as db:
        try:
            result = await voice_agent.undo_rewrite(
                db, ws, cid, rid, replaced_version=body.replaced_version, by=body.by
            )
            await db.commit()
            return result
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error


@router.post("/candidates/{candidate_id}/script/restore")
async def restore_script(
    candidate_id: str,
    body: RestoreScriptRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Put back a script version a rewrite replaced. Undo it with /change-sets/{id}/undo."""
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            result = await voice_agent.restore_script_version(db, ws, cid, body.version, by=body.by)
            await db.commit()
            return result
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error


# ---------------------------------------------------------------- research


@router.post("/candidates/{candidate_id}/research", status_code=202)
async def start_research(
    candidate_id: str,
    background: BackgroundTasks,
    body: ByRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Start research on one idea. Returns at once; poll /editorial/research/{id}."""
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            row, created = await voice_agent.start_research(
                db, ws, cid, by=(body.by if body else "voice")
            )
            payload = voice_agent.research_to_json(row)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    # One job per idea at a time: asking again while it runs reports the same job.
    if created:
        background.add_task(voice_agent.run_research, sm, ws, uuid.UUID(payload["research_id"]))
    return {
        **payload,
        "already_running": not created,
        "status_url": f"/api/v1/editorial/research/{payload['research_id']}",
    }


@router.get("/research/{research_id}")
async def get_research(
    research_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    rid = _uuid(research_id, "research")
    from sqlalchemy import select

    from tce.models.editorial_workspace import IdeaResearch

    async with open_session(sm) as db:
        row = (
            await db.execute(
                select(IdeaResearch).where(IdeaResearch.workspace_id == ws, IdeaResearch.id == rid)
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="research not found")
        return voice_agent.research_to_json(row)


# ---------------------------------------------------------------- new ideas


class SpokenIdeaRequest(BaseModel):
    video_format: str | None = None
    # His words as he said them, and the one-line idea the agent read back to him.
    said: str = Field(min_length=3, max_length=4000)
    idea: str = Field(min_length=3, max_length=2000)
    angle: str | None = Field(default=None, max_length=2000)
    call_id: str | None = Field(default=None, max_length=200)
    write_script: bool = True
    by: str = "voice"
    # 27-Oct (T-fa0f): the voice test call's rehearsal. Heard and answered, never
    # kept or checked; only the call tools send it, when TCE_REHEARSAL=1.
    rehearsal: bool = False


class IdeaResearchRequest(IdeaLengthRequest):
    # Empty means "surprise me": start from his own recent calls and commits.
    topic: str | None = Field(default=None, max_length=200)
    by: str = "voice"
    # 27-Sep: how many, and which type (news | coaching | build | any).
    count: int = Field(default=3, ge=1, le=10)
    type: str = "any"
    # How far back to look in his calls or commits ("the last two weeks" = 14).
    # The idea lane applies the source-specific lookback and reports when it clips it.
    days: int = Field(default=21, ge=1, le=3650)
    # 27-Oct (T-fa0f): the voice test call's rehearsal. Reads where a hunt would
    # start and stops: no search, no model call, no topic, no buzz.
    rehearsal: bool = False


@router.get("/rehearsal")
async def rehearsal_supported(
    ws: uuid.UUID = Depends(require_private_workspace),
) -> dict[str, Any]:
    """Whether this TCE honours the voice test call's rehearsal.

    The test call asks before it says an idea: an older TCE ignores the field
    and would keep the idea, start its script and buzz his phone.
    """
    return {"rehearsal": True, "tools": ["tce_new_idea", "tce_find_ideas"]}


@router.post("/spoken-idea", status_code=202)
async def start_spoken_idea(
    body: SpokenIdeaRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Keep an idea he said as evidence, then let the selector decide on it.

    Returns at once. The idea becomes a topic only if it passes the same checks
    as one from a call; poll /editorial/idea-runs/{run_id}.
    """
    from tce.editorial import idea_lane
    from tce.editorial import status as job_status

    lengths = _idea_lengths(ws, body.video_format, single=True)
    length = lengths[0] if lengths else None
    options = {"video_format": length} if length else {}
    run_id = uuid.uuid4()
    if body.rehearsal:
        # Refused exactly where the real path refuses it, so the test hears the same answer.
        if not body.said.strip() or not " ".join(body.idea.split()):
            raise HTTPException(
                status_code=422, detail="an idea needs his words and a one-line summary"
            )
        idea_lane.rehearse_spoken_idea(ws, run_id, idea=body.idea, write_script=body.write_script, **options)
        return {
            **options,
            "run_id": str(run_id),
            "state": "done",
            "rehearsal": True,
            "status_url": f"/api/v1/editorial/idea-runs/{run_id}",
        }
    async with open_session(sm) as db:
        try:
            source, _moment = await idea_lane.record_spoken_idea(
                db, ws, run_id=run_id, said=body.said, idea=body.idea, angle=body.angle,
                by=body.by, call_id=body.call_id, **options,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        source_id = source.id
        await db.commit()
    job_status.start(
        ws, idea_lane.KIND_SPOKEN, str(run_id), "Checking the idea against your four checks",
        idea=body.idea, write_script=body.write_script, **options,
    )
    background.add_task(
        idea_lane.run_spoken_idea, sm, ws, run_id, source_id,
        write_script=body.write_script, by=body.by, **options,
    )
    return {
        **options,
        "run_id": str(run_id),
        "state": "running",
        "status_url": f"/api/v1/editorial/idea-runs/{run_id}",
    }


@router.post("/idea-research", status_code=202)
async def start_idea_research(
    background: BackgroundTasks,
    body: IdeaResearchRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Look for new video ideas on the web, through the news lane's own gates.

    Returns at once; poll /editorial/idea-runs/{run_id}.
    """
    from tce.editorial import idea_lane
    from tce.editorial import status as job_status

    topic = (body.topic or "").strip() if body else ""
    count = body.count if body else 3
    kind = (body.type if body else "any") or "any"
    kind = idea_lane.resolve_kind(ws, kind)
    allowed = idea_lane.kinds_for(ws)
    if kind not in allowed:
        raise HTTPException(status_code=400, detail=f"type must be one of {', '.join(allowed)}")
    run_id = uuid.uuid4()
    days = body.days if body else idea_lane.SEED_DAYS
    lengths = _idea_lengths(ws, body.video_formats if body else None)
    options = {"video_formats": lengths} if lengths else {}
    if body is not None and body.rehearsal:
        result = await idea_lane.rehearse_idea_research(
            sm, ws, run_id, topic=topic or None, count=count, kind=kind, days=days, **options,
        )
        return {
            **options,
            "run_id": str(run_id),
            "state": "done",
            "rehearsal": True,
            "topic": topic or None,
            "count": count,
            "type": kind,
            "would": {k: result[k] for k in ("queries", "sources") if k in result},
            "status_url": f"/api/v1/editorial/idea-runs/{run_id}",
        }
    job_status.start(
        ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting the search",
        topic=topic or None, count=count, type=kind, **options,
    )
    background.add_task(
        idea_lane.run_idea_research, sm, ws, run_id, topic=topic or None, count=count, kind=kind,
        days=days, **options,
    )
    return {
        **options,
        "run_id": str(run_id),
        "state": "running",
        "topic": topic or None,
        "count": count,
        "type": kind,
        "status_url": f"/api/v1/editorial/idea-runs/{run_id}",
    }


@router.get("/idea-runs/{run_id}")
async def get_idea_run(
    run_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
) -> dict[str, Any]:
    """Where a spoken idea or a research run stands. 404 after a restart."""
    from tce.editorial import idea_lane
    from tce.editorial import status as job_status

    rid = str(_uuid(run_id, "idea run"))
    for kind in (idea_lane.KIND_SPOKEN, idea_lane.KIND_RESEARCH):
        entry = job_status.get(ws, kind, rid)
        if entry is not None:
            return {"run_id": rid, **entry}
    raise HTTPException(
        status_code=404, detail="idea run not found (the server may have restarted)"
    )
