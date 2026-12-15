"""Weekly format suggestions for the owner's evidence-backed recording list."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from tce.editorial import dedupe, inbox, lineup, news_rules
from tce.models.editorial import TopicCandidate
from tce.models.editorial_workspace import WeeklyLineup

TARGETS = {"short": 30, "medium": 10, "regular": 10}
FORMAT_KEY = "_video_format"


def normalize_format(value: object) -> str:
    """Use stable keys across the editor, conversational tools and the writer."""
    if isinstance(value, str):
        key = " ".join(value.casefold().replace("-", " ").split())
        key = key.removesuffix(" length")
        key = {
            "super short": "short", "supershort": "short", "1m": "medium",
            "1 min": "medium", "1 minute": "medium", "one minute": "medium",
        }.get(key, key)
        if key in TARGETS:
            return key
    raise ValueError("Choose short, medium or regular.")


def normalize_formats(value: object) -> list[str]:
    """An empty filter means any length. Never widen a bad filter silently."""
    if value is None or (isinstance(value, str) and value.strip().lower() in ("", "any", "all")):
        return []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)):
        raise ValueError("Choose one or more video lengths.")
    return list(dict.fromkeys(normalize_format(part) for part in value))


def assignment(candidate: TopicCandidate) -> str | None:
    value = (candidate.gates or {}).get(FORMAT_KEY)
    return value if isinstance(value, str) and value in TARGETS else None


def assign(candidate: TopicCandidate, kind: str | None) -> None:
    gates = dict(candidate.gates or {})
    if kind is None:
        gates.pop(FORMAT_KEY, None)
    else:
        gates[FORMAT_KEY] = normalize_format(kind)
    candidate.gates = gates


async def editable_topic(db, ws, cid, *, saving=False):
    """Recheck the durable state under the same row lock used by the packet writer."""
    from tce.editorial import status, voice_agent

    require_owner(ws)
    candidate = await db.scalar(select(TopicCandidate).where(
        TopicCandidate.workspace_id == ws, TopicCandidate.id == cid,
        TopicCandidate.origin.notin_(inbox.HIDDEN_ORIGINS),
    ).with_for_update().execution_options(populate_existing=True))
    if candidate is None:
        raise lineup.LineupError("not_found", "That topic is unavailable.", status=404)
    if candidate.status in ("withdrawn", "published", "recorded", "rejected") or (
        await voice_agent.take_in_progress(db, ws, cid) is not None
        or cid in await inbox.taken_candidate_ids(db, ws, [cid])
        or cid in await inbox.filmed_candidate_ids(db, ws, [cid])
    ):
        raise lineup.LineupError("locked", "This topic is closed or has a recording.")
    decision = await inbox.get_decision(db, ws, cid)
    if decision and decision.decision == "improve":
        raise lineup.LineupError("pitch_pending", "The pitch is being revised. Wait for the new version.")
    if not saving and (
        status.is_running(ws, "packet", str(cid))
        or ((await status.packet_requests(db, ws, [cid])).get(cid) or {}).get("pending")
    ):
        raise lineup.LineupError("pending", "A script is already being written for this topic.")
    return candidate


def resize_header(candidate, packet, kind: str) -> str:
    """Carry a replayable, non-sensitive target and edit guard in a subscription job."""
    from tce.editorial.voice_agent import _script_values

    state = [str(candidate.id), assignment(candidate), candidate.title, candidate.lesson,
             candidate.public_angle, str(packet.id), packet.version, _script_values(packet)]
    digest = hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()
    return f"RESIZE {normalize_format(kind)} {digest}"


def remember_version(candidate, packet, kind):
    """Keep the format for every version at a length transition, including untagged."""
    history = dict((candidate.gates or {}).get("_length_versions") or {})
    history[str(packet.version)] = kind
    candidate.gates = {**(candidate.gates or {}), "_length_versions": history}


def version_length(candidate, packet):
    history = (candidate.gates or {}).get("_length_versions") or {}
    for version in sorted(map(int, history), reverse=True):
        if version <= packet.version:
            return history[str(version)]
    return history[str(min(map(int, history)))] if history else assignment(candidate)


def preference(candidate: TopicCandidate) -> tuple[str, str]:
    """A recording suggestion, never a claim about a saved video's length."""
    words = " ".join([candidate.title or "", candidate.lesson or "", candidate.public_angle or ""]).lower()
    if re.search(r"\b(trade.?offs?|journey|story|behind the scenes|over time|months|years|timeline|retrospective)\b", words):
        return "regular", "Keep the context, the turning point and what changed."
    if re.search(r"\b(steps?|compare|versus|vs|diagnose|framework|workflow|process|checklist|example|when to|how to|unless|instead of|if .+ then)\b", words):
        return "medium", "Walk through the decision with an example and test an exception."
    if len((candidate.lesson or "").split()) > 42:
        return "regular", "Give this explanation space for its evidence and limits."
    return "short", "Show one change the viewer can try today. End on the result."


