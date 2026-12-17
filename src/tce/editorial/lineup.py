"""The weekly recording lineup: his usual number of videos, a reserve, and a reason beside each.

The old queue answered "what has a script". This answers "what am I recording
this week, in what order, and why that one first" - which is the decision Ziv
actually makes, and the one the interface never had a place for.

Two deliberate refusals:

*No numeric score in the interface.* The selector has `rank_score` and it stays
internal. "87 points" looks precise and helps nobody choose; a sentence naming
what makes a topic urgent does.

*No quota enforcement.* Lane labels (build / coaching / ai news) are shown so an
unbalanced week is visible, never to refuse a third build topic. It is his week.

Concurrency: `WeeklyLineup.revision` is the token. Every mutation states the
revision it read and a stale write is refused with the newer state, because the
phone in his pocket and the tab on his desk are the same week.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial.common import current_week_start, week_bounds
from tce.editorial.library import technical_candidate_ids
from tce.models.editorial import (
    RecordingPacket,
    RecordingUpload,
    TopicCandidate,
    VideoPublication,
)
from tce.models.editorial_workspace import (
    LINEUP_SLOTS,
    EditorialSettings,
    TopicDecision,
    WeeklyLineup,
    WeeklyLineupItem,
)
from tce.models.recording_session import RecordingChunk, RecordingClip, RecordingSession

DEFAULT_PRIMARY_SLOTS = 3
MIN_VIDEOS_PER_WEEK = 1
MAX_VIDEOS_PER_WEEK = 50


def week_limit(ws: uuid.UUID) -> int:
    from tce.editorial import news_rules

    return MAX_VIDEOS_PER_WEEK if news_rules.owner_policy(ws) else 15

# The owner lanes a topic he added anyway may be set to (gates._override.lane).
OWNER_LANES = ("build", "coaching", "ai_news", "other")

LANE_LABELS = {
    "build": "Build",
    "coaching": "Coaching",
    # Ziv's own name for the lane (21-Sep). The key stays "ai_news" because other
    # code and stored lineups read it; only what he sees changes.
    "ai_news": "News that excites Ziv",
    "other": "Other",
    # Idea lanes of a profiled workspace (tce.editorial.lane_profile, Matan).
    "trend_reaction": "טרנד מהעולם",
    "magic_clip": "קליפ של קוסם",
    "behind_scenes": "מאחורי הקלעים",
    # The sales_coach profile's lanes (Connie, 23-Oct), her pillar names.
    "from_teaching": "From your teaching",
    "practice_room": "From the practice room",
    "in_the_wild": "Negotiation in the wild",
    # The fire_performer profile's lanes (Brant, 28-Oct), the pillar names he chose.
    "sacred_flame": "The Sacred Flame",
    "keeper_of_flame": "Keeper of the Flame",
    "taming_fire": "Taming the Fire",
    # The florist_coach profile's lanes (Tim, 03-Nov): his courses, his coaching and
    # Ziv's third pillar, smart ideas from businesses close to florists.
    "from_my_courses": "From your courses",
    "coaching_room": "From the coaching room",
    "smart_ideas": "Smart ideas from other shops",
    # The clown_poet profile's lanes (Chris, 05-Nov): the pillars he named on his call.
    "parent_artist": "Parent as an Artist",
    "creative_life": "Living a Creative Life",
    "typewriter_poetry": "Typewriter Poetry",
    # The wedding_coach profile's lanes (06-Nov): the fictional demo creator.
    "dance_floor_stories": "Stories from the Dance Floor",
    "wedding_news": "Weddings in the News",
    "party_craft": "The Craft of a Great Party",
    # The reset_coach profile's lanes (Elad, 17-Dec): his three pillars, as his page names them.
    "tasty_enough": "Tasty enough, not too tasty",
    "hidden_calories": "The calories you don't see",
    "consistency": "Consistency, not perfection",
    # The family_home profiles' lanes (17-Dec): each one's three approved pillars, in the
    # language she works in, and the ideas she says herself.
    "family_decision": "La décision",
    "why_israel_now": "Pourquoi l'Alyah, pourquoi maintenant",
    "family_questions": "Les questions des familles",
    "her_ideas_fr": "Mes idées",
    "buying_steps": "הרכישה, צעד אחר צעד",
    "homes_they_love": "הפרויקטים שמשפחות מצרפת אוהבות",
    "after_the_keys": "אחרי המפתח",
    "her_ideas_he": "הרעיונות שלי",
}


class LineupError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 409, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra


def week_start_for(value: date | datetime | str | None) -> datetime:
    """Normalise any week reference to the Monday datetime the rest of TCE uses."""
    return week_bounds(value if value is not None else current_week_start())[0]


# Where an idea came from, in the words Ziv used on 14-Oct ("code", "ai news",
# "fathom"). The lane is not this: "Coaching" is read off the audience, so a
# coaching idea from a commit and one from a call looked the same. Ordered so
# the news trigger reads first and his own work after it. Standing facts are
# the engine's internal anchors and never a source he would recognise.
SOURCE_TAGS = (
    ("news_item", "AI news"),
    ("fathom_meeting", "Fathom call"),
    ("github_commit_group", "Code"),
    ("spoken_idea", "Your idea"),
    ("curated_clip", "Clip"),
    ("story_seed", "Story"),
)

SOURCE_CATEGORY_LABELS = {
    "calls": "From my calls",
    "builds": "From my builds",
    "news": "From the news",
}

_SOURCE_CATEGORIES = {
    "fathom_meeting": "calls",
    "github_commit_group": "builds",
    "news_item": "news",
}


def source_category(candidate: TopicCandidate) -> str | None:
    """One owner idea origin, inferred only from initiating evidence.

    A news announcement can cite a commit as context. It still began in news.
    A call and a commit together are ambiguous unless selection saved which
    one initiated the idea. Other workspaces retain their existing lanes.
    """
    from tce.editorial import news_rules

    if not news_rules.owner_policy(getattr(candidate, "workspace_id", None)):
        return None
    if candidate.news_item_id is not None:
        return "news"
    kinds = {
        str(c.get("source_kind"))
        for c in (candidate.citations_private or [])
        if isinstance(c, dict) and c.get("source_kind") in _SOURCE_CATEGORIES
    }
    if "news_item" in kinds:
        return "news"
    gates = candidate.gates if isinstance(candidate.gates, dict) else {}
    primary = gates.get("_primary_source_kind")
    if primary in kinds:
        return _SOURCE_CATEGORIES[primary]
    origins = {_SOURCE_CATEGORIES[kind] for kind in kinds}
    return next(iter(origins)) if len(origins) == 1 else None


def topic_shape_label(candidate: TopicCandidate) -> str | None:
    """"A client asked this" or "When it went wrong", from what the selector found (15-Dec)."""
    gates = candidate.gates if isinstance(candidate.gates, dict) else {}
    if gates.get("_topic_shape") == "went_wrong":
        return "When it went wrong"
    if gates.get("_topic_shape") != "client_question":
        return None
    calls = gates.get("_asked_on_calls")
    return f"Clients asked this on {calls} calls" if isinstance(calls, int) and calls > 1 else "A client asked this"


def source_category_label(candidate: TopicCandidate) -> str | None:
    return SOURCE_CATEGORY_LABELS.get(source_category(candidate))


def news_kind(candidate: TopicCandidate) -> str | None:
    """AI and ordinary software are distinct inside the owner's news category."""
    if source_category(candidate) != "news":
        return None
    gates = candidate.gates if isinstance(candidate.gates, dict) else {}
    kind = gates.get("_news_category")
    if kind in {"ai", "software", "other"}:
        return kind
    # This older Dubsado changelog predates stored news categories. The exact
    # public article was checked as ordinary software news; neither its title
    # nor the publisher's whole domain is a safe general classification rule.
    for cite in candidate.citations_private or []:
        if not isinstance(cite, dict) or cite.get("source_kind") != "news_item":
            continue
        parts = urlsplit(str(cite.get("url_private") or ""))
        if (parts.scheme, parts.hostname, parts.path) == (
            "https", "updates.dubsado.com", "/159130-changelog-october-5-2026"
        ):
            return "software"
    return "unknown"


