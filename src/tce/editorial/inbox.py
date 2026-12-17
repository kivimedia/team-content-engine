"""The topic inbox and the topic room.

The old queue asked one question with two answers: write the script, or put it
away. Both are commitments - one spends a worker job and a recording slot, the
other buries the idea - and there was nowhere to stand between them. This is that
place.

Four first decisions, none of which pays for anything:

    this_week   put it in the week's list
    discuss     I want to think about this one
    later       not now, keep it
    away        not for me

Asking for the script happens *after* the topic is worth pursuing, from the topic
room. That separation is the whole point of this module.

Listing is a pure read. Seeding a brief writes rows, so the inbox computes
eligibility in memory and only persists a version 1 when a room is actually
opened. A GET that writes to the database is a GET that cannot be cached, retried
or polled, and this one is polled.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial import briefs
from tce.editorial.common import (
    ORIGIN_AGENT_TALK,
    ORIGIN_OWNER_OVERRIDE,
    ORIGIN_SELECTOR_REJECTED,
    ORIGIN_TECHNICAL_VALIDATION,
)
from tce.editorial.lane_profile import PILLAR_KINDS
from tce.editorial.lineup import (
    LANE_LABELS,
    filmed_candidate_ids,
    is_code_topic,
    lane_for,
    owner_source_fields,
    source_category,
    source_tags,
    taken_candidate_ids,
)
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import TOPIC_DECISIONS, TopicDecision, WeeklyLineupItem

# Filter keys the inbox offers, in the order the chips are shown.
#
# `timely` is not a separate filter. The owner news category includes both AI
# and ordinary software updates; `news_kind` keeps their publication mix apart.
FILTERS = ("best", "calls", "code", "news", "evergreen", "later", "away")
# The owner's last three tabs are his sorting since 18-Nov-2026 (T-22744): Needs
# AI work, Needs my thinking, Bad. Good is the week itself. "later" stays a filter
# a saved link can still ask for. The software and copywriting workshop links
# also remain usable without duplicating the source filters in Topics.
OWNER_FILTERS = ("all", "best", "calls", "builds", "news", "improve", "discuss", "away")
OWNER_HIDDEN_FILTERS = ("later", "copy", "software")

# A subject for the owner's recording workshop. Provenance is still calls, builds or news.
_COPY_SUBJECT = re.compile(
    r"\b(?:copywrit(?:er|ing)|(?:sales|marketing|landing page|email|website|ad) copy|"
    r"(?:shorten(?:ing)?|tighten(?:ing)?|rewrit(?:e|ing)|edit(?:ing)?) (?:the |your )?copy|"
    r"sales page|subject lines?|headlines?|calls? to action|wording|brand voice|"
    r"(?:write|writing) to (?:your |past |returning |former |potential )*(?:clients?|customers?|buyers?|subscribers?)|"
    r"(?:before you write a word|test (?:your|the|an) offer|(?:follow[- ]up|sales) emails?)|"
    r"(?:write|rewrite|reword|phrase) (?:a |an |your |the )?(?:offer|promise|guarantee))\b",
    re.I,
)

# Legacy client labels and source filtering remain unchanged. Owner labels
# describe where an idea began, while its decision remains a separate field.
CATEGORY_FILTERS = ("calls", "code", "news")

FILTER_LABELS = {
    "best": "Best matches",
    "calls": "Calls",
    "code": "Code",
    "news": "AI news",
    "evergreen": "Evergreen",
    "later": "Later",
    "away": "Put away",
}
OWNER_FILTER_LABELS = {
    **FILTER_LABELS,
    "copy": "Copywriting ideas",
    "all": "All ideas",
    "improve": "AI work",
    "discuss": "Needs my thinking",
    "away": "Bad",
    "calls": "From my calls",
    "builds": "From my builds",
    "software": "About software",
    "best": "Needs review",
    "code": "From my builds",  # alias for saved links
    "news": "From the news",
}



def lane_tab_profile(ws: uuid.UUID | None) -> Any:
    """The lane profile whose Topics tabs are its lanes (23-Oct, Connie), else None."""
    from tce.editorial import lane_profile

    profile = lane_profile.profile_for(ws)
    return profile if profile is not None and profile.lane_tabs else None


def filters_for(ws: uuid.UUID | None, owner: bool) -> tuple[tuple[str, ...], dict[str, str]]:
    """The Topics tabs of this workspace, in order, and their labels."""
    if owner:
        return OWNER_FILTERS, OWNER_FILTER_LABELS
    profile = lane_tab_profile(ws)
    if profile is None:
        return FILTERS, FILTER_LABELS
    keys = ("best", *profile.lane_keys, "later", "away")
    labels = {**FILTER_LABELS, **{lane.key: LANE_LABELS.get(lane.key, lane.label) for lane in profile.lanes}}
    return keys, labels


# Origins that are engine bookkeeping, never topics for a human to decide on. A filmed
# talk with an agent (3-Oct) names a library video; it is not an idea to decide on.
HIDDEN_ORIGINS = (ORIGIN_SELECTOR_REJECTED, ORIGIN_TECHNICAL_VALIDATION, ORIGIN_AGENT_TALK)


class InboxError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


async def _decisions_for(
    db: AsyncSession, ws: uuid.UUID, candidate_ids: list[uuid.UUID]
) -> dict[uuid.UUID, TopicDecision]:
    if not candidate_ids:
        return {}
    result = await db.execute(
        select(TopicDecision).where(
            TopicDecision.workspace_id == ws,
            TopicDecision.candidate_id.in_(candidate_ids),
        )
    )
    return {d.candidate_id: d for d in result.scalars().all()}


async def _briefs_for(
    db: AsyncSession, ws: uuid.UUID, candidate_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Newest stored brief per candidate. Absent means "never opened"."""
    if not candidate_ids:
        return {}
    result = await db.execute(
        select(briefs.CandidateBriefVersion)
        .where(
            briefs.CandidateBriefVersion.workspace_id == ws,
            briefs.CandidateBriefVersion.candidate_id.in_(candidate_ids),
        )
        .order_by(briefs.CandidateBriefVersion.version.asc())
    )
    newest: dict[uuid.UUID, dict[str, Any]] = {}
    for row in result.scalars().all():
        newest[row.candidate_id] = dict(row.brief or {})
    return newest


