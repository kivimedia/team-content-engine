"""/editorial workspace routes: Today, topics, the week, changes and the library.

These are the read and decide surfaces the phone uses. They are deliberately thin:
every rule lives in `tce.editorial.*` so the same contract holds whether a change
arrives from a button, from typed conversation, or later from speech.

Two conventions the whole file keeps:

*Mutations take an expected version.* A conflict returns 409 with the newer state
attached, never a silent overwrite. The client shows a review path.

*Service errors carry their own status and sentence.* `ChangeError`, `LineupError`
and `InboxError` already know what went wrong and how to say it to a human, so the
handlers translate rather than re-diagnose.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from tce.api.private_access import require_private_workspace
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.editorial import auto_script, cut_reviews, video_formats
from tce.editorial import briefs as brief_service
from tce.editorial import changes as change_service
from tce.editorial import conversation, notify, title_acceptance, voice_agent
from tce.editorial import inbox as inbox_service
from tce.editorial import continuation as continuation_service
from tce.editorial import library as library_service
from tce.editorial import lineup as lineup_service
from tce.editorial import today as today_service
from tce.editorial.common import open_session
from tce.editorial.packets import list_packets
from tce.models.editorial_workspace import ACTORS
from tce.settings import settings

logger = structlog.get_logger()

router = APIRouter(prefix="/editorial", tags=["editorial-workspace"])
production_router = APIRouter(prefix="/production", tags=["editorial-workspace"])


ServiceError = (
    change_service.ChangeError,
    notify.NotifyError,
    conversation.ConversationError,
    lineup_service.LineupError,
    inbox_service.InboxError,
    library_service.LibraryError,
    continuation_service.ContinuationError,
    title_acceptance.TitleAcceptanceError,
)


def _http(error: Exception) -> HTTPException:
    """Translate a service error into its HTTP shape, keeping the extra detail."""
    status = getattr(error, "status", 409)
    payload: dict[str, Any] = {
        "code": getattr(error, "code", "error"),
        "message": getattr(error, "message", str(error)),
    }
    payload.update(getattr(error, "extra", {}) or {})
    return HTTPException(status_code=status, detail=payload)


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{what} is not a valid id") from None


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class DecideRequest(BaseModel):
    decision: str
    note: str | None = None
    # "voice" when the voice agent decided it, so the workspace can say so.
    by: str = "ziv"


class TopicLengthRequest(BaseModel):
    video_format: str
    expect_video_format: str | None = None
    by: str | None = None


class AcceptSuggestedTitleRequest(BaseModel):
    expected_title: str = Field(min_length=1, max_length=300)
    suggested_title: str = Field(min_length=1, max_length=300)


class AddToWeekRequest(BaseModel):
    candidate_id: str
    slot: str = "primary"


class LineupPatchRequest(BaseModel):
    # One relative move ("first", "up", "down", "slot", "remove", "rank") or a
    # whole new order. Buttons send the first; drag on desktop sends the second.
    move: dict[str, Any] | None = None
    order: list[dict[str, Any]] | None = None
    expected_revision: int | None = None


class OperationRequest(BaseModel):
    op: str
    field: str | None = None
    after: Any = None
    rationale: str | None = None
    depends_on: list[int] = Field(default_factory=list)


class ProposeRequest(BaseModel):
    target_type: str
    target_id: str
    base_version: int | None = None
    operations: list[OperationRequest]
    summary: str
    rationale: str | None = None
    origin: str = "quick_action"
    thread_id: str | None = None
    idempotency_key: str | None = None


class ApplyRequest(BaseModel):
    # Absent means "all of it". A list means partial approval.
    accept: list[int] | None = None


class RestoreRequest(BaseModel):
    to_version: int


class EditBlockRequest(BaseModel):
    field: str
    value: str
    base_version: int | None = None


class ThreadRequest(BaseModel):
    context_type: str
    # Absent for the editorial room, which is one thread per workspace.
    context_id: str | None = None
    label: str | None = None


class MessageRequest(BaseModel):
    text: str
    mode: str = "discuss"


class SubscribeRequest(BaseModel):
    endpoint: str
    # The browser's own keys, from PushSubscription.toJSON().
    p256dh: str
    auth: str
    user_agent: str | None = None


class UnsubscribeRequest(BaseModel):
    endpoint: str


class EditRequestBody(BaseModel):
    request: str
    render_ref: str | None = Field(default=None, max_length=24)
    scope: str = "whole"
    start_s: float | None = None
    end_s: float | None = None
    section_ref: str | None = None


# ---------------------------------------------------------------------------
# Today
# ---------------------------------------------------------------------------


@router.get("/today")
async def get_today(
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        payload = await today_service.build(db, ws, sessionmaker=sm)
        # The first read of a new week carries last week's unrecorded topics in;
        # without the commit that copy would be rolled back and redone every time.
        await db.commit()
        return payload


# ---------------------------------------------------------------------------
# Topics
# ---------------------------------------------------------------------------


@router.get("/topics")
async def get_topics(
    filter: str = Query("best"),
    video_formats: str | None = None,
    limit: int = Query(30, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        try:
            from tce.editorial import video_formats as lengths

            try:
                selected = lengths.normalize_formats(video_formats)
            except ValueError as error:
                raise HTTPException(422, detail=str(error)) from error
            from tce.editorial.lane_profile import has_lengths

            if selected and not has_lengths(ws):
                lengths.require_owner(ws)
            return await inbox_service.list_topics(
                db, ws, filter_key=filter, limit=limit, offset=offset, video_formats=selected
            )
        except ServiceError as error:
            raise _http(error) from error


@router.post("/topics/{candidate_id}/length")
async def set_topic_length(
    candidate_id: str,
    body: TopicLengthRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    from tce.editorial.topic_video_details import length_details

    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            candidate = await video_formats.editable_topic(db, ws, cid)
            before = video_formats.assignment(candidate)
            if body.expect_video_format is not None and body.expect_video_format != (before or "auto"):
                raise lineup_service.LineupError("changed", "This length changed. Refresh the topic.")
            desired = None if body.video_format == "auto" else video_formats.normalize_format(body.video_format)
            if await voice_agent.current_packet(db, ws, cid) is not None:
                raise lineup_service.LineupError("has_script", "Resize the script to change its length.")
            video_formats.assign(candidate, desired)
            result = {
                "candidate_id": str(cid),
                "previous_video_format": before,
                **length_details(candidate, None),
            }
            await db.commit()
            return result
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error
        except ValueError as error:
            raise HTTPException(422, detail=str(error)) from error


@router.get("/topics/{candidate_id}/room")
async def get_topic_room(
    candidate_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            payload = await inbox_service.topic_room(db, ws, cid)
            await db.commit()
            return payload
        except ServiceError as error:
            raise _http(error) from error


@router.post("/topics/{candidate_id}/suggested-title/accept")
async def accept_suggested_title(
    candidate_id: str,
    body: AcceptSuggestedTitleRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Accept the exact verified title shown to the owner, after a fresh check."""
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            result = await title_acceptance.accept_suggested_title(
                db,
                ws,
                cid,
                expected_title=body.expected_title,
                suggested_title=body.suggested_title,
            )
            await db.commit()
            return result
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error
        except IntegrityError as error:
            # A brief edited by another tab can claim the next immutable version
            # after our read. The unique version key then refuses our stale copy.
            await db.rollback()
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "brief_conflict",
                    "message": "The topic brief changed in another tab. Nothing was changed.",
                },
            ) from error