def owner_source_fields(candidate: TopicCandidate | None) -> dict[str, Any]:
    """New response fields exist only for owner workspaces."""
    if candidate is None:
        return {}
    from tce.editorial import news_rules

    if not news_rules.owner_policy(getattr(candidate, "workspace_id", None)):
        return {}
    from tce.editorial import solution_names

    solution = solution_names.solution_label_for_candidate(candidate)
    suggested = solution_names.proposed_solution_title(candidate)
    return {
        "source_category": source_category(candidate),
        "source_category_label": source_category_label(candidate),
        "topic_shape_label": topic_shape_label(candidate),
        "about_software": is_code_topic(candidate),
        "news_kind": news_kind(candidate),
        "solution_label": solution["name"] if solution else None,
        "solution_url": solution["public_url"] if solution else None,
        "suggested_title": suggested["title"] if suggested else None,
        "solution_evidence": solution["evidence"] if solution else None,
    }


# Words that make an idea about software. Deliberately not "build" or "built":
# a coaching lesson builds trust and builds a list just as often as it builds an app.
_CODE_WORDS = re.compile(
    r"\b(code|coding|coder|software|app|apps|bug|bugs|deploy|deploys|deployed|"
    r"deployment|api|apis|database|databases|server|servers|repo|repos|commit|"
    r"commits|prompt|prompts|agent|agents|developer|developers|programmer|"
    r"programming|script|scripts|feature flag|pull request|refactor)\b",
    re.IGNORECASE,
)


# Older pitches have only their public wording and citations. New selections record
# an explicit subject decision independently of the product's name and provenance.
_OWNER_SOFTWARE = re.compile(
    r"\b(?:AI|software|app(?:s|lication)?|coding|codebase|bug(?:s|fix)?|deploy(?:ed|ment|s)?|"
    r"APIs?|databases?|servers?|developer[s]?|programming|"
    r"feature flags?|pull requests?|refactor|chatbots?|automations?|automate[ds]?|"
    r"ChatGPT|Claude|Gemini|Copilot|CRM|LLM|webhooks?|source code|write code|coding agents?|"
    r"dashboards?|screenshots?|login|live page|buttons?|websites?|connectors?|forms?|"
    r"(?:editing|online|internal|digital|our|the|team['’]s) tool|automated|automatic|"
    r"scheduled (?:task|run|job)|safety check|sender display name)\b",
    re.IGNORECASE,
)


# A product name or a commit mentioning a revised offer is not an observable action.
# Concrete hand-off/timer behavior can also be described without a technical noun.
_SOFTWARE_ACTION = re.compile(
    r"\b(?:send|sent|check|catch|show|mark|tag|record|route|draft|approv|hand|trigger|"
    r"chang|set|connect|reconnect|block|detect|test|compar|refus|offer|"
    r"stop|run|roll|tri(?:es|ed)|try|edit|sav|stor|load|return|updat|rehears|confirm|"
    r"alert|notif|deploy|verif|skip|display|charg|fill|select|open|track|generat|"
    r"calculat|match|filter|import|export|render|sync|fail|replac|extract)\w*\b", re.I,
)
_TIMED_BEHAVIOR = re.compile(
    r"\b(?:\d+ minutes?|time[- ]?out|deadline)\b.{0,110}\b(?:nudge|notify|escalate|stop|cancel)\w*\b",
    re.I,
)


_ACCESS_CODE = re.compile(r"\b(?:passcode|(?:verification|login|email|access|one-time) code)s?\b", re.I)
_ACCESS_FEATURE = re.compile(r"\b(?:issue|generat|expir|reject|resend|invalidat|revok|rotat|rate.limit)\w*", re.I)


def shows_software_behavior(words: str) -> bool:
    if _ACCESS_CODE.search(words) and not _ACCESS_FEATURE.search(words):
        return False
    return bool((_OWNER_SOFTWARE.search(words) and _SOFTWARE_ACTION.search(words))
                or _TIMED_BEHAVIOR.search(words))


def software_subject(gates: dict[str, Any], words: str) -> bool:
    return gates.get("_software_demo") is not False and shows_software_behavior(words)


def pinned_code_ref(ref: Any) -> bool:
    if not isinstance(ref, dict) or not ref.get("path") or not ref.get("repo"):
        return False
    sha = str(ref.get("sha") or "")
    return len(sha) in (40, 64) and re.fullmatch(r"[a-f0-9]+", sha) is not None


def has_pinned_build_proof(citations: list[dict[str, Any]]) -> bool:
    return any(
        isinstance(cite, dict) and cite.get("source_kind") == "github_commit_group"
        and cite.get("claim_type") in ("demonstrated", "measured")
        and any(pinned_code_ref(ref) for ref in cite.get("code_refs") or [])
        for cite in citations
    )


def is_code_topic(candidate: TopicCandidate) -> bool:
    """True when the idea is about software, not just mined from a commit.

    18-Oct: Ziv saw a Code label on a topic that had nothing to do with code. The
    engine mines coaching lessons out of commits ("A no and a not now need
    different follow-up" came from a LeadIQ commit), so a cited commit group says
    where the idea began, not what it is about. The idea's own words decide: a
    commit is cited AND the title, point or angle talks about software. The
    "From ..." provenance line still names the commit.
    """
    kinds = {
        c.get("source_kind")
        for c in (candidate.citations_private or [])
        if isinstance(c, dict)
    }
    if "github_commit_group" not in kinds:
        return False
    words = " ".join(
        str(x or "") for x in (candidate.title, candidate.lesson, candidate.public_angle)
    )
    from tce.editorial import news_rules

    if news_rules.owner_policy(getattr(candidate, "workspace_id", None)):
        return (source_category(candidate) == "builds"
                and has_pinned_build_proof(candidate.citations_private or [])
                and software_subject(candidate.gates or {}, words))
    return _CODE_WORDS.search(words) is not None