async def _packet_counts(
    db: AsyncSession, ws: uuid.UUID, candidate_ids: list[uuid.UUID], *, active_only=False
) -> dict[uuid.UUID, int]:
    if not candidate_ids:
        return {}
    result = await db.execute(
        select(RecordingPacket.candidate_id, func.count(RecordingPacket.id))
        .where(
            RecordingPacket.workspace_id == ws,
            RecordingPacket.candidate_id.in_(candidate_ids),
            RecordingPacket.status != "superseded" if active_only else True,
        )
        .group_by(RecordingPacket.candidate_id)
    )
    return {row[0]: row[1] for row in result.all()}


# Inside this window a timely idea says so, in the same weight as everything else.
_RECORD_FIRST_WINDOW_S = 48 * 3600


def freshness_note_for(candidate: TopicCandidate, *, now: datetime | None = None) -> str:
    """A date, never a countdown.

    "Worth saying until Friday 26 September" is a scheduling fact he can act on. A
    ticking clock, a colour change or a progress bar would be the system inventing
    the urgency the editorial rules forbid in the scripts themselves. Inside the
    last two days it adds "record this one first", in plain words and no bigger.
    """
    if candidate.freshness_role != "news":
        return ""
    until = getattr(candidate, "expires_at", None)
    if until is None:
        # A news-flagged idea from before the third lane carried no expiry.
        return "Timely"
    now = now or datetime.now(UTC).replace(tzinfo=None)
    left = (until - now).total_seconds()
    if left <= 0:
        return f"Went stale on {until:%A %d %B}".replace(" 0", " ")
    note = f"Worth saying until {until:%A %d %B}".replace(" 0", " ")
    if left <= _RECORD_FIRST_WINDOW_S:
        note += " · record this one first"
    return note


def effective_decision(candidate: TopicCandidate, decision: TopicDecision | None) -> str | None:
    """His decision, or "away" for an idea the engine set aside before he decided.

    The engine withdraws an idea when a newer run replaces it or its news goes
    stale. It is not waiting for him any more, so it belongs under Put away, where
    deciding it brings it back, and never in the count of things to decide.
    """
    if decision is not None and decision.decision:
        return decision.decision
    if candidate.status == "withdrawn":
        return "away"
    return None


