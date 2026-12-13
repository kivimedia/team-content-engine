"""Save one requested pitch and return the topic to the owner for review."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial import briefs, inbox, lineup, news_rules, packets, voice_agent
from tce.editorial.common import ORIGIN_OWNER_OVERRIDE
from tce.models.editorial import TopicCandidate
from tce.models.editorial_workspace import TopicDecision


async def apply_revision(
    db: AsyncSession,
    ws: uuid.UUID,
    cid: uuid.UUID,
    *,
    request_id: str,
    lesson: str,
    public_angle: str,
    title: str | None = None,
) -> bool:
    """Apply a fresh result once. The caller owns the transaction and any retry."""
    if not news_rules.owner_policy(ws) or not request_id:
        return False
    if (
        not isinstance(lesson, str)
        or not lesson.strip()
        or not isinstance(public_angle, str)
        or not public_angle.strip()
    ):
        return False
    if title is not None and (not isinstance(title, str) or not title.strip() or len(title) > 300):
        return False

    # Re-read both sides under lock. A phone edit, a new click or Undo
    # while the writer was running wins over its saved input.
    await db.flush()
    pair = (
        await db.execute(
            select(TopicCandidate, TopicDecision)
            .join(TopicDecision, TopicDecision.candidate_id == TopicCandidate.id)
            .where(
                TopicCandidate.workspace_id == ws,
                TopicCandidate.id == cid,
                TopicCandidate.status.in_(("selected", "proposed")),
                TopicCandidate.origin.notin_(inbox.HIDDEN_ORIGINS),
                TopicDecision.workspace_id == ws,
                TopicDecision.decision == "improve",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if pair is None:
        return False
    candidate, decision = pair
    gates = dict(candidate.gates or {})
    request = gates.get("_pitch_request")
    before = {
        "title": candidate.title,
        "lesson": candidate.lesson,
        "public_angle": candidate.public_angle,
    }
    expected = {**before, "id": request_id, "note": decision.note}
    if not isinstance(request, dict) or request.get("state") not in ("research", "writing", "script"):
        return False
    if any(k not in request or request[k] != v for k, v in expected.items()):
        return False
    history = gates.get("_pitch_revisions", [])
    if not isinstance(history, list) or any(
        r.get("request_id") == request_id for r in history if isinstance(r, dict)
    ):
        return False
    if " ".join(lesson.split()).casefold() == " ".join(candidate.lesson.split()).casefold():
        return False

    # The same eligibility rules as Needs review. A selected script may exist.
    # A take, even one still arriving, means recording has already started.
    current = await briefs.latest_version(db, ws, cid)
    brief = dict(current.brief or {}) if current else briefs.seed_brief(candidate)
    if not briefs.is_inbox_eligible(brief):
        return False
    if (
        await lineup.taken_candidate_ids(db, ws, [cid])
        or await lineup.filmed_candidate_ids(db, ws, [cid])
        or await lineup.on_the_way_candidate_ids(db, ws, [cid])
    ):
        return False

    # Keep a verified title he accepted, a title he supplied himself or a
    # topic block he edited separately. Existing scripts remain independent.
    protected = (
        gates.get("_title_acceptances")
        or candidate.origin == ORIGIN_OWNER_OVERRIDE
        or brief.get("topic") != candidate.title
    )
    changes = {"lesson": lesson.strip(), "public_angle": public_angle.strip()}
    if title is not None and not protected:
        changes["title"] = title.strip()
    safety = await packets.scan_packet_safety(db, ws, changes, candidate_id=cid)
    if not safety.get("checked") or safety.get("status") != "clean":
        return False

    # Only replace blocks that still mirror the original candidate. Once a
    # room exists its versions are immutable, including his own CTA and notes.
    if current:
        updated = dict(brief)
        for attr, block in (
            ("lesson", "big_idea"),
            ("public_angle", "distinctive_perspective"),
            ("title", "topic"),
        ):
            if attr in changes and brief.get(block) == before[attr]:
                updated[block] = changes[attr]
        if updated != brief:
            await briefs.write_version(
                db,
                ws,
                cid,
                brief=updated,
                parent_version=current.version,
                origin="change_set",
                created_by="tce",
                note="Revised the pitch for review.",
            )

    now = datetime.now(UTC).replace(tzinfo=None)
    gates["_pitch_revisions"] = [
        *history,
        {**before, "updated_at": now.isoformat(), "request_id": request_id},
    ]
    del gates["_pitch_request"]
    candidate.gates = gates
    for field, value in changes.items():
        setattr(candidate, field, value)

    # Clearing the decision (rather than deleting it) preserves his note and
    # remembered place. Record a system transition, never a decision by him.
    decision.previous_decision = "improve"
    decision.decision = None
    decision.decided_by = "tce"
    decision.decided_at = now
    await voice_agent.record_decision_change(db, ws, cid, before="improve", after=None, by="tce")
    await db.flush()
    return True