def source_tags(candidate: TopicCandidate) -> list[str]:
    """The kinds of evidence this idea cites, as short labels, each once.

    A profiled workspace (Matan) already names its lanes by evidence kind, in
    Hebrew; its cards stay as they were.
    """
    from tce.editorial import lane_profile

    if lane_profile.profile_for(getattr(candidate, "workspace_id", None)) is not None:
        return []
    kinds = {
        c.get("source_kind")
        for c in (candidate.citations_private or [])
        if isinstance(c, dict)
    }
    from tce.editorial import news_rules

    owner = news_rules.owner_policy(getattr(candidate, "workspace_id", None))
    if owner:
        news_label = {
            "ai": "AI news",
            "software": "Software news",
            "other": "Tool news",
            "unknown": "News to classify",
        }.get(news_kind(candidate), "News to classify")
    else:
        news_label = (
            "Software news" if (candidate.gates or {}).get("_news_category")
            in {"software", "other"} else "AI news"
        )
    return [
        (news_label if kind == "news_item" else label)
        for kind, label in SOURCE_TAGS
        if kind in kinds and (
            kind != "github_commit_group" or owner or is_code_topic(candidate)
        )
    ]


def lane_for(candidate: TopicCandidate) -> str:
    """Which of the three content lanes this topic belongs to.

    Read from the evidence that produced it, so the label is a fact about the
    idea rather than a guess: news is flagged by the selector, code citations
    mean it came out of something built, and the rest is coaching.

    A workspace with idea lanes reads its lane off the cited evidence kind; the
    selector already enforced one lane's evidence per idea.
    """
    from tce.editorial import lane_profile

    profile = lane_profile.profile_for(getattr(candidate, "workspace_id", None))
    if profile is not None:
        for c in candidate.citations_private or []:
            lane = profile.lane_for_kind(c.get("source_kind")) if isinstance(c, dict) else None
            if lane is not None:
                return lane.key
        return "other"
    if candidate.freshness_role == "news":
        if (candidate.gates or {}).get("_news_category") in {"software", "other"}:
            return "other"
        return "ai_news"
    # 15-Oct: a topic he added anyway carries the lane he named ("Build" for Auth
    # Buddy); his own words cite no commit, so the evidence alone said coaching.
    override = (
        (candidate.gates or {}).get("_override") if isinstance(candidate.gates, dict) else None
    )
    chosen = override.get("lane") if isinstance(override, dict) else None
    if chosen in OWNER_LANES:
        return chosen
    if is_code_topic(candidate):
        return "build"
    if candidate.audience in ("coaches", "both"):
        return "coaching"
    return "other"


def reason_for(candidate: TopicCandidate, *, rank: int, slot: str) -> str:
    """The sentence shown beside the item. Composed from stored facts only."""
    clauses: list[str] = []
    if candidate.freshness_role == "news":
        clauses.append("it is timely")
    kinds = [
        c.get("source_kind")
        for c in (candidate.citations_private or [])
        if isinstance(c, dict)
    ]
    if "github_commit_group" in kinds:
        clauses.append("it connects to something you built")
    if "fathom_meeting" in kinds:
        clauses.append("it came out of a real conversation")
    reasons = [r for r in (candidate.reasons_to_care or []) if isinstance(r, str) and r.strip()]
    if reasons:
        clauses.append(reasons[0].strip().rstrip("."))

    if not clauses:
        return "In reserve." if slot == "reserve" else "In this week's list."
    lead = "Record first because" if (slot == "primary" and rank == 1) else "Here because"
    if len(clauses) == 1:
        body = clauses[0]
    else:
        body = ", ".join(clauses[:-1]) + " and " + clauses[-1]
    return f"{lead} {body}."


def lane_mix(ws: uuid.UUID | None, counts: dict[str, int]) -> str:
    """This week's mix line, "1 from your teaching · 2 from the practice room".

    29-Oct: Brant's pillars are names, and lowercased they read "1 the sacred flame";
    a profile with proper_lane_names keeps them as written.
    """
    from tce.editorial import lane_profile

    profile = lane_profile.profile_for(ws)
    proper = bool(profile is not None and profile.proper_lane_names)
    return " · ".join(
        f"{count} {label if proper else label.lower()}"
        for lane, count in sorted(counts.items())
        for label in (LANE_LABELS.get(lane, lane),)
    )


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


async def get_lineup(
    db: AsyncSession, ws: uuid.UUID, week_start: datetime
) -> WeeklyLineup | None:
    result = await db.execute(
        select(WeeklyLineup).where(
            WeeklyLineup.workspace_id == ws, WeeklyLineup.week_start == week_start
        )
    )
    return result.scalar_one_or_none()


async def videos_per_week(db: AsyncSession, ws: uuid.UUID) -> int:
    """His usual number of videos a week (the Settings page). Three until he sets it."""
    row = (
        await db.execute(select(EditorialSettings).where(EditorialSettings.workspace_id == ws))
    ).scalar_one_or_none()
    return row.videos_per_week if row is not None else default_videos_per_week(ws)


def default_videos_per_week(ws: uuid.UUID) -> int:
    """Three for the owner; a workspace with idea lanes starts from its profile's number
    (5-Oct: five for Matan, his minimum; he can record more, never capped)."""
    from tce.editorial.lane_profile import profile_for

    profile = profile_for(ws)
    if profile is not None and profile.videos_per_week:
        return profile.videos_per_week
    return DEFAULT_PRIMARY_SLOTS


async def post_rules(db: AsyncSession, ws: uuid.UUID) -> str:
    """How his posts must read (the Settings page). The no-call-to-action rule until he
    writes his own."""
    from tce.production.publishing import DEFAULT_POST_RULES

    row = (
        await db.execute(select(EditorialSettings).where(EditorialSettings.workspace_id == ws))
    ).scalar_one_or_none()
    text = (row.post_rules or "").strip() if row is not None else ""
    return text or DEFAULT_POST_RULES


async def set_post_rules(db: AsyncSession, ws: uuid.UUID, rules: str) -> str:
    from tce.production.publishing import DEFAULT_POST_RULES

    text = (rules or "").strip()
    if len(text) > 4000:
        raise LineupError("too_long", "keep the post rules under 4000 characters", status=400)
    row = (
        await db.execute(select(EditorialSettings).where(EditorialSettings.workspace_id == ws))
    ).scalar_one_or_none()
    if row is None:
        row = EditorialSettings(workspace_id=ws, videos_per_week=default_videos_per_week(ws))
        db.add(row)
    row.post_rules = text or None
    await db.flush()
    return text or DEFAULT_POST_RULES