# Decisions that file a topic in a list of its own, out of every view of the ideas
# still waiting for him. `improve` (Needs AI work, T-22744) is one of them.
FILED_AWAY = ("away", "later", "improve")

# The decisions under which a topic is still an idea waiting for him: none yet,
# or "think about it" (Needs my thinking, a tab of its own for the owner since
# T-22744, and under Best matches for a client workspace).
STILL_WAITING = (None, "discuss")


def set_aside_by_a_take(decided: str | None, has_take: bool) -> bool:
    """A topic he has a take of is not waiting for a decision, when that is all it
    would be doing.

    28-Sep, Ziv asked for this side effect to be fixed: "Your 'need a decision'
    count may go up a little. Topics with only an unedited take now show there
    too." A take, even one resting on the server, is a decision made: he stood in
    front of the camera for it. So an undecided topic with one is in no list of
    ideas waiting for him and not in Today's count, and neither is one marked to
    think about (review, same day: marking a chosen topic with a take to think
    about raised the count by one, and the call said "1 idea needs a decision"
    and named none). A topic chosen, saved for later or put away keeps its place
    in that decision's list, take or not. Restore and undo say this in words, so
    the reply matches the lists he can check.
    """
    return has_take and decided in STILL_WAITING


def _matches(
    filter_key: str,
    candidate: TopicCandidate,
    decision: TopicDecision | None,
) -> bool:
    from tce.editorial import news_rules

    decided = effective_decision(candidate, decision)

    if news_rules.owner_policy(getattr(candidate, "workspace_id", None)):
        # 30-Nov (T-26676), Ziv: once he marks a topic Good it is decided, and
        # the Topics page exists to sort ideas into types. All ideas and the
        # source tabs (From my calls, builds, news) show only what he has not
        # sorted yet: Good lives on This week, Bad and Needs AI work in their
        # own tabs. Needs my thinking still waits on him, so it stays.
        if filter_key in ("all", "calls", "builds", "code", "news") and decided in (
            *FILED_AWAY, "this_week"
        ):
            return False
        if filter_key == "all":
            return True
        if filter_key == "later":
            return decided == "later"
        if filter_key == "away":
            return decided == "away"
        if filter_key == "improve":
            return decided == "improve"
        if filter_key == "discuss":
            # An idea saved for later before 18-Nov-2026 waits on his thinking now
            # (T-22744): Save for later is no longer one of his four choices.
            return decided in ("discuss", "later")
        if filter_key in ("calls", "builds", "code", "news"):
            wanted = "builds" if filter_key == "code" else filter_key
            return source_category(candidate) == wanted
        # Needs my thinking has its own tab for him now, so it leaves Best too.
        if decided in (*FILED_AWAY, "this_week", "discuss"):
            return False
        if filter_key == "software":
            return decided is None and candidate.status == "proposed" and is_code_topic(candidate)
        if filter_key == "copy":
            tagged = (candidate.gates or {}).get("_copywriting_lesson")
            if isinstance(tagged, bool):
                return tagged
            return bool(_COPY_SUBJECT.search(f"{candidate.title or ''} {candidate.lesson or ''}"))
        if filter_key == "evergreen":
            return source_category(candidate) != "news"
        return True

    if filter_key == "later":
        return decided == "later"
    if filter_key == "away":
        return decided == "away"
    if filter_key == "improve":
        return decided == "improve"

    # A lane tab (lane_tab_profile) is a category like Calls: it also shows what is
    # already in the week, so a lane never hides the topics chosen from it.
    profile = lane_tab_profile(getattr(candidate, "workspace_id", None))
    if profile is not None and filter_key in profile.lane_keys:
        if decided in FILED_AWAY:
            return False
        from tce.editorial import lineup

        return lineup.lane_for(candidate) == filter_key

    # Best, Evergreen are views of what is still undecided. The category chips
    # (Calls, Code, AI news) also show what he already put in his week, marked
    # as such on the card, so a category is never missing the topics he chose.
    in_week = decided == "this_week"
    if decided in FILED_AWAY or (in_week and filter_key not in CATEGORY_FILTERS):
        return False

    kinds = {
        c.get("source_kind")
        for c in (candidate.citations_private or [])
        if isinstance(c, dict)
    }
    if filter_key == "calls":
        return "fathom_meeting" in kinds
    if filter_key == "code":
        return is_code_topic(candidate)
    if filter_key == "news":
        return candidate.freshness_role == "news"
    if filter_key == "evergreen":
        return candidate.freshness_role != "news"
    return True  # best