def split_targets(total: int) -> dict[str, int]:
    # Allocate the final partial group one slot at a time for exact totals.
    cycle = ("short", "medium", "short", "regular", "short")
    return {key: (total // 5) * cycle.count(key) + cycle[:total % 5].count(key)
            for key in TARGETS}


def require_owner(ws: uuid.UUID) -> None:
    if not news_rules.owner_policy(ws):
        raise lineup.LineupError("unavailable", "This planner is unavailable.", status=404)


def allocate(ideas, occupied, targets):
    """Keep the best matches for each length before filling any open places."""
    left = {key: max(0, count - occupied[key]) for key, count in targets.items()}
    suggestions = {}
    for candidate in ideas:
        saved = assignment(candidate)
        if saved and left[saved]:
            suggestions[candidate.id] = (saved, "Your saved length for this topic.")
            left[saved] -= 1
    for candidate in ideas:
        if assignment(candidate):
            continue
        kind, why = preference(candidate)
        if left[kind]:
            suggestions[candidate.id] = (kind, why)
            left[kind] -= 1
    for candidate in ideas:
        if candidate.id in suggestions or assignment(candidate):
            continue
        kind = max(left, key=left.get)
        if left[kind] == 0:
            break
        suggestions[candidate.id] = (kind, {
            "short": "Take just one action from this idea and show the difference.",
            "medium": "Teach it with a worked example, then show how to check the result.",
            "regular": "Use the full story to show where this advice stops working.",
        }[kind])
        left[kind] -= 1
    return suggestions


async def draft(db, ws, week, total: int) -> dict[str, Any]:
    """Review only. The pool is the same eligible inbox the creator can see."""
    require_owner(ws)
    if total < 1 or total > sum(TARGETS.values()):
        raise lineup.LineupError("bad_count", "Choose between 1 and 50 videos.", status=400)
    targets = split_targets(total)
    data = await lineup.lineup_to_json(db, ws, week)
    planned = {uuid.UUID(r["candidate_id"]): r for r in data["primary"]}
    listed = set(planned) | {uuid.UUID(r["candidate_id"]) for r in data["reserve"]}
    page = await inbox.list_topics(db, ws, filter_key="best", limit=200, offset=0)
    pool = [uuid.UUID(t["candidate_id"]) for t in page["topics"]
            if not t["has_script"] and not t.get("decision") and uuid.UUID(t["candidate_id"]) not in listed]
    rows = await lineup._candidates_by_id(db, ws, list(listed) + pool)
    occupied = dict.fromkeys(TARGETS, 0)
    existing = []
    editable = {}
    for cid, item in planned.items():
        candidate = rows.get(cid)
        if not candidate:
            continue
        kind = assignment(candidate)
        locked = item["packet_id"] or item["filmed"] or item["on_the_way"] or (item["script_request"] or {}).get("pending")
        if locked or kind:
            occupied[kind or "regular"] += 1
            if kind and not locked:
                editable[cid] = (kind, "Your saved choice. Change the length before preparing the script.")
        else:
            existing.append(candidate)
    now = datetime.now(UTC).replace(tzinfo=None)
    previous = [rows[cid] for cid in listed if cid in rows]
    fresh = []
    for cid in pool:
        c = rows.get(cid)
        if (not c or c.status != "proposed" or not c.lesson.strip()
                or (c.expires_at and c.expires_at.replace(tzinfo=None) <= now)):
            continue
        if dedupe.find_duplicate(c, previous):
            continue
        previous.append(c)
        fresh.append(c)
    chosen = allocate(existing, occupied, targets)
    for kind, _ in chosen.values():
        occupied[kind] += 1
    # Extra selections in one format must not quietly grow the week's total.
    capacity = max(0, total - len(planned))
    additions = allocate(fresh, occupied, targets)
    chosen.update(list(additions.items())[:capacity])
    chosen.update(list(editable.items())[:max(0, 50 - len(chosen))])
    return {
        "week_start": data["week_start"], "revision": data["revision"], "total": total,
        "targets": targets,
        "suggestions": [
            {"candidate_id": str(cid), "title": rows[cid].title, "lesson": rows[cid].lesson,
             "existing": cid in planned, "saved": cid in editable, "format": kind, "reason": why,
             "source": lineup.source_category_label(rows[cid])}
            for cid, (kind, why) in chosen.items()
        ],
    }


async def apply(db, ws, week, expected_revision: int, total: int, choices: dict[uuid.UUID, str]):
    """Recheck eligibility in the same transaction as the decisions and format writes."""
    from tce.editorial import voice_agent

    require_owner(ws)
    locked = await db.scalar(select(WeeklyLineup).where(
        WeeklyLineup.workspace_id == ws, WeeklyLineup.id == week.id
    ).with_for_update().execution_options(populate_existing=True))
    if locked is None or locked.week_start != lineup.week_start_for(None):
        raise lineup.LineupError("week_changed", "The week changed. Open This week again.")
    lineup._check_revision(locked, expected_revision)
    candidates = (await db.scalars(select(TopicCandidate).where(
        TopicCandidate.workspace_id == ws, TopicCandidate.id.in_(choices)
    ).order_by(TopicCandidate.id).with_for_update().execution_options(populate_existing=True))).all()
    plan = await draft(db, ws, locked, total)
    available = {uuid.UUID(r["candidate_id"]): r for r in plan["suggestions"]}
    if not choices.keys() <= available.keys() or any(k not in TARGETS for k in choices.values()):
        raise lineup.LineupError("changed", "These topics changed. Review a fresh list.")
    if len(candidates) != len(choices):
        raise lineup.LineupError("changed", "These topics changed. Review a fresh list.")
    for candidate in candidates:
        assign(candidate, choices[candidate.id])
    added: list[uuid.UUID] = []
    for cid, row in available.items():
        if cid not in choices or row["existing"]:
            continue
        candidate = next(c for c in candidates if c.id == cid)
        added.append(cid)
        item = await lineup.add_topic(db, ws, locked, candidate, added_by="ziv")
        await inbox.decide(db, ws, cid, decision="this_week", decided_by="ziv")
        await voice_agent.record_decision_change(
            db, ws, cid, before=None, after="this_week", by="ziv",
            week={"added": True, "placed": {"slot": item.slot, "rank": item.rank}, "removed": None,
                  "week_start": plan["week_start"], "lineup_id": str(locked.id)},
        )
    if total != locked.primary_slots:
        await lineup.set_videos_per_week(db, ws, total)
    locked.revision += 1
    await db.flush()
    # The topics this plan chose, so the caller starts their scripts once it commits.
    return added


async def results(db, ws, week):
    from tce.editorial.format_outcomes import format_outcomes

    require_owner(ws)
    pairs = (await db.execute(select(TopicCandidate.id, TopicCandidate.gates)
                              .where(TopicCandidate.workspace_id == ws))).all()
    formats = {str(cid): gates[FORMAT_KEY] for cid, gates in pairs
               if isinstance((gates or {}).get(FORMAT_KEY), str) and gates[FORMAT_KEY] in TARGETS}
    return await format_outcomes(db, ws, week, formats)