async def set_videos_per_week(db: AsyncSession, ws: uuid.UUID, count: int) -> int:
    """Save his number, and apply it to this week and every week already started
    after it: a week he is in the middle of follows the setting he just chose."""
    limit = week_limit(ws)
    if not isinstance(count, int) or not MIN_VIDEOS_PER_WEEK <= count <= limit:
        raise LineupError(
            "bad_count",
            f"choose between {MIN_VIDEOS_PER_WEEK} and {limit} videos a week",
            status=400,
        )
    row = (
        await db.execute(select(EditorialSettings).where(EditorialSettings.workspace_id == ws))
    ).scalar_one_or_none()
    if row is None:
        db.add(EditorialSettings(workspace_id=ws, videos_per_week=count))
    else:
        row.videos_per_week = count
    weeks = await db.execute(
        select(WeeklyLineup).where(
            WeeklyLineup.workspace_id == ws, WeeklyLineup.week_start >= week_start_for(None)
        )
    )
    for week in weeks.scalars().all():
        if week.primary_slots != count:
            week.revision += 1
        week.primary_slots = count
    await db.flush()
    return count


async def ensure_lineup(
    db: AsyncSession, ws: uuid.UUID, week_start: datetime
) -> WeeklyLineup:
    """Get or create this week's lineup. Idempotent under two simultaneous opens."""
    existing = await get_lineup(db, ws, week_start)
    if existing is not None:
        return existing
    row = WeeklyLineup(
        workspace_id=ws,
        week_start=week_start,
        status="draft",
        revision=1,
        primary_slots=await videos_per_week(db, ws),
    )
    try:
        # A savepoint, so losing the race undoes this insert and nothing else.
        # 28-Sep review: every reader of this week creates its row now (the voice
        # lookups, the typed conversation), and a full rollback here threw away
        # what the caller had already done: a brief seeded a moment before was
        # lost, and the next read of a topic it had loaded raised MissingGreenlet.
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        if row in db:
            db.expunge(row)
        again = await get_lineup(db, ws, week_start)
        if again is None:  # pragma: no cover
            raise
        return again
    return row


# Take states that do not make a topic filmed. 28-Sep: a take only resting on the
# server ("uploaded", nothing run on it) is one he counts as "didn't film them
# yet"; a superseded one was replaced by a newer take and no longer says how far
# it got. Every state from transcribing to edited means he filmed it and the
# pipeline took it up.
_TAKE_NOT_FILMED = ("uploaded", "superseded")
# A step that stopped: it threw, the PC worker was away, the server restarted.
# The name says how the last step ended, not how far the take got (28-Sep
# review): a re-render of a finished edit that throws leaves "failed" on a take
# that still holds its transcript, its cut and its edited video. So a stopped
# take is filmed when the pipeline made something of it, and not when it
# stopped before a word was heard.
_TAKE_STOPPED = ("failed", "unavailable", "interrupted")


def _real_takes(ws: uuid.UUID, ids: list[uuid.UUID]) -> tuple[Any, ...]:
    """A take of his: one the Library still shows (not archived) of a topic that
    is not the pipeline's own synthetic test. "He has a take of it" and "he filmed
    it" both start from here, so the two can never disagree on what a take is."""
    return (
        RecordingUpload.workspace_id == ws,
        RecordingUpload.candidate_id.in_(ids),
        RecordingUpload.candidate_id.notin_(technical_candidate_ids(ws)),
        RecordingUpload.archived_at.is_(None),
    )


async def taken_candidate_ids(
    db: AsyncSession, ws: uuid.UUID, ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Which of these topics he has a take of, in any state, resting included.

    28-Sep, Ziv asked for this to be fixed: "Your 'need a decision' count may go
    up a little. Topics with only an unedited take now show there too." A take
    resting on the server is not filmed (the week still offers it for
    recording), but it is a decision already made: he stood in front of the
    camera for it. So an undecided topic with a take is not waiting for him. An
    archived take is one he set aside, and a synthetic test take was never his,
    so neither counts.
    """
    if not ids:
        return set()
    result = await db.execute(
        select(RecordingUpload.candidate_id).where(*_real_takes(ws, ids)).distinct()
    )
    return set(result.scalars())


async def filmed_candidate_ids(
    db: AsyncSession, ws: uuid.UUID, ids: list[uuid.UUID], *, since: datetime | None = None
) -> set[uuid.UUID]:
    """Which of these topics he has filmed. The one test for it.

    28-Sep: nothing marks a lineup item "recorded", and any upload marks the topic
    "recorded", even a take resting on the server, so neither status could say it.
    On the live week one topic had its captioned edit made and was still listed as
    planned, and another had only a resting take and was not filmed by his own
    word. Filmed means one of:

    - a take the Library still shows (not archived, not a synthetic pipeline
      test) that has moved past resting: transcribed, cut, in review or edited,
      or stopped on a step after the pipeline made something of it (a
      transcript, a cut, an edited video);
    - a take whose posts were written or went out, archived or not;
    - a topic marked published, which a post can only follow.

    The week, the carry into a new week, Today and the studio all ask this, so a
    filmed topic is never offered for recording again.

    With `since`, filmed from then on: only takes made since count, and a
    topic marked published does not by itself, since that mark carries no
    time. The tick asks this before saving a new script that was asked for
    earlier (status._filmed_since_asked).
    """
    if not ids:
        return set()
    technical = technical_candidate_ids(ws)
    after = (RecordingUpload.created_at >= since,) if since is not None else ()
    shown = (*_real_takes(ws, ids), *after)
    taken = await db.execute(
        select(RecordingUpload.candidate_id).where(
            *shown,
            RecordingUpload.status.notin_(_TAKE_NOT_FILMED + _TAKE_STOPPED),
        )
    )
    # Read in Python, not as IS NOT NULL: a JSON column can hold a JSON null,
    # and an empty transcript means nothing was heard. Stopped takes are few.
    stopped = await db.execute(
        select(
            RecordingUpload.candidate_id,
            RecordingUpload.transcript,
            RecordingUpload.edit_plan,
            RecordingUpload.edited_path,
        ).where(*shown, RecordingUpload.status.in_(_TAKE_STOPPED))
    )
    made_something = {
        row.candidate_id
        for row in stopped
        if row.transcript or row.edit_plan or row.edited_path
    }
    posted = await db.execute(
        select(RecordingUpload.candidate_id)
        .join(VideoPublication, VideoPublication.upload_id == RecordingUpload.id)
        .where(
            VideoPublication.workspace_id == ws,
            RecordingUpload.workspace_id == ws,
            RecordingUpload.candidate_id.in_(ids),
            RecordingUpload.candidate_id.notin_(technical),
            *after,
        )
    )
    published: set[uuid.UUID] = set()
    if since is None:
        published = set(
            (
                await db.execute(
                    select(TopicCandidate.id).where(
                        TopicCandidate.workspace_id == ws,
                        TopicCandidate.id.in_(ids),
                        TopicCandidate.id.notin_(technical),
                        TopicCandidate.status == "published",
                    )
                )
            ).scalars()
        )
    return set(taken.scalars()) | made_something | set(posted.scalars()) | published


# How long a take set with video on the server, never handed over, counts as
# recorded. The phone keeps an unstopped clip for a week (recording-resume.js
# KEEP_MS); two weeks also covers a stopped one waiting for TCE to open again.
_ON_THE_WAY_DAYS = 14
# Take set states before its video is built: not handed over yet, or being built.
_TAKE_SET_OPEN = ("draft", "recording", "finalizing")


async def on_the_way_candidate_ids(
    db: AsyncSession, ws: uuid.UUID, ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Which of these topics he recorded, with the video still arriving from his phone.

    10-Dec-2026, Ziv on a call: three videos recorded the day before were still on
    his phone, and Today offered the first one for recording again. "Don't offer me
    to record a video that was already recorded, even if it wasn't fully uploaded."

    Recorded here: a take set of the topic from the last two weeks, not handed over
    yet or being built, holding at least one piece of video on the server. A take
    set opened with nothing in it (a script opened and left) records nothing. This
    is not `filmed_candidate_ids`: the week carry and the repeat check keep their own
    rule, and the topic becomes filmed once its take arrives and is worked on.
    """
    if not ids:
        return set()
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=_ON_THE_WAY_DAYS)
    rows = await db.execute(
        select(RecordingSession.candidate_id)
        .join(RecordingClip, RecordingClip.session_id == RecordingSession.id)
        .join(RecordingChunk, RecordingChunk.clip_id == RecordingClip.id)
        .where(
            RecordingSession.workspace_id == ws,
            RecordingSession.candidate_id.in_(ids),
            RecordingSession.candidate_id.notin_(technical_candidate_ids(ws)),
            RecordingSession.status.in_(_TAKE_SET_OPEN),
            RecordingSession.created_at >= since,
        )
        .distinct()
    )
    return set(rows.scalars())