def _provenance(candidate: TopicCandidate) -> str:
    """Where it came from, in the words the old queue used. He reads this first."""
    cites = [c for c in (candidate.citations_private or []) if isinstance(c, dict)]
    titles: list[str] = []
    for cite in cites:
        if cite.get("source_kind") in ("standing_fact", "spoken_idea", *PILLAR_KINDS):
            # One synthetic source holds every standing fact; its title says
            # nothing about where this idea came from. A spoken idea's title IS the
            # idea, so naming it repeats the card's own title (the "From Your idea"
            # tag already says where it came from). So is an approved pillar idea's.
            continue
        # The selector stores `source_title`. Reading only `title` left this line
        # empty on every selector idea until 14-Oct.
        title = (cite.get("source_title") or cite.get("title") or "").strip()
        if title and title not in titles:
            titles.append(title)
    if not titles:
        return ""
    # The old surface truncated to two and dropped the rest silently. Say the count.
    if len(titles) <= 2:
        return "From " + " and ".join(titles)
    return f"From {titles[0]}, {titles[1]} and {len(titles) - 2} more"


def _row_to_json(
    candidate: TopicCandidate,
    brief: dict[str, Any],
    decision: TopicDecision | None,
    packet_count: int,
) -> dict[str, Any]:
    lane = lane_for(candidate)
    return {
        "candidate_id": str(candidate.id),
        "title": candidate.title,
        # The point he would make, in full. The old row showed this and it is
        # what makes a two-second decision possible.
        "big_idea": candidate.lesson,
        "why_this_is_yours": brief.get("why_this_is_yours", ""),
        "provenance": _provenance(candidate),
        "lane": lane,
        "lane_label": LANE_LABELS.get(lane, lane),
        "source_tags": source_tags(candidate),
        **owner_source_fields(candidate),
        "timely": candidate.freshness_role == "news",
        "freshness_note": freshness_note_for(candidate),
        "decision": effective_decision(candidate, decision),
        "set_aside_by_engine": not (decision and decision.decision)
        and candidate.status == "withdrawn",
        "note": decision.note if decision else None,
        "has_script": packet_count > 0,
        # He put it on the list past the checks; the card says so.
        "added_anyway": candidate.origin == ORIGIN_OWNER_OVERRIDE,
        "audience": candidate.audience,
        "rank": candidate.rank,
        "week_start": candidate.week_start.date().isoformat() if candidate.week_start else None,
    }


def _pitch_status(candidate: TopicCandidate, decision: TopicDecision | None) -> dict[str, Any]:
    """Expose only the status or the previous public pitch, never research or prompts."""
    gates = candidate.gates or {}
    if decision and decision.decision == "improve":
        state = (gates.get("_pitch_request") or {}).get("state")
        status = {"research": "running", "writing": "writing", "failed": "failed",
                  "script": "script", "script_failed": "script_failed"}.get(state, "missing")
        return {"research": {"status": status}}
    history = gates.get("_pitch_revisions") or []
    if history and decision and not decision.decision and decision.decided_by == "tce":
        latest = history[-1]
        return {"pitch_revision": {k: latest.get(k) for k in ("title", "lesson", "updated_at", "packet_id")}}
    return {}