@router.post("/topics/{candidate_id}/decide")
async def decide_topic(
    candidate_id: str,
    body: DecideRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """The first decisions. Only `improve` asks the engine for anything.

    `improve` (Needs AI work, T-22744) files the idea out of every waiting list
    and requests research. For the owner, a saved request then follows the
    subscription writer through to a revised pitch in Needs review.

    `this_week` also puts the topic in the week, because choosing it and listing
    it are the same act from his side, and every other decision takes it off the
    list again (remembering its place). For the owner, choosing it also starts
    its script at its planned length (Ziv, 15-Dec-2026), unless it has one or one
    is on its way; `script_started` says whether this call started it.

    `undecided` takes a decision back, keeping the note. `previous_decision` is
    the decision THIS call replaced ("undecided" when there was none).

    A write that changed something (the decision, or the week with it) is written
    down under its own `change_id`, which the voice call undoes by; a write that
    changed nothing answers `change_id` null, so there is nothing to undo that
    does nothing. The topic is named by its id; a missing or unknown one is
    refused in words the voice agent can say.

    A decision on an idea the engine withdrew (a re-run of the week's selection,
    or news discovery marking it stale) brings it back: that status change is on
    the write's row too, so undo withdraws it again, and a write whose only
    change was bringing it back ("later" on an idea already saved for later) is
    a change with its own id, `brought_back` true.

    A voice put-away of an idea the engine withdrew is "already put away" (409,
    nothing written) unless he chose it for this week and it is still on this
    week's list. Then it comes off the list, and its row keeps the status
    ("withdrawn" before and after), so undo puts it back at its place, withdrawn
    and chosen as it was.
    """
    if body.by not in ACTORS:
        raise HTTPException(status_code=400, detail=f"unknown actor {body.by}")
    async with open_session(sm) as db:
        try:
            candidate = await voice_agent.topic_by_id(db, ws, candidate_id)
            cid = candidate.id
            status_before = candidate.status
            # Read this week before the decision moves (28-Sep): on the Monday a
            # week turns over, the list is filled from last week on its first
            # read, and it has to be filled with this topic still chosen, or
            # "later" finds nothing to take off and its place is lost.
            await lineup_service.current_lineup(db, ws)
            existing = await inbox_service.get_decision(db, ws, cid)
            before = existing.decision if existing is not None else None
            if body.decision == voice_agent.UNDECIDED:
                decision = await voice_agent.clear_decision(db, ws, cid, by=body.by)
            else:
                if (
                    body.by == "voice"
                    and body.decision == "away"
                    and (
                        before == "away"
                        or (
                            status_before == voice_agent.WITHDRAWN
                            and not await voice_agent.chosen_and_listed(db, ws, cid, before)
                        )
                    )
                ):
                    # Undoing it would bring back an idea that was away before
                    # the call, so a put-away that changes nothing is not a
                    # write. An idea the engine withdrew is away already too,
                    # unless he chose it for this week and it is still on this
                    # week's list: choosing does not move the status, so the
                    # engine can withdraw it there, and putting it away then
                    # takes it off the list.
                    raise inbox_service.InboxError(
                        "already",
                        f'"{candidate.title}" is already put away. Nothing was changed.',
                        status=409,
                    )
                decision = await inbox_service.decide(
                    db, ws, cid, decision=body.decision, note=body.note, decided_by=body.by
                )
            week = await lineup_service.follow_decision(db, ws, candidate, decision, by=body.by)
            after = decision.decision if decision is not None else None
            moved = candidate.status != status_before
            if moved:
                status = {"before": status_before, "after": candidate.status}
            elif status_before == voice_agent.WITHDRAWN and after == "away":
                # Put away while the engine had it withdrawn already (chosen and
                # still on this week's list): the status did not move, but the
                # undo must give back "withdrawn", not the "proposed" that
                # deciding again infers, so the row keeps it.
                status = {"before": status_before, "after": candidate.status}
            else:
                status = None
            brought_back = moved and status_before == voice_agent.WITHDRAWN
            only_brought_back = (
                brought_back and before == after and not week["added"] and not week["removed"]
            )
            change = await voice_agent.record_decision_change(
                db,
                ws,
                cid,
                # Bringing it back was all this write did: the same row a restore
                # of a withdrawn idea writes, whose undo withdraws it again and
                # leaves the decision (his, from before the call) as it is.
                before=voice_agent.WITHDRAWN if only_brought_back else before,
                after=after,
                by=body.by,
                week=week,
                status=status,
            )
            research_id = None
            pitch_requested = False
            script_plan = None
            if after == "this_week":
                script_plan = await auto_script.plan(db, ws, cid)
            if after == "improve":
                from tce.editorial import news_rules, pitch_work

                owner = news_rules.owner_policy(ws)
                pending = pitch_work.request_for(candidate) if owner else {}
                retry = owner and (pending.get("state") not in ("research", "writing", "script")
                                   or pending.get("note") != decision.note)
                if retry and before == "improve" and await pitch_work.retry_script(db, candidate, decision):
                    pitch_requested = True
                elif before != "improve" or retry:
                    research, created = await voice_agent.start_research(db, ws, cid, by=body.by)
                    research_id = research.id
                    if owner:
                        await pitch_work.start(db, candidate, decision, research)
                        pitch_requested = True
            await db.commit()
        except (*ServiceError, voice_agent.VoiceError) as error:
            raise _http(error) from error
    if research_id is not None and created:
        background.add_task(voice_agent.run_research, sm, ws, research_id)
    script_started = (
        auto_script.begin(sm, ws, cid, script_plan, by=body.by) if script_plan is not None else False
    )

    return {
        "candidate_id": str(cid),
        # Choosing it for this week started its script (owner workspaces).
        "script_started": script_started,
        # Needs AI work started (or found running) this research pass.
        "research_id": str(research_id) if research_id is not None else None,
        "pitch_requested": pitch_requested,
        # This write's own id, what the voice call's undo takes back; None when
        # the write changed nothing.
        "change_id": str(change.id) if change is not None else None,
        "short_id": str(change.id)[:8] if change is not None else None,
        "decision": after,
        "previous_decision": before or voice_agent.UNDECIDED,
        "changed": before != after,
        # The idea had been withdrawn by the engine and this write brought it
        # back (a change even when the decision stayed the same).
        "brought_back": brought_back,
        "note": decision.note if decision is not None else None,
        "placed": week["placed"],
        "added_to_week": week["added"],
        "removed_from_week": week["removed"],
    }


# ---------------------------------------------------------------------------
# The week
# ---------------------------------------------------------------------------


async def _week_lineup(db: Any, ws: uuid.UUID, start: Any) -> Any:
    """The week asked for. This week, named either way ("current" or its date),
    is read through `current_lineup` so it carries last week's unrecorded topics
    (28-Sep); any other week is read as it stands."""
    if start == lineup_service.week_start_for(None):
        return await lineup_service.current_lineup(db, ws)
    return await lineup_service.ensure_lineup(db, ws, start)



class FormatPlanRequest(BaseModel):
    week_start: str
    expected_revision: int
    total: int = Field(ge=1, le=50)
    choices: dict[uuid.UUID, Literal["short", "medium", "regular"]] = Field(max_length=50)


@router.get("/format-plan")
async def format_plan(
    total: int = Query(50, ge=1, le=50),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        try:
            video_formats.require_owner(ws)
            week = await lineup_service.current_lineup(db, ws)
            payload = await video_formats.draft(db, ws, week, total)
            await db.commit()
            return payload
        except ServiceError as error:
            raise _http(error) from error


@router.post("/format-plan")
async def save_format_plan(
    body: FormatPlanRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        try:
            video_formats.require_owner(ws)
            week = await lineup_service.current_lineup(db, ws)
            if body.week_start != week.week_start.date().isoformat():
                raise lineup_service.LineupError("changed", "The week changed. Refresh this page.")
            added = await video_formats.apply(
                db, ws, week, body.expected_revision, body.total, body.choices
            )
            plans = [(cid, await auto_script.plan(db, ws, cid)) for cid in added or []]
            payload = await lineup_service.lineup_to_json(db, ws, week)
            await db.commit()
            # The topics the plan put in the week start their scripts, each at the
            # length chosen for it here.
            payload["scripts_started"] = [
                str(cid) for cid, plan in plans
                if plan is not None and auto_script.begin(sm, ws, cid, plan, by="ziv")
            ]
            return payload
        except ServiceError as error:
            await db.rollback()
            raise _http(error) from error
        except IntegrityError as error:
            await db.rollback()
            raise HTTPException(409, "A topic changed. Review the list again.") from error


@router.get("/format-results")
async def format_results(
    weeks_ago: int = Query(0, ge=0, le=52),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    from datetime import timedelta
    from tce.editorial.common import current_week_start

    async with open_session(sm) as db:
        try:
            return await video_formats.results(db, ws, current_week_start() - timedelta(weeks=weeks_ago))
        except ServiceError as error:
            raise _http(error) from error


@router.get("/weeks/{week}/lineup")
async def get_lineup(
    week: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    start = lineup_service.week_start_for(None if week in ("current", "this") else week)
    async with open_session(sm) as db:
        row = await _week_lineup(db, ws, start)
        payload = await lineup_service.lineup_to_json(db, ws, row)
        await db.commit()
        return payload


@router.post("/weeks/{week}/lineup")
async def add_to_lineup(
    week: str,
    body: AddToWeekRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    start = lineup_service.week_start_for(None if week in ("current", "this") else week)
    cid = _uuid(body.candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            candidate = await inbox_service.get_candidate(db, ws, cid)
            row = await _week_lineup(db, ws, start)
            listed = {i.candidate_id for i in await lineup_service.list_items(db, ws, row.id)}
            existing = await inbox_service.get_decision(db, ws, cid)
            item = await lineup_service.add_topic(
                db, ws, row, candidate, slot=body.slot, added_by="ziv"
            )
            # Adding to the week is itself a decision; keep the two in step, and
            # in the decision history, so a voice undo of an earlier decision
            # knows he chose it himself since.
            await inbox_service.decide(
                db, ws, cid, decision="this_week", decided_by="ziv"
            )
            await voice_agent.record_decision_change(
                db,
                ws,
                cid,
                before=existing.decision if existing is not None else None,
                after="this_week",
                by="ziv",
                week={
                    "added": cid not in listed,
                    "placed": {"slot": item.slot, "rank": item.rank},
                    "week_start": row.week_start.date().isoformat(),
                    "lineup_id": str(row.id),
                },
            )
            script_plan = await auto_script.plan(db, ws, cid)
            payload = await lineup_service.lineup_to_json(db, ws, row)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    script_started = (
        auto_script.begin(sm, ws, cid, script_plan, by="ziv") if script_plan is not None else False
    )
    return {
        "placed": {"slot": item.slot, "rank": item.rank},
        "lineup": payload,
        "script_started": script_started,
    }


@router.patch("/weeks/{week}/lineup")
async def patch_lineup(
    week: str,
    body: LineupPatchRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    if body.move is None and body.order is None:
        raise HTTPException(status_code=400, detail="a move or an order is required")
    start = lineup_service.week_start_for(None if week in ("current", "this") else week)
    async with open_session(sm) as db:
        try:
            row = await _week_lineup(db, ws, start)
            if body.move is not None:
                await lineup_service.move(
                    db,
                    ws,
                    row,
                    body.move,
                    expected_revision=body.expected_revision,
                    moved_by="ziv",
                )
            else:
                if (
                    body.expected_revision is not None
                    and body.expected_revision != row.revision
                ):
                    raise lineup_service.LineupError(
                        "conflict",
                        (
                            f"This week changed somewhere else (you had revision "
                            f"{body.expected_revision}, it is now {row.revision}). "
                            "Nothing was moved."
                        ),
                        status=409,
                        current_revision=row.revision,
                    )
                await lineup_service.apply_order(db, ws, row, body.order or [])
                row.revision += 1
                row.updated_by = "ziv"
            payload = await lineup_service.lineup_to_json(db, ws, row)
            await db.commit()
            return payload
        except ServiceError as error:
            raise _http(error) from error


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------


@router.post("/change-sets")
async def propose_change(
    body: ProposeRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Build a proposal. It changes nothing until it is applied."""
    target = _uuid(body.target_id, "target")
    thread = _uuid(body.thread_id, "thread") if body.thread_id else None
    operations = [
        change_service.OperationInput(
            op=op.op,
            field=op.field,
            after=op.after,
            rationale=op.rationale,
            depends_on=op.depends_on,
        )
        for op in body.operations
    ]
    async with open_session(sm) as db:
        try:
            change_set = await change_service.propose(
                db,
                ws,
                target_type=body.target_type,
                target_id=target,
                base_version=body.base_version,
                operations=operations,
                summary=body.summary,
                rationale=body.rationale,
                origin=body.origin,
                thread_id=thread,
                idempotency_key=body.idempotency_key,
            )
            ops = await change_service.load_operations(db, ws, change_set.id)
            payload = change_service.change_set_to_json(change_set, ops)
            await db.commit()
            return payload
        except ServiceError as error:
            raise _http(error) from error


@router.get("/change-sets/{change_set_id}")
async def get_change(
    change_set_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    csid = _uuid(change_set_id, "proposal")
    async with open_session(sm) as db:
        try:
            change_set = await change_service.get_change_set(db, ws, csid)
            ops = await change_service.load_operations(db, ws, csid)
            return change_service.change_set_to_json(change_set, ops)
        except ServiceError as error:
            raise _http(error) from error


@router.post("/change-sets/{change_set_id}/apply")
async def apply_change(
    change_set_id: str,
    body: ApplyRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    csid = _uuid(change_set_id, "proposal")
    accept = body.accept if body else None
    async with open_session(sm) as db:
        try:
            result = await change_service.apply(
                db, ws, csid, accept_seqs=accept, decided_by="ziv"
            )
            await db.commit()
            return result
        except ServiceError as error:
            # A conflict commits the `superseded` marking, so the proposal does
            # not sit there looking applicable when it no longer is.
            await db.commit()
            raise _http(error) from error


@router.post("/change-sets/{change_set_id}/reject")
async def reject_change(
    change_set_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    csid = _uuid(change_set_id, "proposal")
    async with open_session(sm) as db:
        try:
            change_set = await change_service.reject(db, ws, csid, decided_by="ziv")
            ops = await change_service.load_operations(db, ws, csid)
            payload = change_service.change_set_to_json(change_set, ops)
            await db.commit()
            return payload
        except ServiceError as error:
            raise _http(error) from error


@router.post("/versions/{target_type}/{target_id}/restore")
async def restore_version(
    target_type: str,
    target_id: str,
    body: RestoreRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    tid = _uuid(target_id, "target")
    async with open_session(sm) as db:
        try:
            result = await change_service.undo(
                db,
                ws,
                target_type=target_type,
                target_id=tid,
                to_version=body.to_version,
                decided_by="ziv",
            )
            await db.commit()
            return result
        except ServiceError as error:
            raise _http(error) from error


@router.post("/topics/{candidate_id}/brief")
async def edit_brief_block(
    candidate_id: str,
    body: EditBlockRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Save one block he typed himself, in one call.

    A diff sheet exists so an ASSISTANT cannot change his words without showing
    him. Making him review a sentence he just typed is ceremony, not safety - he
    is looking at it. So this proposes and applies in one step, which still
    writes a new immutable version and still leaves the old one restorable from
    History. Nothing about the audit trail is weaker; only the extra tap is gone.
    """
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        try:
            change_set = await change_service.propose(
                db,
                ws,
                target_type="candidate_brief",
                target_id=cid,
                base_version=body.base_version,
                operations=[
                    change_service.OperationInput(
                        op="set_field", field=body.field, after=body.value
                    )
                ],
                summary=f"Edit {body.field.replace('_', ' ')}",
                origin="quick_action",
            )
            if change_set.state == "invalid":
                issues = (change_set.validation or {}).get("issues") or []
                message = issues[0]["message"] if issues else "that cannot be saved"
                await db.commit()
                raise HTTPException(
                    status_code=400, detail={"code": "invalid", "message": message}
                )
            result = await change_service.apply(db, ws, change_set.id, decided_by="ziv")
            payload = await inbox_service.topic_room(db, ws, cid)
            await db.commit()
        except ServiceError as error:
            await db.commit()
            raise _http(error) from error
    return {"saved": True, "version": result["version"], "room": payload}


@router.get("/topics/{candidate_id}/history")
async def get_history(
    candidate_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    cid = _uuid(candidate_id, "topic")
    async with open_session(sm) as db:
        versions = await brief_service.list_versions(db, ws, cid)
        return {
            "candidate_id": candidate_id,
            "versions": [brief_service.brief_to_json(v) for v in versions],
        }


# ---------------------------------------------------------------------------
# Conversation
# ---------------------------------------------------------------------------


@router.post("/threads")
async def open_thread(
    body: ThreadRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Get or create the one thread for an object. The room uses the workspace id."""
    if body.context_type not in ("topic", "packet", "week", "recording", "room"):
        raise HTTPException(status_code=400, detail="unknown context type")
    # Only the room and the week are workspace-wide. Letting the others fall back
    # to the workspace id builds a thread pointing at an object that does not
    # exist, and the failure only shows up a minute later when the turn runs.
    if body.context_type in ("topic", "packet", "recording") and not body.context_id:
        raise HTTPException(
            status_code=400,
            detail=f"a {body.context_type} conversation needs a {body.context_type} id",
        )
    context_id = _uuid(body.context_id, "context") if body.context_id else ws
    async with open_session(sm) as db:
        try:
            thread = await conversation.ensure_thread(
                db, ws, context_type=body.context_type, context_id=context_id,
                label=body.label,
            )
            messages = await conversation.list_messages(db, ws, thread.id)
            payload = conversation.thread_to_json(thread, messages)
            await db.commit()
            return payload
        except ServiceError as error:
            raise _http(error) from error


@router.get("/threads/{thread_id}")
async def read_thread(
    thread_id: str,
    after: int = Query(0, ge=0),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    tid = _uuid(thread_id, "conversation")
    async with open_session(sm) as db:
        try:
            thread = await conversation.get_thread(db, ws, tid)
            messages = await conversation.list_messages(db, ws, tid, after=after)
            return conversation.thread_to_json(thread, messages)
        except ServiceError as error:
            raise _http(error) from error


@router.post("/threads/{thread_id}/messages")
async def post_message(
    thread_id: str,
    body: MessageRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Store his turn and queue the reply.

    Returns immediately with a `queued` assistant message. A turn runs on the
    desktop subscription worker at about one job a minute, so awaiting it inside
    the request would be a minute-long POST that a phone on mobile data drops.
    """
    tid = _uuid(thread_id, "conversation")
    async with open_session(sm) as db:
        try:
            thread = await conversation.get_thread(db, ws, tid)
            editor, assistant = await conversation.post_message(
                db, ws, thread, text=body.text, mode=body.mode
            )
            payload = {
                "thread_id": str(thread.id),
                "messages": [
                    conversation.message_to_json(editor),
                    conversation.message_to_json(assistant),
                ],
                "pending": True,
            }
            message_id = assistant.id
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error

    background.add_task(conversation.run_turn, sm, ws, tid, message_id)
    return payload


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


@router.get("/notifications/config")
async def notifications_config(
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """What the page needs to decide whether to offer notifications at all.

    Never returns an endpoint or its keys: those are a capability to push to his
    phone, and a read endpoint is not where they belong.
    """
    async with open_session(sm) as db:
        subscriptions = await notify.active_subscriptions(db, ws)
    return {
        "available": notify.push_available(),
        "public_key": notify.vapid_public_key(),
        "subscribed": len(subscriptions),
        "reason": (
            "" if notify.push_available()
            else "Push is not configured on this server yet."
        ),
    }


@router.post("/notifications/subscribe")
async def notifications_subscribe(
    body: SubscribeRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        try:
            await notify.subscribe(
                db, ws, endpoint=body.endpoint, p256dh=body.p256dh, auth=body.auth,
                user_agent=body.user_agent,
            )
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return {"subscribed": True}


@router.post("/notifications/unsubscribe")
async def notifications_unsubscribe(
    body: UnsubscribeRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        removed = await notify.unsubscribe(db, ws, endpoint=body.endpoint)
        await db.commit()
    return {"removed": removed}


# ---------------------------------------------------------------------------
# Script workshop
# ---------------------------------------------------------------------------


@router.get("/packets/{packet_id}/workshop")
async def get_workshop(
    packet_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Outline, full script, openings and post versions for one packet version."""
    pid = _uuid(packet_id, "script")
    async with open_session(sm) as db:
        try:
            state = await change_service.load_target(db, ws, "packet", pid)
        except ServiceError as error:
            raise _http(error) from error

        from sqlalchemy import select

        from tce.models.editorial import RecordingPacket

        result = await db.execute(
            select(RecordingPacket).where(
                RecordingPacket.workspace_id == ws, RecordingPacket.id == pid
            )
        )
        packet = result.scalar_one()
        versions = await list_packets(db, ws, packet.candidate_id)
        from tce.editorial import news_rules, status
        from tce.editorial.topic_video_details import length_details

        details = {}
        if news_rules.owner_policy(ws):
            cid = packet.candidate_id
            candidate = await inbox_service.get_candidate(db, ws, cid)
            request = (await status.packet_requests(db, ws, [cid])).get(cid)
            details["script_request"] = status.rewrite_request(request)
            details["on_the_way"] = cid in await inbox_service.taken_candidate_ids(db, ws, [cid])
            details.update(length_details(candidate, packet, {
                **details, "frozen_reason": state.frozen_reason or packet.status == "superseded",
            }))

    hooks = list(packet.hook_options or [])
    # Three at a time. Nine appended options is not a choice, it is a list to
    # scroll, and they were only ever added, never re-ranked.
    return {
        "packet_id": str(packet.id),
        "candidate_id": str(packet.candidate_id),
        "version": packet.version,
        "status": packet.status,
        "frozen_reason": state.frozen_reason,
        **details,
        "outline": list(packet.bullets or []),
        "script": list(packet.script_phrases or []),
        "beats": list(packet.beats or []) if packet.beats else [],
        "openings": {
            "shown": hooks[:3],
            "selected_hook_id": packet.selected_hook_id,
            "more_available": max(0, len(hooks) - 3),
        },
        "posts": {
            "facebook": packet.facebook_post,
            "linkedin": packet.linkedin_post,
        },
        "public_safety": packet.public_safety or {},
        "versions": [
            {"packet_id": str(v.id), "version": v.version, "status": v.status}
            for v in versions
        ],
    }


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------


class SettingsBody(BaseModel):
    videos_per_week: int | None = Field(
        default=None, ge=lineup_service.MIN_VIDEOS_PER_WEEK, le=lineup_service.MAX_VIDEOS_PER_WEEK
    )
    post_rules: str | None = None


def _settings_json(count: int, rules: str, ws: uuid.UUID) -> dict[str, Any]:
    from tce.production.publishing import DEFAULT_POST_RULES

    return {
        "videos_per_week": count,
        "min": lineup_service.MIN_VIDEOS_PER_WEEK,
        "max": lineup_service.week_limit(ws),
        "post_rules": rules,
        "post_rules_default": DEFAULT_POST_RULES,
    }


@router.get("/settings")
async def get_settings(
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """26-Sep: his Settings page - how many videos a week."""
    async with open_session(sm) as db:
        return _settings_json(
            await lineup_service.videos_per_week(db, ws), await lineup_service.post_rules(db, ws), ws
        )


@router.put("/settings")
async def put_settings(
    body: SettingsBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        try:
            if body.videos_per_week is not None:
                await lineup_service.set_videos_per_week(db, ws, body.videos_per_week)
            if body.post_rules is not None:
                await lineup_service.set_post_rules(db, ws, body.post_rules)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
        return _settings_json(
            await lineup_service.videos_per_week(db, ws), await lineup_service.post_rules(db, ws), ws
        )


@production_router.get("/library")
async def get_library(
    filter: str = Query("all"),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    async with open_session(sm) as db:
        try:
            return await library_service.list_library(db, ws, filter_key=filter)
        except ServiceError as error:
            raise _http(error) from error


@production_router.get("/library/top-posts")
async def get_library_top_posts(
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """17-Dec (Angel): the Library's top card on its own, so the page can check whether the
    three best videos changed without reading the whole Library again."""
    from tce.editorial.top_posts import top_posts

    async with open_session(sm) as db:
        return await top_posts(db, ws)


class ArchiveBody(BaseModel):
    archived: bool = True


@production_router.post("/recordings/{upload_id}/archive")
async def archive_recording(
    upload_id: str,
    body: ArchiveBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """27-Sep: "need to be able to archive". Out of the list, kept on the server."""
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            row = await library_service.set_archived(db, ws, uid, body.archived)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
        return {"upload_id": str(row.id), "archived": row.archived_at is not None}


@production_router.post("/recordings/{upload_id}/watched")
async def watched_recording(
    upload_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """1-Dec (QC call): he watched the edit (the page calls this after a few seconds of
    play). Newly recorded becomes Pending publishing, or Pending editing if a change of
    his is still being made. Only the first time counts; calling it again changes nothing."""
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            row = await library_service.mark_watched(db, ws, uid)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
        return {
            "upload_id": str(row.id),
            "watched": row.reviewed_at is not None,
            "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        }


class SendBackBody(BaseModel):
    # The last script line he said, as the team confirmed it: -1 for none. Left out,
    # the line read from the transcript is used.
    last_said_index: int | None = None
    continuity_note: str = Field(default="", max_length=500)
    full_retake: bool = False


@production_router.get("/recordings/{upload_id}/send-back")
async def send_back_preview(
    upload_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """25-Nov: the script and the line we think he stopped on, for the confirm sheet."""
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            return await continuation_service.preview(db, ws, uid)
        except ServiceError as error:
            raise _http(error) from error


@production_router.post("/recordings/{upload_id}/send-back")
async def send_back_recording(
    upload_id: str,
    body: SendBackBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """25-Nov: out of the Library, into the studio's "To continue recording" tab."""
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            row = await continuation_service.send_back(
                db, ws, uid, last_said_index=body.last_said_index,
                continuity_note=body.continuity_note, full_retake=body.full_retake
            )
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
        return {"upload_id": str(row.id), "continuation": row.continuation}


@production_router.post("/recordings/{upload_id}/take-back")
async def take_back_recording(
    upload_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """25-Nov: sent back by mistake; the video returns to the Library as it was."""
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            row = await continuation_service.take_back(db, ws, uid)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
        return {"upload_id": str(row.id), "continuation": row.continuation}


class RenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=400)


@production_router.post("/recordings/{upload_id}/title")
async def rename_recording(
    upload_id: str,
    body: RenameBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """12-Oct: a take recorded with no script starts as "Recording, 12 Oct"; he names it."""
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            row = await library_service.rename_recording(db, ws, uid, body.title)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
        return {"upload_id": str(row.id), "title": " ".join(body.title.split())[: library_service.TITLE_MAX]}


class CutReviewBody(BaseModel):
    render_ref: str = Field(min_length=1, max_length=24)
    outcome: Literal["accepted", "changes"]


def _reviewer(ws: uuid.UUID = Depends(require_private_workspace),
              x_tce_reviewer: str | None = Header(None),
              x_tce_editor_key: str | None = Header(None),
              authorization: str | None = Header(None)) -> str | None:
    # The owner proxy overwrites the incoming header with its Basic Auth login.
    if authorization or not x_tce_editor_key or str(ws) != str(settings.editor_default_workspace_id):
        return None
    if x_tce_reviewer and len(x_tce_reviewer) <= 80 and all(
        c.isascii() and (c.isalnum() or c in "-_.@") for c in x_tce_reviewer
    ):
        return x_tce_reviewer
    return None


@production_router.get("/cut-reviews")
async def cut_review_status(ws: uuid.UUID = Depends(require_private_workspace),
                            actor: str | None = Depends(_reviewer),
                            sm: Any = Depends(get_editorial_sessionmaker)):
    if not actor:
        return {"enabled": False}
    async with open_session(sm) as db:
        return {"enabled": True, "trial": await cut_reviews.summary(db, ws, "team-angel")}


@production_router.post("/recordings/{upload_id}/cut-review")
async def record_cut_review(upload_id: str, body: CutReviewBody,
                            ws: uuid.UUID = Depends(require_private_workspace),
                            actor: str | None = Depends(_reviewer),
                            sm: Any = Depends(get_editorial_sessionmaker)):
    if not actor:
        raise HTTPException(403, "A signed-in reviewer is required.")
    async with open_session(sm) as db:
        if not await cut_reviews.record(db, ws, _uuid(upload_id, "recording"), body.render_ref, actor, body.outcome):
            raise HTTPException(409, "Reopen the current checked edit before recording your review.")
        await db.commit()
        return {"saved": True, "trial": await cut_reviews.summary(db, ws, "team-angel")}


class ReviewNoteClass(BaseModel):
    classification: Literal["corrective", "creative", "meaning_change", "unclassified"]


@production_router.get("/recordings/{upload_id}/cut-review-notes")
async def get_cut_review_notes(upload_id: str, ws: uuid.UUID = Depends(require_private_workspace),
                               actor: str | None = Depends(_reviewer),
                               sm: Any = Depends(get_editorial_sessionmaker)):
    if not actor:
        raise HTTPException(403, "A signed-in reviewer is required.")
    async with open_session(sm) as db:
        return {"items": await cut_reviews.review_notes(db, ws, _uuid(upload_id, "recording"), actor)}


@production_router.patch("/recordings/{upload_id}/cut-review-notes/{note_id}")
async def classify_cut_review_note(upload_id: str, note_id: str, body: ReviewNoteClass,
                                   ws: uuid.UUID = Depends(require_private_workspace),
                                   actor: str | None = Depends(_reviewer),
                                   sm: Any = Depends(get_editorial_sessionmaker)):
    if not actor:
        raise HTTPException(403, "A signed-in reviewer is required.")
    async with open_session(sm) as db:
        found = await cut_reviews.classify(db, ws, _uuid(upload_id, "recording"), actor,
                                           _uuid(note_id, "note"), body.classification)
        if not found:
            raise HTTPException(404, "No matching note in your reviews for this recording.")
        await db.commit()
        return {"classification": body.classification, "trial": await cut_reviews.summary(db, ws, "team-angel")}


@production_router.post("/recordings/{upload_id}/edit-requests")
async def create_edit_request(
    upload_id: str,
    body: EditRequestBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
    reviewer: str | None = Depends(_reviewer),
) -> dict[str, Any]:
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            # 30-Sep: while he is giving notes on this video, a typed request is one more
            # note in that sitting, made with the others in one re-render. 1-Oct: while
            # that sitting's notes are being made it is refused (409), never run beside them.
            sitting = await library_service.sitting_for_typed_note(db, ws, uid)
            row = await library_service.create_edit_request(
                db,
                ws,
                uid,
                request=body.request,
                scope=body.scope,
                start_s=body.start_s,
                end_s=body.end_s,
                section_ref=body.section_ref,
                created_by="ziv",
                sitting=sitting,
            )
            payload = library_service.edit_request_to_json(row)
            payload["joined_sitting"] = str(sitting.id) if sitting is not None else None
            if sitting is None and isinstance(reviewer, str):
                await cut_reviews.record(db, ws, uid, body.render_ref, reviewer, "changes", [row], allow_previous=True)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    if sitting is not None:
        return payload
    # 25-Sep: TCE carries the request out itself, on the subscription worker.
    from tce.api.routers import production as production_routes

    production_routes.start_edit_request(row.id, ws, upload_id=uid)
    return payload


@production_router.get("/recordings/{upload_id}/edit-requests")
async def list_edit_requests(
    upload_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        rows = await library_service.list_edit_requests(db, ws, uid)
        return {
            "upload_id": upload_id,
            "requests": [library_service.edit_request_to_json(r) for r in rows],
        }


# ---------------------------------------------------------------------------
# Talk to the editor (30-Sep): one sitting of notes on an edited video
# ---------------------------------------------------------------------------


class TalkPin(BaseModel):
    # The paused second on the edit he is watching, read by the page, never a model.
    edit_s: float
    render_ref: str | None = None
    by: str = "ziv"


class TalkNotePatch(BaseModel):
    heard: str | None = None
    understood: str | None = None
    drop: bool = False


class TalkSubmit(BaseModel):
    check: str = ""
    by: str = "ziv"
    # The read-back's own as_of, sent with a spoken yes: a hold pinned after it is his
    # answer, not a note (library.submit).
    as_of: str | None = None


class TalkCommand(BaseModel):
    # His words on the hold that carried an instruction ("that's all, make it", "yes",
    # "scratch that"), as the call heard them; `keep` is the note it is about.
    said: str | None = Field(default=None, max_length=2000)
    keep: str | None = None


def _actor(by: str) -> str:
    if by not in ACTORS:
        raise HTTPException(status_code=400, detail=f"unknown actor {by}")
    return by


async def _sitting_payload(db, ws: uuid.UUID, sitting) -> dict[str, Any]:
    notes = await library_service.sitting_notes(db, ws, sitting.id)
    upload = await library_service.get_upload(db, ws, sitting.upload_id)
    return library_service.sitting_to_json(sitting, notes, upload)


@production_router.post("/recordings/{upload_id}/talk")
async def open_talk(
    upload_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Open a sitting on the edit, or return the one already open. 409 with what is
    running now while something else is editing the video."""
    from tce.api.routers import production as production_routes

    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        # A step whose process died is not "busy": say so first, like the other routes.
        await production_routes.reconcile_interrupted_uploads(db, ws)
        try:
            # 1-Oct review: whether a notes sheet was showing this video's sitting before
            # this open, read before the open refreshes its heartbeat. Without it a voice
            # test call could not tell, and pinned its test note into his sitting.
            was_active = await library_service.active_sitting(db, ws, uid) is not None
            sitting = await library_service.open_sitting(db, ws, uid, busy=production_routes.upload_busy)
            payload = await _sitting_payload(db, ws, sitting)
            payload["was_active"] = was_active
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


# What a made sitting can be going back from: its notes changed the video, or going back
# is under way right now.
_MADE_STATES = ("done", "needs_you")


@production_router.get("/recordings/{upload_id}/talk")
async def find_talk(
    upload_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Which sitting the editor's voice tools mean on this video (talk to the editor, step 7).

    Read only: it never opens a sitting and never touches its heartbeat. Only his notes
    sheet opens one (a brain that opened one on a call would gate the video for a sheet
    nobody has open). `live` is the sitting taking notes or making them, `made` the newest
    whose notes were made into a version (preferring one that can still be gone back
    from), each null when there is none.
    """
    from sqlalchemy import select

    from tce.models.editorial import TopicCandidate
    from tce.models.editorial_workspace import EditSession

    uid = _uuid(upload_id, "recording")
    async with open_session(sm) as db:
        try:
            upload = await library_service.get_upload(db, ws, uid)
        except ServiceError as error:
            raise _http(error) from error
        sittings = list(
            (
                await db.execute(
                    select(EditSession)
                    .where(EditSession.workspace_id == ws, EditSession.upload_id == upload.id)
                    .order_by(EditSession.created_at.desc())
                )
            ).scalars()
        )
        live = next((s for s in sittings if s.state in library_service.SITTING_LIVE_STATES), None)
        made_all = [s for s in sittings if s.state in _MADE_STATES]

        def going_back(s: Any) -> bool:
            return ((s.result or {}).get("undo") or {}).get("state") in ("queued", "rendering")

        made = next(
            (s for s in made_all if s.before or going_back(s)),
            made_all[0] if made_all else None,
        )
        title = None
        if upload.candidate_id is not None:
            title = (
                await db.execute(
                    select(TopicCandidate.title).where(
                        TopicCandidate.workspace_id == ws, TopicCandidate.id == upload.candidate_id
                    )
                )
            ).scalar_one_or_none()
        return {
            "upload_id": str(upload.id),
            "title": title or "(untitled recording)",
            "status": upload.status,
            # 3-Oct: what Jennifer's check found on the render he would be watching, and
            # her one line when she is holding the video.
            "check": library_service.qc_json(upload),
            "held": library_service.qc_hold(upload),
            # 18-Oct (T-13809): a first cut the meaning check blocked, with no edit to
            # open a sitting on: the voice tool settles it from here.
            "meaning_hold": library_service.meaning_hold(upload),
            "live": await _sitting_payload(db, ws, live) if live is not None else None,
            "made": await _sitting_payload(db, ws, made) if made is not None else None,
        }


@production_router.get("/talk/{session_id}")
async def get_talk(
    session_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """The sitting and its notes. The sheet polls this while a note is listening; each
    read is also its heartbeat."""
    sid = _uuid(session_id, "sitting")
    async with open_session(sm) as db:
        try:
            sitting = await library_service.get_sitting(db, ws, sid, seen=True)
            payload = await _sitting_payload(db, ws, sitting)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


@production_router.post("/talk/{session_id}/close")
async def close_talk(
    session_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Nobody is giving notes in this sitting any more (the voice test call is done
    with it): it closes, so nothing joins it. 409 while a note waits there."""
    sid = _uuid(session_id, "sitting")
    async with open_session(sm) as db:
        try:
            sitting = await library_service.close_sitting(db, ws, sid)
            payload = await _sitting_payload(db, ws, sitting)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


@production_router.post("/talk/{session_id}/notes")
async def pin_talk_note(
    session_id: str,
    body: TalkPin,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """The pin: the paused second, stored at once with no model asked anything."""
    sid = _uuid(session_id, "sitting")
    by = _actor(body.by)
    async with open_session(sm) as db:
        try:
            note = await library_service.pin_note(
                db, ws, sid, edit_s=body.edit_s, render_ref=body.render_ref, by=by
            )
            payload = {
                "note_id": str(note.id),
                "edit_s": note.start_s,
                "source_s": note.source_s,
                "clock": library_service.clock(note.start_s or 0.0),
                "note": library_service.edit_request_to_json(note),
            }
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


@production_router.patch("/talk/{session_id}/notes/{note_id}")
async def patch_talk_note(
    session_id: str,
    note_id: str,
    body: TalkNotePatch,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """His words (heard), the editor's reading (understood), or taking it back (drop)."""
    sid = _uuid(session_id, "sitting")
    nid = _uuid(note_id, "note")
    async with open_session(sm) as db:
        try:
            note = await library_service.update_note(
                db, ws, sid, nid, heard=body.heard, understood=body.understood, drop=body.drop
            )
            payload = library_service.edit_request_to_json(note)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


@production_router.get("/talk/{session_id}/moment")
async def talk_moment(
    session_id: str,
    note: str | None = Query(None),
    at: float | None = Query(None, ge=0),
    window: float = Query(8.0, ge=1, le=60),
    rules: bool = Query(False),
    said: str | None = Query(None, max_length=2000),
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """What the voice's backend needs to understand one note: the one named, else the
    hold whose words are `said` (his words, as the call heard them). Waits a few
    seconds for a note whose words are not saved yet."""
    from tce.api.routers import production as production_routes

    sid = _uuid(session_id, "sitting")
    nid = _uuid(note, "note") if note else None

    async def marks_for(upload, keep):
        return await production_routes.word_marks_for(upload.storage_path, list(upload.transcript or []), keep)

    async with open_session(sm) as db:
        try:
            return await library_service.moment(
                db, ws, sid, note_id=nid, at=at, window=window, rules=rules, marks_for=marks_for, said=said
            )
        except ServiceError as error:
            raise _http(error) from error


@production_router.post("/talk/{session_id}/command")
async def talk_command(
    session_id: str,
    body: TalkCommand,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """A hold that carried an instruction to the editor, not a note ("that's all, make
    it", "yes", "no, I meant...", "scratch that", "go back"): taken back, so it is never
    read back or made as a note. `taken` is that hold, or null when none was."""
    sid = _uuid(session_id, "sitting")
    keep = _uuid(body.keep, "note") if body.keep else None
    async with open_session(sm) as db:
        try:
            taken = await library_service.take_command(db, ws, sid, said=body.said, keep=keep)
            payload = {"taken": library_service.edit_request_to_json(taken) if taken is not None else None}
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


@production_router.get("/talk/{session_id}/submit")
async def talk_submit_preview(
    session_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """The read-back he hears before anything renders, and its check code. 409 while
    something else is editing the video, or once it changed under the notes."""
    from tce.api.routers import production as production_routes

    sid = _uuid(session_id, "sitting")
    async with open_session(sm) as db:
        try:
            payload = await library_service.submit_preview(db, ws, sid, busy=production_routes.upload_busy)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    return payload


@production_router.post("/talk/{session_id}/submit")
async def talk_submit(
    session_id: str,
    body: TalkSubmit,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
    reviewer: str | None = Depends(_reviewer),
) -> dict[str, Any]:
    """He said yes to the read-back: one job reads every note, then one render. The
    check must be the read-back's own, so a yes never makes notes he did not hear."""
    from tce.api.routers import production as production_routes

    sid = _uuid(session_id, "sitting")
    by = _actor(body.by)
    async with open_session(sm) as db:
        try:
            sitting, preview = await library_service.submit(
                db, ws, sid, check=body.check, by=by, busy=production_routes.upload_busy, as_of=body.as_of
            )
            payload = await _sitting_payload(db, ws, sitting)
            payload["read_back"] = preview["read_back"]
            if isinstance(reviewer, str):
                notes = await library_service.sitting_notes(db, ws, sitting.id)
                await cut_reviews.record(db, ws, sitting.upload_id, sitting.render_ref, reviewer,
                                         "changes", [n for n in notes if n.state != "rejected"])
            await db.commit()
        except ServiceError as error:
            if getattr(error, "code", "") == "changed" and body.as_of:
                # The holds taken as his answer stay taken back: the new read-back he
                # hears must not read his "yes" out as a note (1-Oct final review).
                await db.commit()
            raise _http(error) from error
    production_routes.start_talk_session(sid, ws)
    return payload


@production_router.get("/talk/{session_id}/undo")
async def talk_undo_preview(
    session_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """What going back would do ("Put back the version from before your 3 notes. One
    re-render."), or why it cannot be done now. Nothing changes."""
    from tce.api.routers import production as production_routes

    sid = _uuid(session_id, "sitting")
    async with open_session(sm) as db:
        try:
            return await library_service.undo_preview(db, ws, sid, busy=production_routes.upload_busy)
        except ServiceError as error:
            raise _http(error) from error


@production_router.post("/talk/{session_id}/undo")
async def talk_undo(
    session_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Put back the version from before this sitting's notes, then one re-render. 409
    with the reason when the video changed since, or something is editing it now."""
    from tce.api.routers import production as production_routes

    sid = _uuid(session_id, "sitting")
    async with open_session(sm) as db:
        try:
            sitting = await library_service.start_undo(db, ws, sid, busy=production_routes.upload_busy)
            payload = await _sitting_payload(db, ws, sitting)
            await db.commit()
        except ServiceError as error:
            raise _http(error) from error
    production_routes.start_talk_undo(sid, ws)
    return payload
