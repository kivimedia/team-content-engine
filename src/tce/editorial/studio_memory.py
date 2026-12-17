"""Bounded, read-only editorial context for the owner's creative voice calls."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.models.editorial import EditorialFeedback, TopicCandidate
from tce.models.editorial_workspace import TopicDecision


def _excerpt(value: str | None, limit: int = 135) -> str:
    # No links, addresses, access codes or long tokens in a possible spoken callback.
    text = " ".join((value or "").split())
    text = re.sub(r"(?i)https?://\S+|\S+@\S+\.\S+|\b[\w-]{32,}\b", "[private]", text)
    text = re.sub(r"(?i)\b(?:password|token|secret|bearer|api[_ ]?key)\b.*", "[private]", text)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _scope(row: EditorialFeedback) -> str:
    # Match the editorial selector. A rejected framing doesn't veto its source.
    if row.kind == "wording":
        return "wording"
    if row.kind == "angle" or row.rating == "change_angle":
        return "angle"
    if row.kind == "approve" or row.rating == "publish":
        return "source_positive"
    if row.kind == "gate_reject" or row.rating == "not_for_me":
        return "source_negative"
    return "note"


async def studio_memory(
    db: AsyncSession, ws: uuid.UUID, topic: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Exact topic first, then recent taste. No transcript, private source or generated lesson."""
    priority = [] if topic is None else [(TopicCandidate.id == topic).desc()]
    preferences: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    rows = await db.execute(
        select(EditorialFeedback, TopicCandidate.title)
        .join(TopicCandidate, TopicCandidate.id == EditorialFeedback.candidate_id)
        .where(EditorialFeedback.workspace_id == ws, TopicCandidate.workspace_id == ws)
        .order_by(*priority, EditorialFeedback.preference_version.desc(), EditorialFeedback.id)
        .limit(40)
    )
    seen: set[tuple[uuid.UUID, str]] = set()
    for feedback, title in rows:
        scope = _scope(feedback)
        # A later correction supersedes an older reaction in the same lane.
        key = (feedback.candidate_id, scope.split("_")[0])
        if key in seen:
            continue
        seen.add(key)
        note = _excerpt(feedback.note)
        if scope == "note" and not note:
            continue
        preferences.append({
            "title": _excerpt(title, 86), "scope": scope, "note": note,
            "this_topic": topic == feedback.candidate_id,
            "version": feedback.preference_version,
        })
        if len(preferences) == 4:
            break

    # Current decisions, never the historical change log. Undo and restore take effect at once.
    states = await db.execute(
        select(TopicDecision, TopicCandidate.title)
        .join(TopicCandidate, TopicCandidate.id == TopicDecision.candidate_id)
        .where(
            TopicDecision.workspace_id == ws, TopicCandidate.workspace_id == ws,
            TopicDecision.decision.is_not(None),
        )
        .order_by(*priority, TopicDecision.decided_at.desc().nulls_last(), TopicDecision.id)
        .limit(4)
    )
    for decision, title in states:
        decisions.append({
            "title": _excerpt(title, 86), "decision": decision.decision,
            "note": _excerpt(decision.note), "this_topic": topic == decision.candidate_id,
        })
    return {"preferences": preferences, "decisions": decisions}