async def list_topics(
    db: AsyncSession,
    ws: uuid.UUID,
    *,
    filter_key: str = "best",
    video_formats: list[str] | None = None,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    """The inbox. Read-only: no brief row is written by looking at the list."""
    from tce.editorial import lane_profile, news_rules

    owner = news_rules.owner_policy(ws)
    if owner and filter_key == "evergreen":
        filter_key = "best"  # old bookmarks now open the review queue
    tab_keys, tab_labels = filters_for(ws, owner)
    if filter_key not in (tab_keys + ("code", *OWNER_HIDDEN_FILTERS) if owner else tab_keys):
        raise InboxError("bad_filter", f"unknown filter {filter_key}", status=400)

    query = select(TopicCandidate).where(
        TopicCandidate.workspace_id == ws,
        TopicCandidate.status.notin_(("rejected", "published")),
        TopicCandidate.origin.notin_(HIDDEN_ORIGINS),
    )
    if filter_key == "software":
        on_lineup = select(WeeklyLineupItem.id).where(
            WeeklyLineupItem.workspace_id == ws,
            WeeklyLineupItem.candidate_id == TopicCandidate.id,
            WeeklyLineupItem.status != "dropped",
        ).exists()
        query = query.where(TopicCandidate.status == "proposed", ~on_lineup)
    result = await db.execute(query.order_by(
        TopicCandidate.rank.is_(None).asc(), TopicCandidate.rank.asc(), TopicCandidate.created_at.desc()
    ))
    candidates = list(result.scalars().all())
    # What he has filmed is done and lives in the Library. Asked the way the week
    # asks it (28-Sep review): any upload marks a topic "recorded", even a take
    # resting on the server, so that status dropped a topic Today still lists to
    # film, and one he saved for later landed in no list at all.
    filmed = await filmed_candidate_ids(db, ws, [c.id for c in candidates])
    candidates = [c for c in candidates if c.id not in filmed]
    ids = [c.id for c in candidates]
    decisions = await _decisions_for(db, ws, ids)
    stored = await _briefs_for(db, ws, ids)
    counts = {} if owner else await _packet_counts(db, ws, ids)
    taken = await taken_candidate_ids(db, ws, ids)

    rows: list[dict[str, Any]] = []
    research_counts = {"running": 0, "ready": 0, "attention": 0}
    withheld = 0
    for candidate in candidates:
        decision = decisions.get(candidate.id)
        # 28-Sep, Ziv asked for this side effect to be fixed: "Your 'need a
        # decision' count may go up a little. Topics with only an unedited take
        # now show there too." A take, even one resting on the server, is a
        # decision made, so an undecided topic with one, or one marked to think
        # about, is not waiting for him: not in Best matches, not in any
        # undecided view, not in Today's count, and not among the ideas held
        # back either. A topic chosen, saved or put away keeps its place in that
        # decision's list, take or not. Owner origin views include these ideas:
        # where an idea began is independent of whether a take is resting.
        taken_undecided = set_aside_by_a_take(
            effective_decision(candidate, decision), candidate.id in taken
        )
        owner_origin_view = owner and filter_key in (
            "all", "calls", "builds", "code", "news", "discuss"
        )
        if taken_undecided and not owner_origin_view:
            continue
        # A stored brief wins: he may have written the connection himself.
        brief = stored.get(candidate.id) or briefs.seed_brief(candidate)
        if not briefs.is_inbox_eligible(brief) and (
            effective_decision(candidate, decision) not in FILED_AWAY
            and filter_key != "discuss"
        ):
            withheld += 1
            continue
        progress = _pitch_status(candidate, decision) if owner else {}
        if "research" in progress:
            running = progress["research"]["status"] in ("running", "writing", "script")
            research_counts["running" if running else "attention"] += 1
        elif "pitch_revision" in progress and not taken_undecided and _matches("best", candidate, decision):
            research_counts["ready"] += 1
        if not _matches(filter_key, candidate, decision):
            continue
        row = _row_to_json(candidate, brief, decision, counts.get(candidate.id, 0))
        if not owner and (length := lane_profile.planned_length(candidate)):
            row["video_format"] = row["video_length"] = length
        row.update(progress)
        rows.append(row)

    if not owner and video_formats:
        rows = [r for r in rows if r.get("video_length") in video_formats]
    if owner and filter_key == "best":
        rows.sort(key=lambda r: r.get("pitch_revision", {}).get("updated_at", ""), reverse=True)
    by_id = {c.id: c for c in candidates}
    requests = {}
    if owner and rows:
        from tce.editorial import status as job_status

        # Filter on exactly the same saved / suggested value as the visible card.
        # Resolve script presence in bulk before slicing, including later pages.
        subset = rows if video_formats else rows[offset : offset + limit]
        visible_ids = [uuid.UUID(r["candidate_id"]) for r in subset]
        requests = await job_status.packet_requests(db, ws, visible_ids)
        if video_formats:
            from tce.editorial.topic_video_details import length_details

            scripted = await _packet_counts(db, ws, visible_ids, active_only=True)
            matching = []
            for row in rows:
                cid = uuid.UUID(row["candidate_id"])
                candidate = by_id[cid]
                if scripted.get(cid):
                    from tce.editorial.recording_length import recording_length

                    kind = recording_length(candidate, None)
                else:
                    kind = length_details(candidate, None, {**row, "script_request": requests.get(cid)})["video_length"]
                if kind in video_formats:
                    matching.append(row)
            rows = matching
    total = len(rows)
    page = rows[offset : offset + limit]
    if owner and page:
        from tce.editorial.lineup import week_start_for
        from tce.editorial.topic_video_details import add_video_details, page_packets

        ids_on_page = [uuid.UUID(row["candidate_id"]) for row in page]
        packets = await page_packets(db, ws, ids_on_page)
        for row in page:
            cid = uuid.UUID(row["candidate_id"])
            packet = packets.get(cid)
            row["script_request"] = job_status.rewrite_request(requests.get(cid)) if packet else requests.get(cid)
            row["on_the_way"] = cid in taken
            if revision := row.get("pitch_revision"):
                revision["script_updated"] = bool(packet and revision["packet_id"] == str(packet.id))
                if not revision["script_updated"]:
                    revision.pop("packet_id", None)
        add_video_details(
            ws, week_start_for(None).date().isoformat(), page, by_id, packets
        )
    if owner and filter_key == "news" and page:
        from tce.editorial.news_workflow import saved_news_fields

        page_ids = {uuid.UUID(row["candidate_id"]) for row in page}
        sources = await saved_news_fields(db, ws, [c for c in candidates if c.id in page_ids], include_parks=True)
        for row in page:
            row.update(sources.get(uuid.UUID(row["candidate_id"]), {}))
    return {
        "filter": filter_key,
        "filter_label": tab_labels[filter_key],
        **({"research_counts": research_counts} if owner else {}),
        "filters": [{"key": k, "label": tab_labels[k]} for k in tab_keys],
        "topics": page,
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(page) < total,
        # Radical transparency: say that ideas were held back and why, rather
        # than quietly showing a shorter list.
        "withheld": withheld,
        "withheld_note": (
            f"{withheld} ideas are not shown because the engine could not say how they "
            "connect to your work."
            if withheld
            else ""
        ),
    }


# ---------------------------------------------------------------------------
# Deciding
# ---------------------------------------------------------------------------


async def get_candidate(
    db: AsyncSession, ws: uuid.UUID, candidate_id: uuid.UUID
) -> TopicCandidate:
    result = await db.execute(
        select(TopicCandidate).where(
            TopicCandidate.workspace_id == ws, TopicCandidate.id == candidate_id
        )
    )
    candidate = result.scalar_one_or_none()
    if candidate is None:
        raise InboxError("not_found", "that topic is not here", status=404)
    return candidate


async def get_decision(
    db: AsyncSession, ws: uuid.UUID, candidate_id: uuid.UUID
) -> TopicDecision | None:
    result = await db.execute(
        select(TopicDecision).where(
            TopicDecision.workspace_id == ws, TopicDecision.candidate_id == candidate_id
        )
    )
    return result.scalar_one_or_none()


async def decide(
    db: AsyncSession,
    ws: uuid.UUID,
    candidate_id: uuid.UUID,
    *,
    decision: str,
    note: str | None = None,
    decided_by: str | None = None,
) -> TopicDecision:
    """Record the editor's decision. Reversible, and it never destroys the note.

    `previous_decision` is kept so "Save for later" then "Bring it back" returns
    the topic to where it was rather than to a default, and so a note written
    while deciding survives a change of mind.
    """
    if decision not in TOPIC_DECISIONS:
        raise InboxError("bad_decision", f"unknown decision {decision}", status=400)

    candidate = await get_candidate(db, ws, candidate_id)
    # Filmed, by the week's own test (28-Sep review). The topic's "recorded"
    # status comes from any upload, even a take resting on the server, and
    # refused "put it away" for a topic Today still lists to film.
    if decision == "away" and candidate.id in await filmed_candidate_ids(
        db, ws, [candidate.id]
    ):
        raise InboxError("recorded", "that one is already recorded", status=409)

    row = await get_decision(db, ws, candidate_id)
    now = datetime.now(UTC).replace(tzinfo=None)
    if row is None:
        row = TopicDecision(
            workspace_id=ws,
            candidate_id=candidate_id,
            decision=decision,
            note=note,
            decided_by=decided_by,
            decided_at=now,
        )
        db.add(row)
    else:
        if row.decision != decision:
            row.previous_decision = row.decision
        row.decision = decision
        # An empty note must not wipe one he already wrote.
        if note is not None:
            row.note = note
        row.decided_by = decided_by
        row.decided_at = now

    # The engine's own status still moves, so the rest of TCE keeps working. It
    # is a mirror of the decision, never the source of truth for it.
    if decision == "away":
        candidate.status = "withdrawn"
    elif candidate.status == "withdrawn":
        candidate.status = "proposed"

    await db.flush()
    return row


async def topic_room(
    db: AsyncSession, ws: uuid.UUID, candidate_id: uuid.UUID
) -> dict[str, Any]:
    """Everything the topic room shows. This one does seed a brief, on purpose."""
    candidate = await get_candidate(db, ws, candidate_id)
    brief = await briefs.ensure_brief(db, ws, candidate)
    decision = await get_decision(db, ws, candidate_id)
    versions = await briefs.list_versions(db, ws, candidate_id)

    packets = await db.execute(
        select(RecordingPacket)
        .where(
            RecordingPacket.workspace_id == ws,
            RecordingPacket.candidate_id == candidate_id,
        )
        .order_by(RecordingPacket.version.desc())
    )
    packet_rows = list(packets.scalars().all())
    current = next((p for p in packet_rows if p.status != "superseded"), None)
    lane = lane_for(candidate)
    # A script asked for and not saved yet says when it comes, and the room
    # stops offering to ask for it again (28-Sep-2026). Over a script he has,
    # only a new one on its way is said, and what filming first does to it.
    from tce.editorial import status as job_status

    request = (await job_status.packet_requests(db, ws, [candidate.id])).get(candidate.id)
    if current is not None:
        request = job_status.rewrite_request(request)

    from tce.editorial import news_rules

    details = {}
    if news_rules.owner_policy(ws):
        from tce.editorial.topic_video_details import length_details

        details["on_the_way"] = candidate.id in await taken_candidate_ids(db, ws, [candidate.id])
        details.update(length_details(candidate, current, {
            "script_request": request, **details, **_pitch_status(candidate, decision),
        }))
    return {
        **details,
        "candidate_id": str(candidate.id),
        "title": candidate.title,
        "lane": lane,
        "lane_label": LANE_LABELS.get(lane, lane),
        "source_tags": source_tags(candidate),
        **owner_source_fields(candidate),
        "timely": candidate.freshness_role == "news",
        "freshness_note": freshness_note_for(candidate),
        "provenance": _provenance(candidate),
        "decision": decision.decision if decision else None,
        "note": decision.note if decision else None,
        "brief": briefs.brief_to_json(brief),
        "history": [
            {
                "version": v.version,
                "origin": v.origin,
                "created_at": v.created_at.isoformat() if v.created_at else None,
                "note": v.note,
                "is_current": v.version == brief.version,
            }
            for v in versions
        ],
        "script": (
            {
                "packet_id": str(current.id),
                "version": current.version,
                "status": current.status,
                "has_hooks": bool(current.hook_options),
                "selected_hook_id": current.selected_hook_id,
            }
            if current
            else None
        ),
        "script_request": request,
        # The room never hides that asking for a script costs a worker job.
        "script_note": (
            ""
            if current is not None
            else request["sentence"]
            if request is not None
            else "Your script is being written and takes a few minutes."
        ),
    }
