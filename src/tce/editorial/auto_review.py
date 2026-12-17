"""Screen the owner's review queue and send weak pitches through the normal writer."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select

from tce.editorial import (
    briefs,
    inbox,
    lineup,
    news_rules,
    pitch_prompt,
    pitch_work,
    status,
    voice_agent,
)
from tce.editorial.common import ORIGIN_OWNER_OVERRIDE, open_session
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import IdeaResearch, TopicDecision, WeeklyLineupItem
from tce.models.recording_session import RecordingSession

log = structlog.get_logger()

# Do not require a particular language or an assigned hook. A missing example,
# vague filler and a repeated headline are independently actionable.
_FILLER = re.compile(
    r"\b(?:take a position|the lesson behind|actionable insights?|talk about this|"
    r"share your thoughts|provide value|tips and tricks|stay tuned)\b",
    re.I,
)
_VISUAL = re.compile(
    r"\b(?:side.by.side|split.screen|on.screen|screenshot|highlight|circle|cross out|"
    r"point to|overlay|zoom|cut to|compare|screen|reveal|clip|example|demo(?:nstrat\w*)?|"
    r"sample|mock|made.up|inbox|spreadsheet|table|checklist|proposal|calendar|form|"
    r"script|document|receipt|columns?|rows?|buttons?|menus?|cards?|boxes|timeline|"
    r"video|recordings?|transcripts?)\b",
    re.I,
)
_NARRATION = re.compile(
    r"\b(?:Ziv (?:walks through|tells|explains|describes|admits|shares|presents|"
    r"contrasts|talks about|outlines|recaps|teaches|illustrates)|Ziv['\u2019]s (?:diagnosis|advice|"
    r"reframe|view|answer)|(?:have|ask|let) (?:Ziv|the (?:speaker|owner|presenter)) |"
    r"(?:the (?:speaker|presenter)|you) should (?:say|tell|explain|talk about)|"
    r"(?:tell|explain to) (?:the |your )?(?:viewer|audience)s?)\b",
    re.I,
)


def _repeats(lesson, angle):
    def keywords(value):
        return {word for word in pitch_prompt._words(value) if len(word) > 3}

    left, right = keywords(lesson), keywords(angle)
    return len(left & right) >= max(4, 0.65 * min(len(left), len(right)))


def _weakness(candidate):
    title, lesson, angle = (
        " ".join((value or "").split())
        for value in (candidate.title, candidate.lesson, candidate.public_angle)
    )
    if len(title) > 120:
        return "long_title"
    if len(title) < 10 or len(lesson) < 50:
        return "thin_pitch"
    if len(angle) < 35 or len({v.casefold() for v in (title, lesson, angle)}) < 3:
        return "missing_example"
    pitch = " ".join((title, lesson, angle))
    if _FILLER.search(pitch) or pitch_prompt._WEAK.search(pitch):
        return "generic_or_jargon"
    if _NARRATION.search(lesson):
        return "narration"
    if not _VISUAL.search(angle):
        if _NARRATION.search(angle):
            return "narration"
        if _repeats(lesson, angle):
            return "missing_example"
    return None


def _reason(c, decision, now):
    if c.status != "proposed" or c.origin in inbox.HIDDEN_ORIGINS:
        return None
    if c.expires_at and c.expires_at <= now:
        return None
    request = pitch_work.request_for(c)
    if decision and decision.decision == "improve":
        if not request:
            return "unfinished_request"
        if request.get("state") not in ("failed", "script_failed"):
            return None
        if not pitch_work._matches_input(c, decision, request):
            return None
        # At most one extra hourly try after the worker's own repair cycle.
        if request.get("hourly_retry"):
            return None
        if request.get("last_hourly_start", "") > (now - timedelta(hours=1)).isoformat():
            return None
        return "retry"
    if request or decision or (c.gates or {}).get("_pitch_revisions"):
        return None
    if c.origin == ORIGIN_OWNER_OVERRIDE or (c.editor_notes or "").strip() not in (
        "",
        "From your recent calls",
        "From your recent commits",
    ):
        return None
    return _weakness(c)


async def _busy(db, ws, ids):
    """Include takes on the phone, unfinished recording sessions and work in flight."""
    if not ids:
        return set()
    busy = await lineup.filmed_candidate_ids(db, ws, ids)
    busy.update(await lineup.taken_candidate_ids(db, ws, ids))
    busy.update(await lineup.on_the_way_candidate_ids(db, ws, ids))
    for model, condition in (
        (WeeklyLineupItem, WeeklyLineupItem.status != "dropped"),
        (RecordingSession, RecordingSession.status.in_(voice_agent.TAKE_IN_PROGRESS)),
        (IdeaResearch, IdeaResearch.state == "running"),
    ):
        busy.update(
            await db.scalars(
                select(model.candidate_id).where(
                    model.workspace_id == ws, model.candidate_id.in_(ids), condition
                )
            )
        )
    pending = await status.packet_requests(db, ws, ids)
    busy.update(
        cid
        for cid in ids
        if status.is_running(ws, "packet", str(cid)) or pending.get(cid, {}).get("pending")
    )
    return busy


def _can_rewrite(c, packet):
    request = pitch_work.request_for(c)
    if "base_script" in request and request["base_script"] != pitch_work._signature(packet):
        return False
    if not packet:
        return True
    safety = packet.public_safety or {}
    return (
        packet.status in ("ready", "exported")
        and bool(packet.script_phrases)
        and safety.get("checked") is True
        and safety.get("status") == "clean"
    )


async def _screen(db, ws, now):
    # Use the inbox's own visibility rules. Do not run against hidden or
    # unconnected content, other workspace rows, or just the first page.
    candidates = list(
        await db.scalars(
            select(TopicCandidate)
            .where(
                TopicCandidate.workspace_id == ws,
                TopicCandidate.status == "proposed",
                TopicCandidate.origin.notin_(inbox.HIDDEN_ORIGINS),
            )
            .order_by(
                TopicCandidate.rank.is_(None), TopicCandidate.rank, TopicCandidate.created_at.desc()
            )
        )
    )
    ids = [c.id for c in candidates]
    decisions = await inbox._decisions_for(db, ws, ids)
    stored = await inbox._briefs_for(db, ws, ids)
    busy = await _busy(db, ws, ids)
    latest = {}
    for packet in await db.scalars(
        select(RecordingPacket)
        .where(
            RecordingPacket.workspace_id == ws,
            RecordingPacket.candidate_id.in_(ids),
            RecordingPacket.status != "superseded",
        )
        .order_by(RecordingPacket.version.desc())
    ):
        latest.setdefault(packet.candidate_id, packet)
    inspected, eligible = 0, []
    for c in candidates:
        decision = decisions.get(c.id)
        if not (inbox._matches("best", c, decision) or inbox._matches("improve", c, decision)):
            continue
        if not briefs.is_inbox_eligible(stored.get(c.id) or briefs.seed_brief(c)):
            continue
        inspected += 1
        reason = _reason(c, decision, now)
        if reason and c.id not in busy and _can_rewrite(c, latest.get(c.id)):
            eligible.append((c.id, reason))
    # Pending owner requests first. Keep inbox rank within each group.
    eligible.sort(key=lambda item: item[1] not in ("retry", "unfinished_request"))
    return inspected, eligible


async def _start(db, ws, cid, reason, now):
    # Re-read under lock. An intervening human decision or edit always wins.
    c = await db.scalar(
        select(TopicCandidate)
        .where(TopicCandidate.workspace_id == ws, TopicCandidate.id == cid)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if not c:
        return False
    decision = await db.scalar(
        select(TopicDecision)
        .where(TopicDecision.workspace_id == ws, TopicDecision.candidate_id == cid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if _reason(c, decision, now) != reason or cid in await _busy(db, ws, [cid]):
        return False
    brief = await briefs.latest_version(db, ws, cid)
    if not briefs.is_inbox_eligible(brief.brief if brief else briefs.seed_brief(c)):
        return False
    packet = await pitch_work.current_script(db, ws, cid)
    if not _can_rewrite(c, packet):
        return False
    if not decision:
        decision = await inbox.decide(db, ws, cid, decision="improve", decided_by="tce")
        await voice_agent.record_decision_change(
            db, ws, cid, before=None, after="improve", by="tce"
        )
    if not await pitch_work.retry_script(db, c, decision):
        research = IdeaResearch(
            workspace_id=ws,
            candidate_id=cid,
            requested_by="tce",
            state="done",
            evidence=await voice_agent.gather_evidence(db, ws, c),
            web_status="skipped",
            finished_at=now,
        )
        db.add(research)
        await db.flush()
        await pitch_work.start(db, c, decision, research)
        await db.flush()
        # Keep the decision, evidence and subscription job in one transaction.
        # A queue failure must leave the idea visible where the owner put it.
        await pitch_work._advance(db, ws, cid)
    active = pitch_work.request_for(c)
    if active.get("state") not in ("writing", "script"):
        raise ValueError("No writing job could be prepared.")
    pitch_work._set(c, active, hourly_retry=reason == "retry", last_hourly_start=now.isoformat())
    await db.commit()
    return True


async def run_hourly(sm, ws: uuid.UUID, *, preview=False, limit=3, now=None) -> dict:
    """Return IDs and counts only. A preview never queues work or writes decisions."""
    summary = dict(
        inspected=0, eligible=0, selected=[], started=[], skipped=0, failed=[], reasons={}
    )
    if not news_rules.owner_policy(ws):
        return summary
    now = now or datetime.now(UTC)
    if now.tzinfo is not None:
        now = now.astimezone(UTC).replace(tzinfo=None)
    async with open_session(sm) as db:
        inspected, eligible = await _screen(db, ws, now)
    selected = eligible[: max(0, limit)]
    summary.update(
        inspected=inspected,
        eligible=len(eligible),
        selected=[str(cid) for cid, _ in selected],
        skipped=inspected - len(selected),
        reasons=dict(Counter(reason for _, reason in eligible)),
    )
    if not preview:
        summary["selected"] = []
        for cid, reason in eligible:
            if len(summary["started"]) >= limit:
                break
            summary["selected"].append(str(cid))
            try:
                async with open_session(sm) as db:
                    if await _start(db, ws, cid, reason, now):
                        summary["started"].append(str(cid))
            except Exception as exc:
                summary["failed"].append(str(cid))
                log.warning(
                    "auto_review.enqueue_failed", candidate_id=str(cid), error=type(exc).__name__
                )
        summary["skipped"] = inspected - len(summary["started"]) - len(summary["failed"])
    return summary