# An item that stays behind when the week turns over: marked filmed or dropped.
_ITEM_STAYS_BEHIND = ("recorded", "dropped")


async def carry_forward(db: AsyncSession, ws: uuid.UUID, lineup: WeeklyLineup) -> int:
    """Bring the topics he chose and has not recorded into the week that just started.

    28-Sep: "tce is showing 0 scripts ready despite the fact that I has around 8
    topics chosen for this week and didnt film them yet". The week key is Monday
    in Israel time, so at 00:00 on Monday "this week" became a new, empty list,
    and Today, the week page, the studio and the voice call all read that list.
    A topic he chose is his until he records it or changes his mind; the calendar
    turning over is neither.

    Runs once per week (`carried_at` is the marker), and only into the week that
    is current now: a week he opens ahead of time is filled when it arrives, and
    an old week is history. The source is the most recent earlier week that was
    a real week, which itself carried from the one before, so a topic follows him
    week after week. Any read of a week's list creates its row, so an old week
    looked at by date is an empty row that says nothing; a real week has topics,
    or ran its own carry (then an empty one is a week he emptied himself, and the
    week before it must not come back through it).

    What comes over: every item not marked filmed or dropped, whose topic he has
    not filmed (`filmed_candidate_ids`: a take resting on the server is not
    filming), and that is still chosen for this week (or was listed before
    decisions were kept). A rejected topic stays behind. A topic the engine
    withdrew (a re-run of the week's selection, a stale news idea) comes over
    when he chose it for this week: his choice outranks the engine's, as in
    `voice_agent.chosen_and_listed`; one he put away himself is no longer chosen.
    Slot and order are kept, after anything already in the new week. The old
    week is not touched. One revision for the whole carry.

    Returns how many topics came over.
    """
    if lineup.carried_at is not None:
        return 0
    if lineup.week_start != week_start_for(None):
        return 0

    # Today and the studio can open together on Monday morning. Lock the week's
    # row and read the marker again, so the second read waits for the first and
    # then finds it done instead of copying the same topics twice. SQLite ignores
    # FOR UPDATE; the unique (lineup, topic) key is the backstop there.
    await db.execute(
        select(WeeklyLineup)
        .where(WeeklyLineup.workspace_id == ws, WeeklyLineup.id == lineup.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if lineup.carried_at is not None:
        return 0

    has_topics = (
        select(WeeklyLineupItem.id)
        .where(
            WeeklyLineupItem.workspace_id == ws,
            WeeklyLineupItem.lineup_id == WeeklyLineup.id,
        )
        .exists()
    )
    source = (
        await db.execute(
            select(WeeklyLineup)
            .where(
                WeeklyLineup.workspace_id == ws,
                WeeklyLineup.week_start < lineup.week_start,
                or_(has_topics, WeeklyLineup.carried_at.is_not(None)),
            )
            .order_by(WeeklyLineup.week_start.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    lineup.carried_at = datetime.now(UTC).replace(tzinfo=None)
    lineup.carried_from_lineup_id = source.id if source is not None else None
    if source is None:
        await db.flush()
        return 0

    old = await list_items(db, ws, source.id)
    here = await list_items(db, ws, lineup.id)
    listed = {i.candidate_id for i in here}
    next_rank = {slot: sum(1 for i in here if i.slot == slot) for slot in LINEUP_SLOTS}
    ids = [i.candidate_id for i in old]
    candidates = await _candidates_by_id(db, ws, ids)
    decisions: dict[uuid.UUID, str | None] = {}
    if ids:
        rows = await db.execute(
            select(TopicDecision).where(
                TopicDecision.workspace_id == ws, TopicDecision.candidate_id.in_(ids)
            )
        )
        decisions = {d.candidate_id: d.decision for d in rows.scalars()}
    filmed = await filmed_candidate_ids(db, ws, ids)

    carried = 0
    for item in old:  # already in slot, then rank, order
        candidate = candidates.get(item.candidate_id)
        if (
            item.candidate_id in listed
            or item.slot not in LINEUP_SLOTS
            or item.status in _ITEM_STAYS_BEHIND
            or candidate is None
            or candidate.status == "rejected"
            or item.candidate_id in filmed
            # Taken back, saved for later, marked to think about or put away since.
            or decisions.get(item.candidate_id, "this_week") != "this_week"
            # Withdrawn and never chosen in his own words: nothing outranks it.
            or (candidate.status == "withdrawn" and item.candidate_id not in decisions)
        ):
            continue
        next_rank[item.slot] += 1
        rank = next_rank[item.slot]
        db.add(
            WeeklyLineupItem(
                workspace_id=ws,
                lineup_id=lineup.id,
                candidate_id=item.candidate_id,
                packet_id=item.packet_id,
                rank=rank,
                slot=item.slot,
                lane=item.lane,
                # Written for its new place: "Record first because" belongs to
                # whichever topic is first in this week, not the one that was.
                reason=reason_for(candidate, rank=rank, slot=item.slot),
                status=item.status,
                added_by=item.added_by,
            )
        )
        listed.add(item.candidate_id)
        carried += 1
    if carried:
        lineup.revision += 1
        lineup.updated_by = "carried"
    await db.flush()
    return carried


async def current_lineup(db: AsyncSession, ws: uuid.UUID) -> WeeklyLineup:
    """This week's list, with last week's unrecorded topics in it.

    The one way to read "this week": Today, the week page, the studio queue, the
    voice call and the typed conversation all come through here, so none of them
    can show an empty week that the others would have filled. It writes on the
    first read of a new week, so a caller that only reads still commits.
    """
    lineup = await ensure_lineup(db, ws, week_start_for(None))
    await carry_forward(db, ws, lineup)
    return lineup


async def list_items(
    db: AsyncSession, ws: uuid.UUID, lineup_id: uuid.UUID
) -> list[WeeklyLineupItem]:
    result = await db.execute(
        select(WeeklyLineupItem)
        .where(
            WeeklyLineupItem.workspace_id == ws,
            WeeklyLineupItem.lineup_id == lineup_id,
        )
        .order_by(WeeklyLineupItem.slot.asc(), WeeklyLineupItem.rank.asc())
    )
    return list(result.scalars().all())


async def _candidates_by_id(
    db: AsyncSession, ws: uuid.UUID, ids: list[uuid.UUID]
) -> dict[uuid.UUID, TopicCandidate]:
    if not ids:
        return {}
    result = await db.execute(
        select(TopicCandidate).where(
            TopicCandidate.workspace_id == ws, TopicCandidate.id.in_(ids)
        )
    )
    return {c.id: c for c in result.scalars().all()}


async def _latest_packets(
    db: AsyncSession, ws: uuid.UUID, candidate_ids: list[uuid.UUID]
) -> dict[uuid.UUID, RecordingPacket]:
    """Newest non-superseded packet per candidate, so the week can say 'script ready'."""
    if not candidate_ids:
        return {}
    result = await db.execute(
        select(RecordingPacket)
        .where(
            RecordingPacket.workspace_id == ws,
            RecordingPacket.candidate_id.in_(candidate_ids),
        )
        .order_by(RecordingPacket.version.asc())
    )
    newest: dict[uuid.UUID, RecordingPacket] = {}
    for packet in result.scalars().all():
        if packet.status == "superseded":
            continue
        newest[packet.candidate_id] = packet
    return newest


async def ready_script(
    db: AsyncSession, ws: uuid.UUID, candidate_id: uuid.UUID
) -> RecordingPacket | None:
    """The topic's current script when it is ready to record, whatever week it is in.

    The same test the week uses for "script ready", for a topic he names from
    outside the week (the studio opens a topic he asks for by name).
    """
    packet = (await _latest_packets(db, ws, [candidate_id])).get(candidate_id)
    return packet if _script_state(packet) == "ready" else None


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _check_revision(lineup: WeeklyLineup, expected: int | None) -> None:
    if expected is not None and expected != lineup.revision:
        raise LineupError(
            "conflict",
            (
                f"This week changed somewhere else (you had revision {expected}, it is "
                f"now {lineup.revision}). Nothing was moved."
            ),
            status=409,
            current_revision=lineup.revision,
        )


async def _renumber(db: AsyncSession, ws: uuid.UUID, lineup_id: uuid.UUID) -> None:
    """Keep ranks contiguous from 1 inside each slot.

    Gaps are how "Move up" starts behaving unpredictably three taps in, so they
    are closed after every mutation rather than tolerated.
    """
    for slot in LINEUP_SLOTS:
        result = await db.execute(
            select(WeeklyLineupItem)
            .where(
                WeeklyLineupItem.workspace_id == ws,
                WeeklyLineupItem.lineup_id == lineup_id,
                WeeklyLineupItem.slot == slot,
            )
            .order_by(WeeklyLineupItem.rank.asc(), WeeklyLineupItem.created_at.asc())
        )
        for index, item in enumerate(result.scalars().all(), start=1):
            if item.rank != index:
                item.rank = index
    await db.flush()


async def add_topic(
    db: AsyncSession,
    ws: uuid.UUID,
    lineup: WeeklyLineup,
    candidate: TopicCandidate,
    *,
    slot: str = "primary",
    added_by: str | None = None,
    rank: int | None = None,
) -> WeeklyLineupItem:
    """Put a topic in the week, in the slot asked for.

    His number of videos a week is his usual week, not a wall (26-Sep: "I need to
    be able to promote more than the slots defined if I have a good week. nothing
    wrong with it."). A topic past that number goes into the week like any other;
    it used to be moved to reserve behind his back.

    `rank` puts it back at a known place (the one it was taken out of) instead of
    at the end, moving the ones below it down one. It is ignored when the topic
    overflows into reserve, because that place was in the other list.
    """
    if slot not in LINEUP_SLOTS:
        raise LineupError("bad_slot", f"unknown slot {slot}", status=400)

    existing = await db.execute(
        select(WeeklyLineupItem).where(
            WeeklyLineupItem.workspace_id == ws,
            WeeklyLineupItem.lineup_id == lineup.id,
            WeeklyLineupItem.candidate_id == candidate.id,
        )
    )
    found = existing.scalar_one_or_none()
    if found is not None:
        return found

    items = await list_items(db, ws, lineup.id)
    wanted_slot = slot

    siblings = [i for i in items if i.slot == slot]
    at = len(siblings) + 1
    if rank is not None and slot == wanted_slot and 1 <= rank < at:
        for sibling in siblings:
            if sibling.rank >= rank:
                sibling.rank += 1
        at = rank
    item = WeeklyLineupItem(
        workspace_id=ws,
        lineup_id=lineup.id,
        candidate_id=candidate.id,
        rank=at,
        slot=slot,
        lane=lane_for(candidate),
        reason=reason_for(candidate, rank=at, slot=slot),
        status="planned",
        added_by=added_by,
    )
    db.add(item)
    lineup.revision += 1
    lineup.updated_by = added_by
    await db.flush()
    if at != len(siblings) + 1:
        await _renumber(db, ws, lineup.id)
    return item


async def remove_topic(
    db: AsyncSession,
    ws: uuid.UUID,
    lineup: WeeklyLineup,
    candidate_id: uuid.UUID,
    *,
    removed_by: str | None = None,
) -> None:
    result = await db.execute(
        select(WeeklyLineupItem).where(
            WeeklyLineupItem.workspace_id == ws,
            WeeklyLineupItem.lineup_id == lineup.id,
            WeeklyLineupItem.candidate_id == candidate_id,
        )
    )
    item = result.scalar_one_or_none()
    if item is None:
        return
    if item.status == "recorded":
        raise LineupError(
            "recorded",
            "that one is already recorded, so it stays in the week",
            status=409,
        )
    await db.delete(item)
    lineup.revision += 1
    lineup.updated_by = removed_by
    await db.flush()
    await _renumber(db, ws, lineup.id)


async def _live_candidate(
    db: AsyncSession, ws: uuid.UUID, candidate_id: Any
) -> TopicCandidate | None:
    """A topic that may be put (back) in a week: this workspace's, and neither
    rejected nor put away since."""
    try:
        cid = uuid.UUID(str(candidate_id))
    except (TypeError, ValueError):
        return None
    result = await db.execute(
        select(TopicCandidate).where(
            TopicCandidate.workspace_id == ws,
            TopicCandidate.id == cid,
            TopicCandidate.status.notin_(("rejected", "withdrawn")),
        )
    )
    return result.scalar_one_or_none()


async def apply_order(
    db: AsyncSession,
    ws: uuid.UUID,
    lineup: WeeklyLineup,
    order: list[dict[str, Any]],
    *,
    create_missing: bool = False,
    added_by: str | None = None,
) -> None:
    """Set slot and rank for every named item. Unnamed items keep their place.

    Called by the change-set engine for `reorder_week` and by the direct reorder
    endpoint. It does not bump `revision`; the caller owns that, so one user
    action is one revision even when it moves three items.

    `create_missing` is for undo only: an order recorded before a topic was taken
    out names that topic, and putting the order back has to put the topic back
    too. Without it a named topic that is not in the week is skipped, which is
    what the direct reorder endpoint wants. A topic rejected or put away since is
    never brought back; the caller checks the result and says so.
    """
    items = {str(i.candidate_id): i for i in await list_items(db, ws, lineup.id)}
    for entry in order:
        if not isinstance(entry, dict):
            continue
        item = items.get(str(entry.get("candidate_id")))
        if item is None:
            if not create_missing:
                continue
            candidate = await _live_candidate(db, ws, entry.get("candidate_id"))
            if candidate is None:
                continue
            slot = entry.get("slot") if entry.get("slot") in LINEUP_SLOTS else "primary"
            rank = entry.get("rank")
            rank = rank if isinstance(rank, int) and rank > 0 else len(items) + 1
            item = WeeklyLineupItem(
                workspace_id=ws,
                lineup_id=lineup.id,
                candidate_id=candidate.id,
                rank=rank,
                slot=slot,
                lane=lane_for(candidate),
                reason=reason_for(candidate, rank=rank, slot=slot),
                status="planned",
                added_by=added_by,
            )
            db.add(item)
            items[str(candidate.id)] = item
            continue
        slot = entry.get("slot")
        if slot in LINEUP_SLOTS:
            item.slot = slot
        rank = entry.get("rank")
        if isinstance(rank, int) and rank > 0:
            item.rank = rank
    await db.flush()
    await _renumber(db, ws, lineup.id)


async def apply_move(
    db: AsyncSession, ws: uuid.UUID, lineup: WeeklyLineup, move: dict[str, Any]
) -> None:
    """One relative move: first / up / down / slot change / remove.

    Relative verbs exist because the phone has buttons, not a drag surface, and
    "Make first" has to mean the same thing whether the list has two items or
    seven.
    """
    if not isinstance(move, dict):
        return
    candidate_id = move.get("candidate_id")
    if not candidate_id:
        return
    items = await list_items(db, ws, lineup.id)
    target = next((i for i in items if str(i.candidate_id) == str(candidate_id)), None)
    if target is None:
        raise LineupError("not_in_week", "that topic is not in this week", status=404)

    action = move.get("action") or "rank"
    if action == "remove":
        await remove_topic(db, ws, lineup, target.candidate_id)
        return

    if action == "slot":
        slot = move.get("slot")
        if slot not in LINEUP_SLOTS:
            raise LineupError("bad_slot", f"unknown slot {slot}", status=400)
        if slot != target.slot:
            target.slot = slot
            target.rank = sum(1 for i in items if i.slot == slot) + 1
        await db.flush()
        await _renumber(db, ws, lineup.id)
        return

    siblings = sorted(
        (i for i in items if i.slot == target.slot), key=lambda i: i.rank
    )
    position = siblings.index(target)
    if action == "first":
        new_position = 0
    elif action == "up":
        new_position = max(0, position - 1)
    elif action == "down":
        new_position = min(len(siblings) - 1, position + 1)
    elif action == "rank":
        wanted = move.get("rank")
        if not isinstance(wanted, int):
            raise LineupError("bad_rank", "a position is required", status=400)
        new_position = max(0, min(len(siblings) - 1, wanted - 1))
    else:
        raise LineupError("bad_action", f"unknown move {action}", status=400)

    siblings.insert(new_position, siblings.pop(position))
    for index, item in enumerate(siblings, start=1):
        item.rank = index
    await db.flush()


async def move(
    db: AsyncSession,
    ws: uuid.UUID,
    lineup: WeeklyLineup,
    move_spec: dict[str, Any],
    *,
    expected_revision: int | None = None,
    moved_by: str | None = None,
) -> WeeklyLineup:
    """Guarded single move: the endpoint path, with the conflict check."""
    _check_revision(lineup, expected_revision)
    await apply_move(db, ws, lineup, move_spec)
    lineup.revision += 1
    lineup.updated_by = moved_by
    await db.flush()
    return lineup


# ---------------------------------------------------------------------------
# The week follows the decision
# ---------------------------------------------------------------------------


async def follow_decision(
    db: AsyncSession,
    ws: uuid.UUID,
    candidate: TopicCandidate,
    decision: TopicDecision | None,
    *,
    by: str | None = None,
) -> dict[str, Any]:
    """Keep this week's list in step with the topic's decision.

    Choosing a topic for this week and listing it are one act from his side, so
    un-choosing it (later, discuss, away, or back to undecided) takes it off the
    list as well; otherwise "saved for later" and "in this week" are both true at
    once. Where it stood is kept on the decision, so choosing it again this week
    (a restore, an undo) puts it back at that place rather than at the end.

    A recorded item stays: `remove_topic` refuses, and the caller's decision is
    refused with it, so nothing is half done.

    Returns {"placed": {slot, rank, revision} | None, "added": bool,
    "removed": {slot, rank} | None, "week_start": the week's date as text,
    "lineup_id": the list it changed or None}, so a caller that records the write
    can say later which week's list it touched.

    The week is read through `current_lineup`, so on the Monday a week turns over
    a topic still chosen from last week is found on the new list (and choosing it
    again is not an addition). A caller that changes the decision first should
    read the week before it does (the decide route does), or the topic it is
    taking off was never carried and its place is lost.
    """
    week_start = week_start_for(None)
    week_label = week_start.date().isoformat()
    now = decision.decision if decision is not None else None

    if now == "this_week":
        lineup = await current_lineup(db, ws)
        listed = {i.candidate_id for i in await list_items(db, ws, lineup.id)}
        place = dict((decision.week_place if decision is not None else None) or {})
        here = place.get("week_start") == week_label
        slot = place.get("slot") if here and place.get("slot") in LINEUP_SLOTS else "primary"
        rank = place.get("rank") if here and isinstance(place.get("rank"), int) else None
        item = await add_topic(db, ws, lineup, candidate, slot=slot, rank=rank, added_by=by)
        added = candidate.id not in listed
        if added and decision is not None:
            decision.week_place = None
            await db.flush()
        return {
            "placed": {"slot": item.slot, "rank": item.rank, "revision": lineup.revision},
            "added": added,
            "removed": None,
            "week_start": week_label,
            "lineup_id": str(lineup.id),
        }

    untouched = {
        "placed": None,
        "added": False,
        "removed": None,
        "week_start": week_label,
        "lineup_id": None,
    }
    lineup = await get_lineup(db, ws, week_start)
    if lineup is None:
        return untouched
    await carry_forward(db, ws, lineup)
    item = next(
        (i for i in await list_items(db, ws, lineup.id) if i.candidate_id == candidate.id),
        None,
    )
    if item is None:
        return untouched
    removed = {"slot": item.slot, "rank": item.rank}
    await remove_topic(db, ws, lineup, candidate.id, removed_by=by)
    if decision is not None:
        decision.week_place = {"week_start": week_label, **removed}
        await db.flush()
    return {**untouched, "removed": removed, "lineup_id": str(lineup.id)}


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _item_to_json(
    item: WeeklyLineupItem,
    candidate: TopicCandidate | None,
    packet: RecordingPacket | None,
    *,
    filmed: bool = False,
    on_the_way: bool = False,
    request: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "candidate_id": str(item.candidate_id),
        "packet_id": str(packet.id) if packet else None,
        "packet_version": packet.version if packet else None,
        "title": candidate.title if candidate else "(missing topic)",
        "big_idea": candidate.lesson if candidate else "",
        "rank": item.rank,
        "slot": item.slot,
        "lane": item.lane,
        "lane_label": LANE_LABELS.get(item.lane, item.lane),
        "source_tags": source_tags(candidate) if candidate else [],
        **owner_source_fields(candidate),
        "reason": item.reason,
        "status": item.status,
        # The one thing the week has to be honest about: is there a script yet.
        "script_state": _script_state(packet),
        # A script asked for and not saved yet (status.packet_requests). With
        # "pending" it finishes by itself, so the card says when instead of
        # offering "Prepare the script" again (28-Sep-2026). Over a script he
        # already has, only a new one on its way (status.rewrite_request).
        "script_request": request,
        # Filmed already (`filmed_candidate_ids`). It stays in its week, so the
        # week shows what he did, and nothing offers to record it again.
        "filmed": filmed,
        # Recorded, its video still arriving from his phone (`on_the_way_candidate_ids`,
        # 10-Dec-2026). Not filmed yet, and not offered for recording either.
        "on_the_way": on_the_way,
    }


def _script_state(packet: RecordingPacket | None) -> str:
    if packet is None:
        return "none"
    if packet.status in ("ready", "exported"):
        return "ready"
    return packet.status or "draft"


async def lineup_to_json(
    db: AsyncSession, ws: uuid.UUID, lineup: WeeklyLineup
) -> dict[str, Any]:
    items = await list_items(db, ws, lineup.id)
    candidate_ids = [i.candidate_id for i in items]
    candidates = await _candidates_by_id(db, ws, candidate_ids)
    packets = await _latest_packets(db, ws, candidate_ids)
    filmed = await filmed_candidate_ids(db, ws, candidate_ids)
    arriving = await on_the_way_candidate_ids(db, ws, candidate_ids)
    from tce.editorial import status as job_status

    requests = await job_status.packet_requests(db, ws, candidate_ids)

    rendered = [
        _item_to_json(
            item,
            candidates.get(item.candidate_id),
            packets.get(item.candidate_id),
            filmed=item.candidate_id in filmed,
            on_the_way=item.candidate_id in arriving and item.candidate_id not in filmed,
            request=(
                requests.get(item.candidate_id)
                if item.candidate_id not in packets
                else job_status.rewrite_request(requests.get(item.candidate_id))
            ),
        )
        for item in items
    ]
    primary = [r for r in rendered if r["slot"] == "primary"]
    reserve = [r for r in rendered if r["slot"] == "reserve"]

    counts: dict[str, int] = {}
    for row in primary:
        counts[row["lane"]] = counts.get(row["lane"], 0) + 1
    mix = lane_mix(ws, counts)

    from tce.editorial import news_rules

    owner = news_rules.owner_policy(ws)
    source_counts = {"calls": 0, "builds": 0, "news": 0, "other": 0}
    if owner:
        from tce.editorial import packets as packets_module, video_formats
        from tce.editorial.topic_video_details import add_video_details

        add_video_details(ws, lineup.week_start.date().isoformat(), rendered, candidates, packets)

        for row in rendered:
            cid = uuid.UUID(row["candidate_id"])
            candidate = candidates.get(cid)
            if candidate:
                row["timing"] = packets_module.format_script_check(candidate, packets.get(cid))
        for row in primary:
            category = row.get("source_category") or "other"
            source_counts[category] += 1
        mix = " · ".join(
            f"{source_counts[key]} {SOURCE_CATEGORY_LABELS[key].lower()}"
            for key in ("calls", "builds", "news")
            if source_counts[key]
        )
        if source_counts["other"]:
            extra = f"{source_counts['other']} other idea"
            ending = "s" if source_counts["other"] != 1 else ""
            mix = " · ".join(filter(None, (mix, extra + ending)))

    else:
        from tce.editorial.lane_profile import planned_length

        for row in rendered:
            candidate = candidates.get(uuid.UUID(row["candidate_id"])) if row["candidate_id"] else None
            if length := planned_length(candidate):
                row["video_format"] = row["video_length"] = length

    return {
        "lineup_id": str(lineup.id),
        "week_start": lineup.week_start.date().isoformat(),
        "status": lineup.status,
        "revision": lineup.revision,
        "primary_slots": lineup.primary_slots,
        # A good week: how many past his usual number. Shown, never refused.
        "over_by": max(0, len(primary) - lineup.primary_slots),
        "primary": primary,
        "reserve": reserve,
        # Information, not a rule. An unbalanced week is visible and allowed.
        "mix": mix,
        **({"source_counts": source_counts, "format_targets": video_formats.split_targets(lineup.primary_slots)} if owner else {}),
        # Scripts waiting to be filmed: a filmed topic's script is used (28-Sep), and
        # so is one he recorded whose video is still arriving (10-Dec).
        "ready_count": sum(
            1
            for r in primary
            if r["script_state"] == "ready" and not r["filmed"] and not r["on_the_way"]
        ),
    }
