"""Editorial selector: evidence moments -> ranked, gated topic candidates.

Pool: EVERY active moment of this workspace from the week (Monday to Monday in Israel
time), plus a bounded evergreen reserve of earlier moments no selected/recorded/published
candidate has used yet (round robin across sources, omitted count reported). Sources that
are excluded, failed, unavailable, reverted or low-signal never enter the pool, and
neither do stale moments.

The pool is split into bounded shards (sources kept together), one subscription LLM job
per shard, so a busy late-week source can never push earlier evidence out of view. Each
shard must account for every moment it was shown; moments the model skipped are reported
as unaccounted, never invented into rejections. If any shard does not finish, nothing is
saved and every shard's state is reported; retrying the same run resumes the same jobs.

Each job proposes candidates and explicit rejections. Code then
enforces what the model cannot be trusted to: all four gates with reasons, citations
that exist in this workspace's pool, no measured outcome without a measured moment,
uncertainty carried as public-safety notes, and no quota padding. Rejections are
persisted as `status=rejected, origin=selector_rejected` rows for later sampling.
"""

from __future__ import annotations

from copy import deepcopy

import asyncio
import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from tce import llm as _llm
from tce.editorial import filmed_repeats, lane_profile, lineup, news_rules, solution_names
from tce.editorial.common import (
    ORIGIN_AGENT_TALK,
    ORIGIN_OWNER_OVERRIDE,
    ORIGIN_SELECTOR,
    ORIGIN_SELECTOR_REJECTED,
    WEEK_TIMEZONE,
    SessionSource,
    candidate_to_json,
    coerce_uuid,
    job_can_requeue,
    job_prompt_text,
    open_session,
    parse_selection_header,
    replay_request,
    selection_key_text,
    week_bounds,
    week_source_window,
)
from tce.editorial.dedupe import find_duplicate
from tce.editorial.feedback import summarize_feedback
from tce.evidence.moments import QUESTION_PREFIX, WENT_WRONG_PREFIX
from tce.llm import LLMRequest, LLMUnavailable
from tce.models.editorial import (
    REJECTION_GATES,
    EvidenceMoment,
    EvidenceSource,
    TopicCandidate,
)
from tce.models.llm_job import LLMJob
from tce.services.strategy_loader import load_effective_strategy

# v2: sharded full-week coverage with explicit per-moment accounting
PROMPT_VERSION = "editorial_selection.v3"
JOB_TYPE = "editorial_selection"
AGENT_NAME = "editorial_selector"
MAX_CANDIDATES_CAP = 6
# Week moments are never capped; they are split into jobs of at most SHARD_SIZE moments.
SHARD_SIZE = 40
# Keep provider pressure bounded while still processing every shard.
MAX_IN_FLIGHT_SHARDS = 3
RESERVE_POOL_LIMIT = 30
OWNER_HISTORICAL_BUILD_SLOTS = 8
EXCERPT_CHARS = 600

EXCLUDED_FETCH_STATUSES = ("excluded", "failed", "unavailable")
USED_STATUSES = ("selected", "recorded", "published")
# On his list: waiting to be recorded, or already acted on. Withdrawn and rejected
# rows are NOT on it, so a lesson he put away may be raised again by fresh evidence.
LIVE_STATUSES = ("proposed", "selected", "recorded", "published")
ON_THE_LIST_LIMIT = 120

CLAIM_SUPPORT = {
    "measured": 1.0,
    "demonstrated": 0.9,
    "quoted": 0.8,
    "paraphrased": 0.7,
    "inferred": 0.4,
}

# Outcome / result language. Advice in the imperative ("reduce your admin") is fine;
# stated results ("reduced admin by half", "doubled bookings", "30%") need a measured moment.
# "Saved" is a result only with what was saved after it (saved time, saved him five hours,
# saved the client money) or before it (hours saved). Bare "saved" is mostly the storage
# word ("before anything is sent or saved", "a saved rule"): 22 of 49 outcome rejections
# in 45 days named it, nearly all in that sense (T-22611, 18-Nov).
_OUTCOME_LANGUAGE = re.compile(
    r"\b(?:saved\s+(?:(?:us|them|him|her|me|you)\b|"
    r"(?:the|a|an)\s+(?:day|deal|client|launch|event|business|project)\b|"
    r"(?!(?:its|their|your|his|her|our|my|the|a|an)\b)(?:\w+\s+)??"
    r"(?:\d|[$€£₪]|hours?\b|minutes?\b|days?\b|weeks?\b|weekends?\b|months?\b|time\b|"
    r"money\b|costs?\b|conversations?\b|relationships?\b|clients?\b|customers?\b|deals?\b|"
    r"bookings?\b|sales\b|leads?\b))|(?:time|hours|minutes|days|money)\s+saved|"
    r"increased|grew|doubled|tripled|boosted|reduced|cut\s+\w*\s*(?:by|in half)|"
    r"halved|improved\s+\w+\s+by|more\s+(?:clients|sales|bookings|leads|revenue|inquiries)|"
    r"fewer\s+(?:errors|no-shows|complaints|cancellations)|revenue|roi|return on investment|"
    r"conversion rate|\d+(?:\.\d+)?\s*(?:%|percent|x\b|times\s+(?:more|faster)))",
    re.IGNORECASE,
)

_SYSTEM_TEMPLATE = """\
You are the editorial selector for {editorial_scope}. You act like an editor \
who was in the room: you pick the few ideas from real evidence (his calls and his team's \
work) that are worth him saying on camera this week.

{audience_brief} No call to action: an idea never asks the viewer for \
anything (no strategy session, no booking, no comment, DM or follow asks). His post rules, \
given with the strategy, win over any call to action the strategy mentions. Never \
prices, never a giveaway.

Every candidate must pass ALL four gates, each with a one-sentence reason:
{audience_gates}
- concrete_supported_substance: the cited moments actually support the lesson as stated
- connects_to_ziv_work: it grows out of Ziv's coaching or his team's delivery

Rules:
{pitch_rules}
- Cite only moment ids from the pool. Never invent ids.
- Claims discipline: built, tested, deployed, used and measured are different. Never state \
an outcome (saved, grew, increased, percentages, more clients) unless a cited moment has \
claim_type "measured".
- Low speaker confidence or a translation label means paraphrase only, never quote; say so \
in public_safety_notes.
- Keep credentials, client and customer identities, customer words, sensitive personal \
stories and money figures out of title, lesson and public_angle.
- A VERIFIED PUBLIC SOLUTION shown with a moment is safe to name when that actual \
solution is central to the story. Otherwise lead with the lesson and leave the \
solution as supporting context. Never turn a repo slug, a client name, or a guessed \
product name into a public claim.
- Set primary_moment_id to the cited moment that initiated the idea. A call \
remains call-led if a commit only supports it. A commit remains build-led if a \
call only supports it. For news-led ideas choose the news moment. Leave it empty \
when mixed evidence does not establish the initiator.
- Set solution_central true only when explaining the named solution's actual \
behavior is essential to the story. A general coaching lesson drawn from a build \
remains lesson-first. Leave this false or absent when unsure.
- Do NOT fill a quota. Return fewer candidates, or none, when evidence is weak.
- Every moment you considered and did not use for a candidate goes in rejections with the \
gate it failed and a reason, so the editor can review what was left out.
- freshness_role is "evergreen" unless the idea depends on current news; "news" ideas need \
a verification_note naming what must be checked before recording.
- Scores are 0-5: owner_relevance (how useful to the owner's week), useful_lesson (can the \
reader do something with it), support_strength (how directly the evidence supports it).

Return only JSON matching the schema."""


SYSTEM_PROMPT = _SYSTEM_TEMPLATE.format(
    editorial_scope="Ziv Raviv's coaching content",
    audience_brief=(
        "Apply the strategy you are given. In short: audience is coaches first, event-industry "
        "small business owners second. The offer is Super Coaching (coaching plus AI integration "
        "inside the client's business)."
    ),
    audience_gates=(
        "- small_service_business: applies to a small owner-led service business\n"
        "- coach_or_event_owner_relevance: a coach or event-business owner would use it in "
        "day-to-day work"
    ),
    pitch_rules=(
        "- One lesson per candidate. The idea is the decision or lesson, not the product release.\n"
        "- Keep coaching lessons that do not mention AI. Do not turn ideas into AI news commentary."
    ),
)
OWNER_SYSTEM_PROMPT = _SYSTEM_TEMPLATE.format(
    editorial_scope="Ziv Raviv's recording week",
    audience_brief=(
        "Ziv records coaching, software he has built, AI news, and copy decisions. His "
        "audiences include coaches, event owners, AI builders and small-business operators. "
        "His own businesses and software are sources of demonstrable examples."
    ),
    audience_gates=(
        "- small_service_business: a small business can apply the idea, including through "
        "the person building or running its software.\n"
        "- coach_or_event_owner_relevance: name a concrete decision or job for one of Ziv's "
        "audiences. Use audience builders_operators for AI builders or small-business operators "
        "when the practical workflow matters to them."
    ),
    pitch_rules=(
        "- For a build, try an on-screen demonstration first. What triggers the software, what "
        "does it do, and what can the viewer see? Lead the title and lesson with the actual "
        "capability. A product demonstration can be the whole video. Use a verified public "
        "name when supplied and central. Reject routine changes without a useful, supported "
        "demonstration.\n"
        "- For a sourced AI release, identify what changed and a test the viewer could run. "
        "For copy, use an evidenced wording decision, its reader and the promise it makes. "
        "Keep useful coaching ideas. Apply the same citation and claim gates to every idea.\n"
        "- CLIENT QUESTIONS (15-Dec): a moment whose lesson_summary starts with \"Client "
        "question:\" is something an owner really asked him. These make his clearest videos: "
        "one question, answered. Prefer it over a general lesson of equal strength. Cite the "
        "question moment AND at least one moment of his own that answers it. When several "
        "moments ask the same thing, cite them all: that is how often it comes up. Title the "
        "idea with the problem in plain general words, never the asker's words.\n"
        "- WENT WRONG (15-Dec): a moment whose lesson_summary starts with \"Went wrong:\" is a "
        "bad moment of his own and what he did. Owners rarely hear those, so it can carry a "
        "video by itself. Keep it his story: what happened, what he did, what he does now. "
        "Never blame or describe a client."
    ),
)
OWNER_AUDIENCE = "builders_operators"

_GATE_SCHEMA = {
    "type": "object",
    "properties": {"pass": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["pass", "reason"],
}

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "moment_ids": {"type": "array", "items": {"type": "string"}},
                    "primary_moment_id": {"type": "string"},
                    "solution_central": {"type": "boolean"},
                    "title": {"type": "string"},
                    "lesson": {"type": "string"},
                    "audience": {"type": "string", "enum": ["coaches", "event_owners", "both"]},
                    "reasons_to_care": {"type": "array", "items": {"type": "string"}},
                    "public_angle": {"type": "string"},
                    "public_safety_notes": {"type": "string"},
                    "gates": {
                        "type": "object",
                        "properties": {g: _GATE_SCHEMA for g in REJECTION_GATES},
                        "required": list(REJECTION_GATES),
                    },
                    "freshness_role": {"type": "string", "enum": ["evergreen", "news"]},
                    "verification_note": {"type": "string"},
                    "scores": {
                        "type": "object",
                        "properties": {
                            "owner_relevance": {"type": "number"},
                            "useful_lesson": {"type": "number"},
                            "support_strength": {"type": "number"},
                        },
                    },
                },
                "required": ["moment_ids", "title", "lesson", "audience", "public_angle", "gates"],
            },
        },
        "rejections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "moment_ids": {"type": "array", "items": {"type": "string"}},
                    "gate": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["moment_ids", "reason"],
            },
        },
    },
    "required": ["candidates", "rejections"],
}
OWNER_OUTPUT_SCHEMA = deepcopy(OUTPUT_SCHEMA)
_owner_candidate_fields = OWNER_OUTPUT_SCHEMA["properties"]["candidates"]["items"]["properties"]
_owner_candidate_fields["audience"]["enum"].append(OWNER_AUDIENCE)
_owner_candidate_fields["copywriting_lesson"] = {
    "type": "boolean",
    "description": "True when the cited evidence supports a decision about what to write for a reader, offer or message.",
}
_owner_candidate_fields["software_demo"] = {
    "type": "boolean",
    "description": "True only for a GitHub-backed software capability that is the subject of the video. "
                   "Describe the input, software behavior and visible proof in public_angle. "
                   "A writing or coaching lesson found in a repository is false.",
}
OWNER_OUTPUT_SCHEMA["properties"]["candidates"]["items"]["required"].extend(["copywriting_lesson", "software_demo"])
SOFTWARE_HUNT = "REQUESTED SUBJECT: filmable software built by the team."

_LENGTH_BRIEFS = {
    "short": "10-20 seconds. Show one small action and its visible payoff in a single shot. Skip the backstory.",
    "medium": "30-60 seconds. Teach one decision through a concrete worked example and show how to check it.",
    "regular": "2-3 minutes. Use a supported story or walkthrough with context, a turning point and a takeaway.",
}


def _length_brief(lengths: list[str]) -> str:
    return (
        "\nFind only ideas that fit one of the requested lengths below. Set video_format on every "
        "candidate. Pick the best fit for each lesson and vary the lengths when the evidence supports it. "
        "Write the actual action, example or story in the lesson and the shot to film in public_angle. "
        "Reject evidence that cannot support a complete idea at a requested length. "
        "Never repeat a lesson or invent a result to fill a slot.\n"
        + "\n".join(f"{kind}: {_LENGTH_BRIEFS[kind]}" for kind in lengths)
    )




@dataclass
class PoolMoment:
    moment: EvidenceMoment
    source: EvidenceSource
    in_week: bool
    editorial_notes: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return str(self.moment.id)


@dataclass
class PoolPlan:
    moments: list[PoolMoment]  # week moments (oldest first) then the picked reserve
    week_total: int
    reserve_eligible: int
    reserve_included: int
    window_start: datetime  # naive UTC
    window_end: datetime


@dataclass
class SelectionResult:
    selection_run_id: uuid.UUID
    status: str  # complete | no_evidence | waiting_capacity | failed | timeout | cancelled
    candidates: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    pool_size: int = 0
    week_pool: int = 0
    reserve_pool: int = 0
    job_id: uuid.UUID | None = None
    superseded: int = 0
    detail: str | None = None
    retry_at: datetime | None = None
    job_ids: list[uuid.UUID] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    resumed: bool = False
    max_candidates: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "selection_run_id": str(self.selection_run_id),
            "status": self.status,
            "resumed": self.resumed,
            "max_candidates": self.max_candidates,
            "job_ids": [str(j) for j in self.job_ids],
            "coverage": self.coverage,
            "candidates": self.candidates,
            "rejected": self.rejected,
            "pool": {
                "total": self.pool_size,
                "week": self.week_pool,
                "evergreen_reserve": self.reserve_pool,
            },
            "job_id": str(self.job_id) if self.job_id else None,
            "superseded": self.superseded,
            "detail": self.detail,
            "retry_at": self.retry_at.isoformat() if self.retry_at else None,
        }


# ---------------------------------------------------------------------------
# Pool
# ---------------------------------------------------------------------------


def source_is_excluded(source: EvidenceSource) -> bool:
    if source.fetch_status in EXCLUDED_FETCH_STATUSES:
        return True
    meta = source.meta or {}
    if meta.get("reverted") or meta.get("low_signal") or meta.get("superseded"):
        return True
    if meta.get("exclude_reason"):
        return True
    return False


def _moment_time(pm_source: EvidenceSource, moment: EvidenceMoment) -> datetime | None:
    return pm_source.occurred_at or moment.created_at


def _pm_sort_key(pm: PoolMoment) -> tuple[datetime, str]:
    return (_moment_time(pm.source, pm.moment) or datetime.min, pm.id)


def _pick_reserve(reserve: list[PoolMoment], limit: int) -> list[PoolMoment]:
    """Newest-first round robin across sources, so one busy source cannot fill the
    whole reserve. Deterministic for a given pool.

    News and standing facts are excluded outright. A reserve moment resurfaces
    weeks later through "more ideas", which is the feature for a call or a commit
    and a defect for an announcement: the card would come back long after the
    thing stopped being true.
    """
    reserve = [pm for pm in reserve if not news_rules.excluded_from_reserve(pm.source.source_kind)]
    by_source: dict[str, list[PoolMoment]] = {}
    for pm in sorted(reserve, key=_pm_sort_key, reverse=True):
        by_source.setdefault(str(pm.source.id), []).append(pm)
    queues = sorted(by_source.values(), key=lambda q: _pm_sort_key(q[0]), reverse=True)
    picked: list[PoolMoment] = []
    depth = 0
    while len(picked) < limit and any(depth < len(q) for q in queues):
        for q in queues:
            if depth < len(q) and len(picked) < limit:
                picked.append(q[depth])
        depth += 1
    return picked


def _owner_weekly_reserve(reserve: list[PoolMoment], week: datetime) -> list[PoolMoment]:
    """Rotate a few historical projects into the existing reserve each week."""
    projects: dict[str, list[PoolMoment]] = {}
    for pm in reserve:
        if pm.source.source_kind == "github_commit_group":
            repo = (pm.source.meta or {}).get("repo")
            if repo:
                projects.setdefault(repo.casefold(), []).append(pm)

    keys = sorted(projects)
    picked = []
    week_number = week.toordinal() // 7
    for i in range(min(OWNER_HISTORICAL_BUILD_SLOTS, len(keys), RESERVE_POOL_LIMIT)):
        repo = keys[(week_number * OWNER_HISTORICAL_BUILD_SLOTS + i) % len(keys)]
        moments = sorted(projects[repo], key=_pm_sort_key)
        picked.append(moments[week_number % len(moments)])

    chosen = {pm.id for pm in picked}
    rest = [pm for pm in reserve if pm.id not in chosen]
    return picked + _pick_reserve(rest, RESERVE_POOL_LIMIT - len(picked))


def lane_reserve_used_since(label_start: datetime, profile: lane_profile.LaneProfile) -> datetime:
    """A lane seed used in an idea of a week on or after this is held back."""
    return label_start - timedelta(days=7 * profile.reuse_after_weeks)


def _rotation_key(pm: PoolMoment, label_start: datetime) -> str:
    # Deterministic for a week, different from week to week: the same eight clips
    # are not offered every Monday just because none was picked.
    return hashlib.sha256(f"{label_start.date().isoformat()}:{pm.id}".encode()).hexdigest()


async def _lane_reserve(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    label_start: datetime,
    rows: list[Any],
    profile: lane_profile.LaneProfile,
) -> list[PoolMoment]:
    """Profiled workspaces only: up to reserve_per_lane seeds of each evergreen lane,
    whatever their date, skipping any used by an idea within the reuse window."""
    from tce.models.editorial_workspace import TopicDecision

    since = lane_reserve_used_since(label_start, profile)
    recent: set[str] = set()
    for ids in (
        await session.execute(
            select(TopicCandidate.moment_ids).where(
                TopicCandidate.workspace_id == workspace_id,
                TopicCandidate.status.in_(USED_STATUSES),
                TopicCandidate.week_start >= since,
                TopicCandidate.week_start < label_start,
            )
        )
    ).scalars():
        recent.update(str(i) for i in (ids or []))
    # 3-Nov (Brant): an idea he decided on (this week, later, away, discuss) holds its
    # seed back too, this week included. A rerun of the same week withdraws it (its
    # status stays "proposed" under his decision) and offered its clip again as new.
    decided = (
        select(TopicCandidate.moment_ids)
        .join(TopicDecision, TopicDecision.candidate_id == TopicCandidate.id)
        .where(
            TopicCandidate.workspace_id == workspace_id,
            TopicDecision.decision.is_not(None),
            TopicCandidate.week_start >= since,
            TopicCandidate.week_start <= label_start,
        )
    )
    for ids in (await session.execute(decided)).scalars():
        recent.update(str(i) for i in (ids or []))
    picked: list[PoolMoment] = []
    for kind in profile.evergreen_kinds:
        eligible = [
            PoolMoment(moment, source, False)
            for moment, source in rows
            if source.source_kind == kind
            and not source_is_excluded(source)
            and not (
                moment.source_version_hash and moment.source_version_hash != source.version_hash
            )
            and str(moment.id) not in recent
        ]
        eligible.sort(key=lambda pm: _rotation_key(pm, label_start))
        picked.extend(eligible[: profile.reserve_per_lane])
    return picked


async def collect_pool(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    week_start: date | datetime | str,
    source_ids: list[uuid.UUID] | None = None,
    profile: lane_profile.LaneProfile | None = None,
) -> PoolPlan:
    """Every eligible moment of the week, plus a bounded evergreen reserve.

    The week is the Israel-time window of the label (see `week_source_window`). Week
    moments are never capped here: coverage is achieved by sharding the model jobs.

    With a lane profile, the evergreen lanes' seeds (clips, story seeds) never enter
    the week or the ordinary reserve; a rotating per-lane reserve offers them instead.
    """
    label_start, _ = week_bounds(week_start)
    start, end = week_source_window(week_start)
    stmt = (
        select(EvidenceMoment, EvidenceSource)
        .join(EvidenceSource, EvidenceSource.id == EvidenceMoment.source_id)
        .where(
            EvidenceMoment.workspace_id == workspace_id,
            EvidenceSource.workspace_id == workspace_id,
            EvidenceMoment.status == "active",
            or_(EvidenceSource.occurred_at.is_(None), EvidenceSource.occurred_at < end),
        )
    )
    if source_ids:
        stmt = stmt.where(EvidenceSource.id.in_(source_ids))
    rows = (await session.execute(stmt)).all()

    used: set[str] = set()
    used_rows = (
        await session.execute(
            select(TopicCandidate.moment_ids).where(
                TopicCandidate.workspace_id == workspace_id,
                TopicCandidate.status.in_(USED_STATUSES),
                TopicCandidate.week_start < label_start,
            )
        )
    ).scalars()
    for ids in used_rows:
        used.update(str(i) for i in (ids or []))

    week: list[PoolMoment] = []
    reserve: list[PoolMoment] = []
    lane_seeds: list[PoolMoment] = []
    if profile is not None:
        evergreen = set(profile.evergreen_kinds)
        lane_rows = [r for r in rows if r[1].source_kind in evergreen]
        rows = [r for r in rows if r[1].source_kind not in evergreen]
        # 5-Oct review: a research run on his clips or seeds passes their ids; they
        # come through the same lane reserve (reuse window, stale versions), never
        # dropped. The weekly run (no source_ids) is unchanged.
        lane_seeds = await _lane_reserve(session, workspace_id, label_start, lane_rows, profile)
    for moment, source in rows:
        if source_is_excluded(source):
            continue
        # extraction from an older version of the source is stale even if not yet marked
        if moment.source_version_hash and moment.source_version_hash != source.version_hash:
            continue
        when = _moment_time(source, moment)
        if source_ids:
            week.append(PoolMoment(moment, source, True))
        elif when is not None and start <= when < end:
            week.append(PoolMoment(moment, source, True))
        elif when is not None and when < start and str(moment.id) not in used:
            reserve.append(PoolMoment(moment, source, False))

    if news_rules.owner_policy(workspace_id):
        from tce.models.news import NewsItem
        from tce.news.discovery import _editorial_notes

        news_moments = [pm for pm in week if pm.source.source_kind == news_rules.NEWS_KIND]
        item_ids = {
            item_id for pm in news_moments
            if (item_id := _coerce_news_id(pm.moment.news_ref)) is not None
        }
        items = (await session.execute(select(NewsItem).where(
            NewsItem.workspace_id == workspace_id, NewsItem.id.in_(item_ids),
        ))).scalars().all() if item_ids else []
        notes = {item.id: _editorial_notes(item) for item in items}
        for pm in news_moments:
            pm.editorial_notes = notes.get(_coerce_news_id(pm.moment.news_ref), [])
    week.sort(key=_pm_sort_key)
    if source_ids:
        picked = []
    elif profile is None and news_rules.owner_policy(workspace_id):
        picked = _owner_weekly_reserve(reserve, label_start)
    else:
        picked = _pick_reserve(reserve, RESERVE_POOL_LIMIT)
    picked = picked + lane_seeds
    return PoolPlan(
        moments=week + picked,
        week_total=len(week),
        reserve_eligible=len(reserve) + len(lane_seeds),
        reserve_included=len(picked),
        window_start=start,
        window_end=end,
    )


async def build_pool(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    week_start: date | datetime | str,
    source_ids: list[uuid.UUID] | None = None,
) -> list[PoolMoment]:
    return (await collect_pool(session, workspace_id, week_start, source_ids)).moments


def plan_shards(pool: list[PoolMoment], shard_size: int | None = None) -> list[list[PoolMoment]]:
    """Split the pool into bounded shards without dropping anything.

    Moments of one source stay together (a meeting is judged as a whole) unless the
    source alone exceeds a shard. Shards are balanced so the last one is not a stub.
    """
    size = max(1, shard_size or SHARD_SIZE)
    if not pool:
        return []
    groups: dict[str, list[PoolMoment]] = {}
    for pm in sorted(pool, key=_pm_sort_key):
        groups.setdefault(str(pm.source.id), []).append(pm)
    ordered = sorted(groups.values(), key=lambda g: (not g[0].in_week, _pm_sort_key(g[0])))
    n = -(-len(pool) // size)
    target = -(-len(pool) // n)
    shards: list[list[PoolMoment]] = [[]]
    for group in ordered:
        for i in range(0, len(group), size):
            chunk = group[i : i + size]
            # chunk <= size and target <= size, so a chunk always fits a fresh shard
            if shards[-1] and len(shards[-1]) + len(chunk) > target:
                shards.append([])
            shards[-1].extend(chunk)
    return [s for s in shards if s]


def _coerce_news_id(news: dict[str, Any] | None) -> uuid.UUID | None:
    raw = (news or {}).get("news_item_id")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed


def _news_fields(cited: list[PoolMoment]) -> dict[str, Any] | None:
    """What the news rules need, read off the cited news moment's news_ref.

    None for an ordinary candidate, so the evergreen path is untouched.
    """
    for pm in cited:
        if pm.source.source_kind != news_rules.NEWS_KIND:
            continue
        ref = pm.moment.news_ref or {}
        item_id = ref.get("news_item_id")
        return {
            "news_item_id": item_id,
            "scores": ref.get("scores") or {},
            "published_at": _parse_dt(ref.get("published_at")),
            "expires_at": _parse_dt(ref.get("expires_at")),
            "story_weight": ref.get("story_weight") or "small",
            "perishability": ref.get("perishability"),
            "news_category": ref.get("news_category") or "other",
        }
    return None


def split_news(pool: list[PoolMoment]) -> tuple[list[PoolMoment], list[PoolMoment]]:
    """(everything else, news moments). Standing facts are dropped from both.

    News goes to its own shard so each item can sit beside the anchors it cites.
    Standing facts are never judged as candidates in their own right - they exist
    to make a connection citable - so they only ever appear as anchor context.
    """
    rest: list[PoolMoment] = []
    news: list[PoolMoment] = []
    for pm in pool:
        kind = pm.source.source_kind
        if kind == news_rules.STANDING_KIND:
            continue
        (news if kind == news_rules.NEWS_KIND else rest).append(pm)
    return rest, news


def anchor_ids_for(news: list[PoolMoment]) -> list[str]:
    """The anchors named by the week's news moments, in first-seen order."""
    seen: dict[str, None] = {}
    for pm in news:
        ref = pm.moment.news_ref or {}
        for mid in ref.get("anchor_moment_ids") or []:
            seen.setdefault(str(mid), None)
    return list(seen)


async def load_context(
    session: AsyncSession,
    ws: uuid.UUID,
    ids: list[str],
    *,
    include_standing: bool = True,
) -> list[PoolMoment]:
    """Fetch anchor moments by id, plus every active standing fact.

    Anchors may be outside the week entirely (a commit from last month), so they
    cannot be taken from the pool; standing facts are never in the pool at all.
    Only ACTIVE moments at their source's CURRENT version are returned, so a
    stale anchor cannot be cited just because it was once named.
    """
    wanted = [uuid.UUID(i) for i in ids if i]
    clauses = []
    if wanted:
        clauses.append(EvidenceMoment.id.in_(wanted))
    if include_standing:
        clauses.append(EvidenceSource.source_kind == news_rules.STANDING_KIND)
    if not clauses:
        return []
    rows = (
        await session.execute(
            select(EvidenceMoment, EvidenceSource)
            .join(EvidenceSource, EvidenceMoment.source_id == EvidenceSource.id)
            .where(
                EvidenceMoment.workspace_id == ws,
                EvidenceSource.workspace_id == ws,
                EvidenceMoment.status == "active",
                or_(*clauses),
            )
        )
    ).all()
    out = []
    for moment, source in rows:
        if moment.source_version_hash != source.version_hash:
            continue
        out.append(PoolMoment(moment=moment, source=source, in_week=False))
    out.sort(key=_pm_sort_key)
    return out


def _verified_solution_for_pool_moment(pm: PoolMoment) -> str | None:
    """Only supply the selector with a name established outside model text."""
    m, s = pm.moment, pm.source
    if not news_rules.owner_policy(s.workspace_id):
        return None
    if s.source_kind == "github_commit_group":
        repo = (s.payload_private or {}).get("repo")
        refs = m.code_refs or []
        if not refs or any(not isinstance(r, dict) or r.get("repo") != repo for r in refs):
            return None
        approved = solution_names.verified_solution_for_repo(repo)
        return approved[0] if approved else None
    if s.source_kind == news_rules.NEWS_KIND:
        url = (m.news_ref or {}).get("primary_url") or s.url_private
        canonical = solution_names.PUBLIC_ARTICLE_SOURCE_ALIASES.get(url, url)
        approved = solution_names.PUBLIC_NEWS_ARTICLES.get(canonical)
        return approved[0] if approved else None
    return None


def _spoken_length(pm: PoolMoment) -> str | None:
    """A saved idea can be recovered by the weekly selector after a restart."""
    if pm.source.source_kind != "spoken_idea" or not news_rules.owner_policy(pm.source.workspace_id):
        return None
    value = (pm.source.meta or {}).get("video_format")
    return value if isinstance(value, str) and value in _LENGTH_BRIEFS else None


def _pool_prompt_item(pm: PoolMoment) -> dict[str, Any]:
    m, s = pm.moment, pm.source
    out = {
        "moment_id": pm.id,
        "pool": "this_week" if pm.in_week else "evergreen_reserve",
        "source_kind": s.source_kind,
        "source_version_hash": s.version_hash,
        "occurred_at": s.occurred_at.isoformat() if s.occurred_at else None,
        "lesson_summary": m.lesson_summary,
        "claim_type": m.claim_type,
        "speaker_confidence": m.speaker_confidence,
        "translation_label": m.translation_label,
        "language_uncertain": bool(m.language_uncertain),
        "sensitivity_flags": list(m.sensitivity_flags or []),
        "excerpt_private": (m.excerpt_private or "")[:EXCERPT_CHARS],
    }
    if length := _spoken_length(pm):
        out["creator_video_length"] = f"{length}. {_LENGTH_BRIEFS[length]}"
    if pm.editorial_notes:
        out["editor_suggestions_not_evidence"] = pm.editorial_notes
    if verified_name := _verified_solution_for_pool_moment(pm):
        out["verified_public_solution"] = verified_name
    return out


def build_selection_prompt(
    strategy_text: str,
    feedback_text: str,
    pool: list[PoolMoment],
    max_candidates: int,
    week_start: datetime,
    *,
    shard: int = 1,
    shards: int = 1,
    total_moments: int | None = None,
    context: list[PoolMoment] | None = None,
    profile: lane_profile.LaneProfile | None = None,
    video_formats: list[str] | None = None,
    scoped: bool = False,
) -> str:
    import json

    total = len(pool) if total_moments is None else total_moments
    target_line = (
        "Three strong ideas is the usual target for the whole week."
        if profile is None
        else f"About {profile.weekly_target} ideas across the lanes is the target for "
        "the whole week."
    )
    lanes_block = [profile.lanes_prompt(max_candidates)] if profile is not None else []
    if profile is None and pool and news_rules.owner_policy(getattr(pool[0].source, "workspace_id", None)):
        if max_candidates > MAX_CANDIDATES_CAP:
            target_line = f"The recording plan calls for up to {max_candidates} distinct ideas across the whole week."
        lanes_block.append(
            "For Ziv's build pitches, name the job someone can now do and the proof he can show "
            "on screen. Use a verified public product name when supplied. For a copy lesson, "
            "use a real wording decision from the evidence and explain the promise it makes to "
            "the reader. For news, identify the named feature and propose a concrete test. "
            "Separate observed results from a demo he could try. Prefer distinct examples."
        )
    context_block: list[str] = []
    if context:
        # Only the news shard has context. These are the call, commit and
        # standing-fact moments the week's news is anchored on. They may be CITED
        # but are NOT accounted for here: each is accounted in its own shard, or
        # is a standing fact that is never a candidate by itself. They are written
        # as `context_moment_id` so the resume parser cannot mistake them for
        # accountable ids.
        context_block = [
            "ANCHOR CONTEXT (private; you may put these ids in a candidate's "
            "moment_ids to anchor a news item in "
            + ("Ziv's own work" if profile is None else "the performer's own work")
            + ", but do NOT account "
            "for them and do NOT reject them - they are judged elsewhere):\n"
            + json.dumps([_context_prompt_item(pm) for pm in context], indent=1),
            "NEWS RULE: a candidate built on a news item MUST also cite at least one "
            "anchor above, or it is rejected. The news is the trigger; his work is the "
            "point of view.",
        ]
        if profile is None:
            # 14-Oct: the one news item ever published reached this prompt and was
            # rejected as "AI news commentary" under the general rule above, with
            # nothing here saying what Ziv had actually decided about news.
            context_block.append(
                "NEWS IN SCOPE (Ziv, 21-Sep): AI news is fine when it makes sense for the "
                "coaches and small service-business owners he coaches, or when it applies "
                "to Kivi Media's clients or solutions - including the tools his own agent "
                "fleet runs on. When it applies to Kivi Media, sharing it is the job, not "
                "commentary; the rule against AI news commentary is about ideas written for "
                "people who follow AI. The appraiser already judged each news item below "
                "worth saying. Reject a news-led candidate only on the four gates: too "
                "niche for coaches or event owners, click-bait without meat, corporate "
                "rather than small business, or nothing to do with what he does."
            )
            # 14-Oct, live: six approved items, zero topics. Three died on "Kivi
            # Media doesn't run that tool", two on drafting the model could fix.
            context_block.append(
                "connects_to_ziv_work passes for a news-led candidate when the news "
                "changes something in the working week of the owners he coaches (his "
                "coaching is the point of view), or touches a tool or solution Kivi Media "
                "runs. It does not need Kivi Media to run the tool the news names. If the "
                "news carries two lessons, build the candidate on the one a coach would act "
                "on. Say only what the news item's confirmed facts and the cited anchors "
                "support: drop a claim the news does not back instead of rejecting the item."
            )
            if pool and news_rules.owner_policy(pool[0].source.workspace_id):
                context_block.append(
                    "OWNER UPDATE (20-Oct): aim for about 25% of published original videos "
                    "over rolling 42 days from useful AI news. Count each original once "
                    "across platforms; the last 12 originals are secondary context. "
                    "This is a mix goal, never a hard quota or a weekly topic ceiling. Keep "
                    "the actual change visible in the title and lesson, explain the "
                    "owner consequence, and preserve its date and source. His view "
                    "can be what he would test next. Never invent a client anecdote, "
                    "a past conversation, a test he ran, or a measured outcome. "
                    "Editor suggestions are directions to evaluate against the cited "
                    "facts, never evidence or permission to weaken a gate."
                )
                # 18-Nov (T-22611), Ziv: too few AI news topics. Nine published stories
                # in three days made none: the GPT-6.2 launch died as "advice for people
                # who run agents or APIs", Gemini skills as "Kivi Media's skills run in
                # Claude Code, not Gemini".
                context_block.append(
                    "OWNER AI TOOLS (18-Nov): a new model, feature or plan in an AI tool "
                    "that coaches and small service-business owners use themselves - "
                    "ChatGPT, Claude, Gemini, Copilot, or the AI inside Google Workspace or "
                    "Microsoft 365 - passes coach_or_event_owner_relevance when the idea "
                    "says what an owner would notice, try or change in their own use of it "
                    "this month. When the item is written for developers (API prices, "
                    "tokens, SDKs, changelogs), build the owner-level angle from its "
                    "confirmed facts instead of rejecting it, and leave the developer "
                    "detail out. Do not reject it because Kivi Media runs a different "
                    "vendor's tool, or because a developer would set it up: judge the "
                    "owner-level angle. The anchor rule and the claims rules above still "
                    "apply in full."
                )
    # Durable header. A resumed run must preserve its length and source restrictions.
    if video_formats:
        target_line = ("Find up to " + str(max_candidates) + " distinct ideas at the requested lengths.\n"
                       + "VIDEO LENGTHS: " + ",".join(video_formats) + (" (scoped)" if scoped else ""))
    return "\n\n".join(
        [
            f"WEEK STARTING: {week_start.date().isoformat()}\n"
            f"SELECTION SHARD: {shard}/{shards}\n"
            f"RETURN AT MOST {max_candidates} candidates from this shard. Fewer or zero is "
            "correct when the evidence does not support more. " + target_line,
            "STRATEGY (effective for this workspace):\n" + (strategy_text or "(none)"),
            *lanes_block,
            feedback_text,
            f"COVERAGE: this is shard {shard} of {shards}. The week's pool has {total} "
            f"moments; this shard holds {len(pool)} of them and other shards are judged "
            "separately with the same instructions, so judge these on their own merit.",
            "ACCOUNTING: every moment_id below must appear in your answer exactly once: in "
            "a candidate's moment_ids, or in a rejection with the gate it failed and a "
            "reason. Do not leave any moment out.",
            "EVIDENCE POOL (private; excerpts are for your judgment, never for quoting "
            "customers):\n" + json.dumps([_pool_prompt_item(pm) for pm in pool], indent=1),
            *context_block,
        ]
    )


def _context_prompt_item(pm: PoolMoment) -> dict[str, Any]:
    """An anchor, shown for citation only. Keyed so resume never counts it."""
    m, s = pm.moment, pm.source
    out = {
        "context_moment_id": pm.id,
        "source_kind": s.source_kind,
        "occurred_at": s.occurred_at.isoformat() if s.occurred_at else None,
        "lesson_summary": m.lesson_summary,
        "claim_type": m.claim_type,
        "excerpt_private": (m.excerpt_private or "")[:EXCERPT_CHARS],
    }
    if verified_name := _verified_solution_for_pool_moment(pm):
        out["verified_public_solution"] = verified_name
    return out


# ---------------------------------------------------------------------------
# Enforcement
# ---------------------------------------------------------------------------


def _reject(
    raw: dict[str, Any], moment_ids: list[str], gate: str, code: str, reason: str
) -> dict[str, Any]:
    return {
        "moment_ids": moment_ids,
        "gate": gate,
        "code": code,
        "reason": reason,
        "title": str(raw.get("title") or "")[:300],
        "lesson": str(raw.get("lesson") or ""),
        "public_angle": str(raw.get("public_angle") or ""),
        "audience": raw.get("audience")
        if raw.get("audience") in ("coaches", "event_owners", "both", OWNER_AUDIENCE)
        else "both",
        "gates": raw.get("gates") if isinstance(raw.get("gates"), dict) else {},
        # Present only on candidates that already passed every gate. They are what
        # lets a cut finalist be offered later as another idea instead of being
        # thrown away with the ones that failed. A raw model proposal has neither.
        "citations_private": raw.get("citations_private")
        if isinstance(raw.get("citations_private"), list)
        else [],
        "rank_score": raw.get("rank_score")
        if isinstance(raw.get("rank_score"), int | float)
        else None,
        "reasons_to_care": raw.get("reasons_to_care")
        if isinstance(raw.get("reasons_to_care"), list)
        else [],
        "news": raw.get("news"),
    }


# Codes that mean "good enough, just did not win this week". These rows keep their
# citations so they can be offered later; everything else was cut for cause.
RESERVE_CODES = frozenset(
    {"rank_cap", "below_cut", "not_selected_globally", "shard_cap", "lane_room"}
)

# 18-Nov (T-22611), Ziv: too few ideas "related to code" on his list. On the week of
# 8 Nov, 56 build-led finalists passed all four gates and the ranking kept one of
# them next to five call ideas. In the owner's workspace a week keeps up to this many
# build ideas that talk about software or AI, when such finalists passed.
OWNER_BUILD_SLOTS = 2
def _build_led(cand: dict[str, Any]) -> bool:
    """Began in a build: commits are its evidence, or a commit is its saved starter."""
    kinds = {
        c.get("source_kind") for c in cand.get("citations_private") or [] if isinstance(c, dict)
    }
    if "github_commit_group" not in kinds or news_rules.NEWS_KIND in kinds or cand.get("news"):
        return False
    primary = (cand.get("gates") or {}).get("_primary_source_kind")
    if primary:
        return primary == "github_commit_group"
    return "fathom_meeting" not in kinds


def _build_topic(cand: dict[str, Any]) -> bool:
    """A build idea that is about software or AI in its own words (18-Oct: a lesson
    merely mined from a commit is a coaching idea, not a code one)."""
    if not _build_led(cand):
        return False
    words = " ".join(str(cand.get(k) or "") for k in ("title", "lesson", "public_angle"))
    return lineup.software_subject(cand.get("gates") or {}, words)


def keep_build_lane(
    final: list[dict[str, Any]],
    rank_rejected: list[dict[str, Any]],
    finalists: list[dict[str, Any]],
    max_candidates: int,
    *,
    is_repeat: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """The owner's net under the global ranking: up to OWNER_BUILD_SLOTS build ideas.

    Only finalists the ranking set aside as not selected (or cut over the cap) are
    eligible, never one it called a duplicate. When the week is full, each promoted
    build takes the place of the lowest-ranked pick that began in a call; that pick
    is recorded as `lane_room` and stays reserve, so "more ideas" can still offer it.
    News picks are never displaced. Returns (final, rank_rejected, report).
    """
    have = sum(1 for c in final if _build_topic(c))
    report: dict[str, Any] = {"slots": OWNER_BUILD_SLOTS, "had": have, "kept": 0}
    want = OWNER_BUILD_SLOTS - have
    if want <= 0:
        return final, rank_rejected, report
    by_ids = {frozenset(c["moment_ids"]): c for c in finalists}
    waiting: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in rank_rejected:
        if row.get("code") not in ("not_selected_globally", "rank_cap"):
            continue
        cand = by_ids.get(frozenset(row["moment_ids"]))
        if cand is None or not _build_topic(cand):
            continue
        if is_repeat is not None and is_repeat(cand):
            continue
        waiting.append((row, cand))
    waiting.sort(key=lambda rc: float(rc[1].get("rank_score") or 0.0), reverse=True)
    final, rank_rejected = list(final), list(rank_rejected)
    for row, cand in waiting[:want]:
        if len(final) >= max_candidates:
            spot = next(
                (
                    i
                    for i in range(len(final) - 1, -1, -1)
                    if not _build_topic(final[i]) and not final[i].get("news")
                ),
                None,
            )
            if spot is None:
                break
            out = final.pop(spot)
            cut = _reject(
                out,
                out["moment_ids"],
                "unspecified",
                "lane_room",
                f"made room for a build idea ({cand['title']}): Ziv asked for more ideas "
                "from his builds (18-Nov)",
            )
            cut["job_id"] = out.get("job_id")
            rank_rejected.append(cut)
        rank_rejected.remove(row)
        kept = dict(cand)
        kept["rank_reason"] = (
            "kept for the builds lane: it passed every gate and the week had fewer than "
            f"{OWNER_BUILD_SLOTS} build ideas"
        )
        final.append(kept)
        report["kept"] += 1
    return final, rank_rejected, report


# 25-Nov (T-22611): the AI news half of the same complaint. On the week of 23 Nov the
# best news idea on his list (Google Docs comparing Word files, 0.88, clear of the 0.70
# floor and every gate) lost the global ranking to coaching lessons, because that
# ranking is written for his coaching audience, the same way the builds lost before
# 18-Nov. In the owner's workspace a week keeps up to this many news ideas that cleared
# the news floor, when the ranking left them all out. The floor itself is not touched.
OWNER_NEWS_SLOTS = 1


def keep_news_lane(
    final: list[dict[str, Any]],
    rank_rejected: list[dict[str, Any]],
    finalists: list[dict[str, Any]],
    max_candidates: int,
    *,
    is_repeat: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """The owner's net under the global ranking for news: up to OWNER_NEWS_SLOTS.

    Same shape as keep_build_lane. Only finalists the ranking set aside as not
    selected (or cut over the cap) are eligible, never one it called a duplicate, and
    only news ideas at or above the news quality floor. When the week is full, the
    kept idea takes the place of the lowest-ranked pick that began in a call; build
    ideas and other news are never displaced. That call pick is recorded as
    `lane_room` and stays reserve. The weekly news rules still run after this.
    Returns (final, rank_rejected, report).
    """
    floor = news_rules.FIRST_SLOT_FLOOR
    have = sum(1 for c in final if c.get("news"))
    report: dict[str, Any] = {"slots": OWNER_NEWS_SLOTS, "had": have, "kept": 0}
    want = OWNER_NEWS_SLOTS - have
    if want <= 0:
        return final, rank_rejected, report
    by_ids = {frozenset(c["moment_ids"]): c for c in finalists}
    waiting: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in rank_rejected:
        if row.get("code") not in ("not_selected_globally", "rank_cap"):
            continue
        cand = by_ids.get(frozenset(row["moment_ids"]))
        if cand is None or not cand.get("news"):
            continue
        if float(cand.get("rank_score") or 0.0) < floor:
            continue
        if is_repeat is not None and is_repeat(cand):
            continue
        waiting.append((row, cand))
    waiting.sort(key=lambda rc: float(rc[1].get("rank_score") or 0.0), reverse=True)
    final, rank_rejected = list(final), list(rank_rejected)
    for row, cand in waiting[:want]:
        if len(final) >= max_candidates:
            spot = next(
                (
                    i
                    for i in range(len(final) - 1, -1, -1)
                    if not _build_topic(final[i]) and not final[i].get("news")
                ),
                None,
            )
            if spot is None:
                break
            out = final.pop(spot)
            cut = _reject(
                out,
                out["moment_ids"],
                "unspecified",
                "lane_room",
                f"made room for a news idea ({cand['title']}): Ziv asked for more AI "
                "news ideas (18-Nov)",
            )
            cut["job_id"] = out.get("job_id")
            rank_rejected.append(cut)
        rank_rejected.remove(row)
        kept = dict(cand)
        kept["rank_reason"] = (
            "kept for the news lane: it cleared the news floor and every gate, and the "
            "ranking left every news idea out"
        )
        final.append(kept)
        report["kept"] += 1
    return final, rank_rejected, report


def _score(value: Any) -> float:
    try:
        return max(0.0, min(5.0, float(value))) / 5.0
    except (TypeError, ValueError):
        return 0.0


def _citation(pm: PoolMoment) -> dict[str, Any]:
    m, s = pm.moment, pm.source
    return {
        "moment_id": pm.id,
        "source_id": str(s.id),
        "source_kind": s.source_kind,
        "source_title": s.title,
        "occurred_at": s.occurred_at.isoformat() if s.occurred_at else None,
        "span_start_s": m.span_start_s,
        "span_end_s": m.span_end_s,
        "code_refs": m.code_refs,
        "url_private": s.url_private,
        "claim_type": m.claim_type,
        "speaker": m.speaker,
        "speaker_confidence": m.speaker_confidence,
        "translation_label": m.translation_label,
        "language_uncertain": bool(m.language_uncertain),
        "sensitivity_flags": list(m.sensitivity_flags or []),
        "excerpt_private": m.excerpt_private,
    }


def _primary_source_kind(
    raw: dict[str, Any], cited: list[PoolMoment]
) -> tuple[str | None, str | None]:
    """A news trigger wins; mixed evergreen proof needs an explicit cited starter."""
    news = next((pm for pm in cited if pm.source.source_kind == news_rules.NEWS_KIND), None)
    if news is not None:
        return news_rules.NEWS_KIND, news.id
    eligible = [pm for pm in cited if pm.source.source_kind in {
        "fathom_meeting", "github_commit_group"
    }]
    wanted = str(raw.get("primary_moment_id") or "")
    if wanted:
        first = next((pm for pm in eligible if pm.id == wanted), None)
        if first is not None:
            return first.source.source_kind, first.id
    kinds = {pm.source.source_kind for pm in eligible}
    if len(kinds) == 1:
        return next(iter(kinds)), eligible[0].id if len(eligible) == 1 else None
    return None, None


SHAPE_BONUS = 0.05


def _is_question(pm: PoolMoment) -> bool:
    return (pm.moment.lesson_summary or "").startswith(QUESTION_PREFIX)


def topic_shape(cited: list[PoolMoment]) -> tuple[str | None, int]:
    """(client_question | went_wrong | None, how many calls asked it), from the evidence.

    Read from the moments' own labels and the calls they came from, never from what the
    selecting model says about its idea. Owner workspaces only."""
    if not cited or not news_rules.owner_policy(cited[0].source.workspace_id):
        return None, 0
    asked = {str(pm.source.id) for pm in cited if _is_question(pm)}
    if asked:
        return "client_question", len(asked)
    if any((pm.moment.lesson_summary or "").startswith(WENT_WRONG_PREFIX) for pm in cited):
        return "went_wrong", 0
    return None, 0


def enforce_candidates(
    raw_candidates: list[Any],
    pool: list[PoolMoment],
    workspace_moment_ids: set[str],
    profile: lane_profile.LaneProfile | None = None,
    *, software_only: bool = False, video_formats: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply code-side gates. Returns (accepted, rejected); accepted are unranked.

    With a lane profile: the profile's gates, plus the lane rules in code (the lane's
    evidence is cited, one lane per idea, no invented memory, no method)."""
    gate_names = profile.gate_names if profile is not None else REJECTION_GATES
    audiences = profile.audiences if profile is not None else ("coaches", "event_owners", "both")
    if profile is None and pool and news_rules.owner_policy(pool[0].source.workspace_id):
        audiences = (*audiences, OWNER_AUDIENCE)
    by_id = {pm.id: pm for pm in pool}
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for raw in raw_candidates:
        if not isinstance(raw, dict):
            continue
        ids = [str(i) for i in (raw.get("moment_ids") or []) if i]
        if not ids:
            rejected.append(
                _reject(
                    raw,
                    ids,
                    "concrete_supported_substance",
                    "no_citation",
                    "candidate cites no evidence moment",
                )
            )
            continue
        unknown = [i for i in ids if i not in workspace_moment_ids]
        if unknown:
            rejected.append(
                _reject(
                    raw,
                    ids,
                    "concrete_supported_substance",
                    "invalid_citation",
                    f"cited moment(s) not found in this workspace: {', '.join(unknown)}",
                )
            )
            continue
        ineligible = [i for i in ids if i not in by_id]
        if ineligible:
            rejected.append(
                _reject(
                    raw,
                    ids,
                    "concrete_supported_substance",
                    "ineligible_citation",
                    "cited moment(s) are stale, excluded, already used or outside the "
                    f"pool: {', '.join(ineligible)}",
                )
            )
            continue

        # Resolve provenance before evaluating editorial gates. A turned-down
        # angle still has real evidence and must remain traceable to the news.
        cited = [by_id[i] for i in ids]
        if cited and news_rules.owner_policy(cited[0].source.workspace_id):
            raw = {
                **raw, "news": _news_fields(cited),
                "citations_private": [_citation(pm) for pm in cited],
            }
        gates = raw.get("gates") if isinstance(raw.get("gates"), dict) else {}
        failed_gate = None
        for g in gate_names:
            val = gates.get(g)
            if not isinstance(val, dict) or val.get("pass") is not True:
                failed_gate = (
                    g,
                    "gate_failed" if isinstance(val, dict) else "gate_missing",
                    (val or {}).get("reason") if isinstance(val, dict) else None,
                )
                break
            if not str(val.get("reason") or "").strip():
                failed_gate = (g, "gate_reason_missing", None)
                break
        if failed_gate:
            g, code, why = failed_gate
            rejected.append(_reject(raw, ids, g, code, why or f"gate {g} not passed with a reason"))
            continue

        cited = [by_id[i] for i in ids]

        shape, asked_on = topic_shape(cited)
        if shape == "client_question" and all(_is_question(pm) for pm in cited):
            rejected.append(
                _reject(
                    raw,
                    ids,
                    "concrete_supported_substance",
                    "question_without_answer",
                    "this cites what a client asked and nothing Ziv answered",
                )
            )
            continue

        lane_key = None
        if profile is not None:
            broken = lane_profile.lane_check(
                profile, raw, [pm.source.source_kind for pm in cited]
            )
            if broken:
                g, code, why = broken
                rejected.append(_reject(raw, ids, g, code, why))
                continue
            lane_key = str(raw.get("lane"))

        # The third lane's one rule, enforced in code rather than in the prompt:
        # news supplies the trigger, his own work supplies the point of view. A
        # candidate citing only the announcement fails the gate he already wrote.
        # (The arithmetic enforces it a second time in news_rules.score_news,
        # where anchor_support is the largest single term and would be zero.)
        cited_kinds = [{"source_kind": pm.source.source_kind} for pm in cited]
        if news_rules.needs_anchor(cited_kinds):
            rejected.append(
                _reject(
                    raw,
                    ids,
                    news_rules.GATE_NEEDS_ANCHOR,
                    news_rules.CODE_NEEDS_ANCHOR,
                    "this cites the announcement and nothing of his: no call, no "
                    "commit, no standing fact. The news is the trigger, not the idea.",
                )
            )
            continue

        public_text = " ".join(str(raw.get(k) or "") for k in ("title", "lesson", "public_angle"))
        if _OUTCOME_LANGUAGE.search(public_text) and not any(
            pm.moment.claim_type == "measured" for pm in cited
        ):
            match = _OUTCOME_LANGUAGE.search(public_text)
            rejected.append(
                _reject(
                    raw,
                    ids,
                    "concrete_supported_substance",
                    "invented_outcome",
                    f"states an outcome ('{match.group(0) if match else ''}') without a "
                    "cited measured moment",
                )
            )
            continue

        notes: list[str] = []
        model_note = str(raw.get("public_safety_notes") or "").strip()
        if model_note:
            notes.append(model_note)
        for pm in cited:
            m = pm.moment
            if m.speaker_confidence in ("low", "unknown"):
                notes.append(
                    f"Speaker attribution confidence is {m.speaker_confidence} for moment "
                    f"{pm.id}: paraphrase, do not quote or attribute."
                )
            if m.translation_label or m.language_uncertain:
                label = m.translation_label or "language uncertain"
                notes.append(f"Translation ({label}) for moment {pm.id}: paraphrase, do not quote.")
            if m.sensitivity_flags:
                notes.append(
                    f"Sensitive material ({', '.join(m.sensitivity_flags)}) in moment {pm.id}: "
                    "keep only the general lesson."
                )

        freshness_role = "news" if raw.get("freshness_role") == "news" else "evergreen"
        if freshness_role == "news":
            vnote = str(raw.get("verification_note") or "").strip()
            notes.append(
                "News claim: verify it is still current before recording."
                + (f" {vnote}" if vnote else "")
            )

        scores = raw.get("scores") if isinstance(raw.get("scores"), dict) else {}
        code_support = sum(
            CLAIM_SUPPORT.get(pm.moment.claim_type, 0.3)
            * (0.7 if pm.moment.speaker_confidence == "low" else 1.0)
            for pm in cited
        ) / len(cited)
        support = 0.5 * code_support + 0.5 * _score(scores.get("support_strength", 2.5))
        rank_score = (
            0.40 * _score(scores.get("owner_relevance"))
            + 0.35 * _score(scores.get("useful_lesson"))
            + 0.25 * support
        )
        if freshness_role == "evergreen" and any(pm.in_week for pm in cited):
            rank_score += 0.05  # freshness is only a small bonus for evergreen ideas

        # Third lane: a news-led candidate is scored on the news formula, whose
        # largest term is the support of its NON-news citations. The appraisal's
        # scores, dates and weight travel on the news moment's news_ref, so this
        # never joins back to the news tables.
        news = _news_fields(cited)
        if news is not None:
            if news_rules.should_convert_to_evergreen(news["perishability"]):
                # `durable` is a confession that it was never news. Keep the
                # lesson, drop the headline, take no news slot.
                freshness_role = "evergreen"
                news = None
            else:
                parts = news_rules.score_news(
                    citations=[{"source_kind": pm.source.source_kind,
                                "claim_type": pm.moment.claim_type,
                                "speaker_confidence": pm.moment.speaker_confidence}
                               for pm in cited],
                    scores=news["scores"],
                    published_at=news["published_at"],
                    expires_at=news["expires_at"],
                    now=datetime.now(UTC).replace(tzinfo=None),
                    owner_workspace=cited[0].source.workspace_id if cited else None,
                )
                rank_score = parts.total
                freshness_role = "news"
                notes.append(f"News score: {parts.explain()}")

        audience = raw.get("audience")
        primary_kind, primary_id = _primary_source_kind(raw, cited)
        out = {
                "news": news,
                "moment_ids": ids,
                "title": str(raw.get("title") or "").strip()[:300],
                "lesson": str(raw.get("lesson") or "").strip(),
                "audience": audience if audience in audiences else "both",
                "reasons_to_care": [str(r) for r in (raw.get("reasons_to_care") or [])][:6],
                "public_angle": str(raw.get("public_angle") or "").strip(),
                "public_safety_notes": "\n".join(dict.fromkeys(notes)) or None,
                "gates": {
                    g: {"pass": True, "reason": str(gates[g]["reason"])} for g in gate_names
                },
                "freshness_role": freshness_role,
                "rank_score": round(rank_score, 4),
                "citations_private": [_citation(pm) for pm in cited],
            }
        if shape:
            out["gates"]["_topic_shape"] = shape
            if asked_on:
                out["gates"]["_asked_on_calls"] = asked_on
            # A small push, like freshness: enough to win a tie, never to pass a weak idea.
            out["rank_score"] = round(out["rank_score"] + SHAPE_BONUS * (1 + min(asked_on, 3) / 3), 4)
        if cited and news_rules.owner_policy(cited[0].source.workspace_id) and isinstance(raw.get("copywriting_lesson"), bool):
            out["gates"]["_copywriting_lesson"] = raw["copywriting_lesson"]
        if cited and news_rules.owner_policy(cited[0].source.workspace_id) and primary_kind:
            out["gates"]["_primary_source_kind"] = primary_kind
            if primary_id:
                out["gates"]["_primary_moment_id"] = primary_id
            if primary_kind == "github_commit_group" and raw.get("solution_central") is True:
                names = {
                    _verified_solution_for_pool_moment(pm)
                    for pm in cited if pm.source.source_kind == "github_commit_group"
                }
                if len(names) == 1 and None not in names:
                    out["gates"]["_solution_central"] = True
        if cited and news_rules.owner_policy(cited[0].source.workspace_id):
            if isinstance(raw.get("software_demo"), bool) or software_only:
                demonstrated = [
                    cite for pm, cite in zip(cited, out["citations_private"], strict=True)
                    if pm.source.source_kind == "github_commit_group"
                    and lineup.shows_software_behavior(pm.moment.lesson_summary or "")
                ]
                out["gates"]["_software_demo"] = bool(
                    raw.get("software_demo") is not False and primary_kind == "github_commit_group"
                    and lineup.shows_software_behavior(public_text)
                    and lineup.has_pinned_build_proof(demonstrated)
                )
            if software_only and not out["gates"]["_software_demo"]:
                rejected.append(_reject(raw, ids, "concrete_supported_substance", "not_software_demo",
                                        "The requested video needs a demonstrable software capability "
                                        "with a pinned code citation."))
                continue
            chosen = next((_spoken_length(pm) for pm in cited if pm.id == primary_id or len(cited) == 1), None)
            if chosen or video_formats:
                from tce.editorial.video_formats import FORMAT_KEY

                length = raw.get("video_format") if video_formats else chosen
                if length is None and video_formats and len(video_formats) == 1:
                    # A single choice is already explicit in the creator's request.
                    length = video_formats[0]
                if (video_formats and length not in video_formats) or (chosen and length != chosen):
                    rejected.append(_reject(raw, ids, "unspecified", "wrong_video_length",
                                            "The idea did not fit a requested video length."))
                    continue
                out["gates"][FORMAT_KEY] = length
        if lane_key is not None:
            out["lane"] = lane_key
        accepted.append(out)
    return accepted, rejected


def creator_selected_draft(
    ws: uuid.UUID, candidate_id: uuid.UUID, title: str, idea: str,
    provenance: dict[str, Any], citations: list[dict[str, Any]],
) -> TopicCandidate:
    """An explicit creator production decision, never an automatic topic recommendation."""
    return TopicCandidate(
        id=candidate_id, workspace_id=ws, week_start=lineup.week_start_for(None),
        title=title[:300], lesson=idea, audience="both", public_angle=idea, reasons_to_care=[],
        moment_ids=[], gates={"_studio_draft": provenance}, citations_private=citations,
        status="selected", origin=ORIGIN_OWNER_OVERRIDE, freshness_role="evergreen",
        editor_notes="Created when the creator chose Make this video.",
    )


async def save_reviewed_news_candidate(
    db: AsyncSession,
    ws: uuid.UUID,
    raw: dict[str, Any],
    pool: list[PoolMoment],
    review_ref: str,
) -> TopicCandidate:
    """Persist an in-session editorial review through the normal quality gates.

    No model job is created or impersonated. Proof is reloaded from this
    workspace, and the caller owns the transaction. Existing human choices and
    other candidates are preserved, including on a repeated import.
    """
    from tce.editorial.common import current_week_start
    from tce.models.news import NewsItem

    if not news_rules.owner_policy(ws):
        raise ValueError("Reviewed news is owner-only.")
    review_ref = str(review_ref or "").strip()
    if not review_ref or len(review_ref) > 200:
        raise ValueError("A review reference of 1 to 200 characters is required.")
    try:
        ids = {uuid.UUID(str(value)) for value in raw.get("moment_ids", [])}
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid reviewed news proof IDs.") from exc
    supplied_ids = {pm.moment.id for pm in pool}
    if not ids or not ids.issubset(supplied_ids):
        raise ValueError("All reviewed news proof must be in the supplied pool.")
    rows = (await db.execute(
        select(EvidenceMoment, EvidenceSource)
        .join(EvidenceSource, EvidenceMoment.source_id == EvidenceSource.id)
        .where(
            EvidenceMoment.id.in_(supplied_ids), EvidenceMoment.workspace_id == ws,
            EvidenceSource.workspace_id == ws, EvidenceMoment.status == "active",
            EvidenceMoment.source_version_hash == EvidenceSource.version_hash,
        )
    )).all()
    if {m.id for m, _ in rows} != supplied_ids or any(source_is_excluded(s) for _, s in rows):
        raise ValueError("Reviewed news proof is foreign, stale, missing or excluded.")
    verified = [PoolMoment(m, s, True) for m, s in rows]
    cited = [pm for pm in verified if pm.moment.id in ids]
    news = [pm for pm in cited if pm.source.source_kind == news_rules.NEWS_KIND]
    if len(news) != 1:
        raise ValueError("Reviewed news requires exactly one announcement as proof.")
    ref = news[0].moment.news_ref or {}
    anchor_ids = set(str(value) for value in ref.get("anchor_moment_ids") or [])
    if not any(
        pm.id in anchor_ids and pm.source.source_kind == news_rules.STANDING_KIND
        and pm.moment.extraction_job_id is None
        and (pm.moment.news_ref or {}).get("standing") is True
        and (pm.moment.news_ref or {}).get("anchor_kind")
        in {"problem_pattern", "client_solution", "vendor"}
        for pm in cited
    ):
        raise ValueError("Reviewed news requires its actual human standing proof.")
    item_id = _coerce_news_id(ref)
    item = (await db.execute(select(NewsItem).where(
        NewsItem.id == item_id, NewsItem.workspace_id == ws,
    ).with_for_update())).scalar_one_or_none()
    now = _now()
    expiry = _parse_dt(ref.get("expires_at"))
    if (item is None or not item.matched or not item.primary_url
            or item.published_at is None or item.published_at > now
            or expiry is None or expiry <= now):
        raise ValueError("Reviewed news needs a dated primary source and valid expiry.")
    accepted, rejected = enforce_candidates([raw], verified, {pm.id for pm in verified})
    if rejected or len(accepted) != 1:
        rejection = rejected[0] if rejected else {}
        raise ValueError(
            f"Reviewed news gate refused: {rejection.get('code', 'invalid')} "
            f"{rejection.get('reason', '')}"
        )
    clean = accepted[0]
    if not clean.get("news") or clean["rank_score"] < news_rules.FIRST_SLOT_FLOOR:
        raise ValueError("Reviewed news does not meet the 0.70 news quality floor.")
    cid = uuid.uuid5(ws, "reviewed-news:" + review_ref + str(item_id))
    existing = await db.get(TopicCandidate, cid)
    if existing is not None:
        if existing.workspace_id != ws or existing.news_item_id != item_id:
            raise ValueError("Review identity does not match this story.")
        return existing
    start, _ = week_bounds(current_week_start())
    gates = {
        **clean["gates"], "_news_category": clean["news"].get("news_category", "other"),
        "_news_recovery": {"state": "qualified", "policy": news_rules.OWNER_POLICY_VERSION},
        "_editorial_review": {"reference": review_ref, "reviewed_at": now.isoformat()},
    }
    candidate = TopicCandidate(
        id=cid, workspace_id=ws, week_start=start,
        selection_run_id=uuid.uuid5(ws, "reviewed-news:" + review_ref),
        moment_ids=clean["moment_ids"], title=clean["title"], lesson=clean["lesson"],
        audience=clean["audience"], reasons_to_care=clean["reasons_to_care"],
        public_angle=clean["public_angle"], public_safety_notes=clean["public_safety_notes"],
        gates=gates, rank_score=clean["rank_score"], freshness_role="news",
        citations_private=clean["citations_private"], status="proposed",
        prompt_version="reviewed_news.v1", job_id=None, origin=ORIGIN_SELECTOR,
        editor_notes=f"In-session editorial review: {review_ref}. No model job.",
        news_item_id=item_id, expires_at=expiry, created_at=now, updated_at=now,
    )
    db.add(candidate)
    await db.flush()
    return candidate


# ---------------------------------------------------------------------------
# Global ranking across shard finalists
# ---------------------------------------------------------------------------
# Shards are judged separately, so two shards can each propose the same lesson from
# different sources (a meeting and a repo). One more subscription job sees every
# validated finalist of the run at once and picks the week's set: best first, no
# redundant lessons, at most max_candidates, fewer when fewer are strong. It chooses
# among existing finalist keys only; wording and citations stay exactly as validated.

RANK_AGENT_NAME = "editorial_ranker"
RANK_PROMPT_VERSION = "editorial_rank.v1"
_FINALISTS_MARKER = "FINALISTS (JSON):\n"

RANK_SYSTEM_PROMPT = """\
You are the final editor for Ziv Raviv's coaching content. Several editors each read part \
of this week's evidence and proposed finalists; every finalist below already passed all \
four gates and has checked citations. You see all of them together and choose the week's \
set.

Choose like an editor who wants the strongest, most useful week for coaches first and \
event-industry small business owners second:
- Pick the finalists most worth Ziv saying on camera, best first.
- Never pick two finalists that teach the same lesson, even when they come from different \
sources (a meeting and a code change can show the same decision). Keep the better-supported \
or more useful one and list the other as a duplicate of it.
- A coaching lesson that does not mention AI is as valuable as an AI one. Do not prefer an \
idea because it is recent; freshness is only a tie-breaker.
- Return at most the number asked for, and fewer when fewer are strong. Do not fill a quota.
- Use only the finalist keys given. Do not rewrite titles or lessons.
- Account for every key exactly once: selected, duplicates or not_selected, each with a \
one-sentence reason.

Return only JSON matching the schema."""

# 5-Oct: a workspace with idea lanes (Matan) is ranked as a performer's week, never as
# "Ziv Raviv's coaching content". Owner workspaces keep RANK_SYSTEM_PROMPT exactly.
RANK_LANES_PROMPT_VERSION = "editorial_rank.v1.lanes"


def rank_system_for(profile: Any = None, *, owner: bool = False) -> str:
    if profile is None and owner:
        return RANK_SYSTEM_PROMPT.replace("coaching content", "recording week", 1) + (
            "\nFor Ziv's AI builders and small-business operators, compare the workflow the "
            "viewer would see. Different demonstrations can teach the same broad lesson. "
            "Keep distinct, evidence-backed jobs; collapse repeats of the same demonstration."
        )
    if profile is None:
        return RANK_SYSTEM_PROMPT
    from tce.editorial.persona import swap

    return swap(
        RANK_SYSTEM_PROMPT,
        (
            (
                "You are the final editor for Ziv Raviv's coaching content.",
                "You are the final editor for a performer's short videos, one idea lane each.",
            ),
            ("passed all four gates", "passed all of its gates"),
            (
                "Choose like an editor who wants the strongest, most useful week for coaches first "
                "and "
                "event-industry small business owners second:",
                "Choose like an editor who wants the strongest week for people who book or attend "
                "Israeli events and people curious about mentalism, from every lane that has "
                "strong "
                "ideas:",
            ),
            (
                "- Pick the finalists most worth Ziv saying on camera, best first.",
                "- Pick the finalists most worth him saying on camera, best first.",
            ),
            (
                "- A coaching lesson that does not mention AI is as valuable as an AI one. "
                "Do not prefer an "
                "idea because it is recent; freshness is only a tie-breaker.",
                "- Do not prefer an idea because it is recent; freshness is only a tie-breaker. "
                "Never "
                "pick an idea that explains how an effect is done or tells a story as his.",
            ),
        ),
    )


RANK_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "selected": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"key": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["key", "reason"],
            },
        },
        "duplicates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "duplicate_of": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["key", "duplicate_of", "reason"],
            },
        },
        "not_selected": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"key": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["key", "reason"],
            },
        },
    },
    "required": ["selected", "duplicates", "not_selected"],
}


def _finalist_item(key: str, cand: dict[str, Any]) -> dict[str, Any]:
    evidence = [
        {
            "source_kind": c.get("source_kind"),
            "occurred_at": c.get("occurred_at"),
            "claim_type": c.get("claim_type"),
            "speaker_confidence": c.get("speaker_confidence"),
            "excerpt_private": str(c.get("excerpt_private") or "")[:300],
        }
        for c in cand.get("citations_private") or []
    ]
    return {
        "key": key,
        "shard": cand.get("shard"),
        "cites": list(cand["moment_ids"]),
        "title": cand["title"],
        "lesson": cand["lesson"],
        "audience": cand["audience"],
        "reasons_to_care": cand.get("reasons_to_care") or [],
        "public_angle": cand["public_angle"],
        "freshness_role": cand["freshness_role"],
        "support_score": cand["rank_score"],
        "evidence": evidence,
    }


def build_rank_prompt(
    strategy_text: str,
    finalists: list[tuple[str, dict[str, Any]]],
    max_candidates: int,
    week_start: datetime,
    shards: int,
    on_the_list: list[dict[str, str]] | None = None,
) -> str:
    # The first lines are durable headers parsed by tce.editorial.common; the finalists
    # block must stay last (a resumed run reads it back to map keys to evidence).
    parts = [
        f"WEEK STARTING: {week_start.date().isoformat()}\n"
        "SELECTION STAGE: rank\n"
        f"SELECTION SHARDS: {shards}\n"
        f"RETURN AT MOST {max_candidates} candidates for the whole week. Fewer or zero "
        "is correct when fewer are strong.",
        "STRATEGY (effective for this workspace):\n" + (strategy_text or "(none)"),
    ]
    if on_the_list:
        # Earlier weeks each ranked their own finalists and could not see these. Two
        # weeks of evidence can raise one lesson twice and both runs are right, which
        # is how the same idea reached the list from two directions.
        parts.append(
            "ALREADY ON THE LIST - ideas from earlier weeks he has not recorded yet. "
            "Never select a finalist that teaches one of these again; list it as a "
            "duplicate with duplicate_of set to the finalist key it most resembles, or "
            "in not_selected saying which of these it repeats.\n"
            + "\n".join(f"- {i['title']}: {i['lesson']}" for i in on_the_list)
        )
    parts.append(
        f"{len(finalists)} validated finalists from {shards} separately judged shards "
        "of this week's evidence. support_score is the code's evidence-support score "
        "(0-1), a signal, not the answer."
    )
    parts.append(
        _FINALISTS_MARKER + json.dumps([_finalist_item(k, c) for k, c in finalists], indent=1)
    )
    return "\n\n".join(parts)


def parse_rank_finalists(prompt: str) -> dict[str, frozenset[str]]:
    """key -> cited moment ids, read back from a stored rank prompt."""
    if _FINALISTS_MARKER not in prompt:
        return {}
    try:
        items = json.loads(prompt.split(_FINALISTS_MARKER, 1)[1])
    except ValueError:
        return {}
    return {
        str(i["key"]): frozenset(str(m) for m in i.get("cites") or [])
        for i in items
        if isinstance(i, dict) and i.get("key")
    }


def cap_per_shard(
    finalists: list[dict[str, Any]], max_candidates: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Explicit finalist-pool guardrail: each shard was asked for at most max_candidates,
    so a shard that returned more keeps its best max_candidates by support score and the
    rest are recorded as rejections (code shard_cap). Nothing is dropped silently and
    nothing is cut by recency."""
    by_shard: dict[Any, list[dict[str, Any]]] = {}
    for cand in finalists:
        by_shard.setdefault(cand.get("shard"), []).append(cand)
    keep_ids = set()
    capped: list[dict[str, Any]] = []
    for cands in by_shard.values():
        ordered = sorted(cands, key=lambda c: c["rank_score"], reverse=True)
        keep_ids.update(id(c) for c in ordered[:max_candidates])
        for extra in ordered[max_candidates:]:
            cut = _reject(
                extra,
                extra["moment_ids"],
                "unspecified",
                "shard_cap",
                f"its shard returned more than the {max_candidates} finalists it was asked "
                "for; kept that shard's best by evidence support",
            )
            cut["job_id"] = extra.get("job_id")
            capped.append(cut)
    return [c for c in finalists if id(c) in keep_ids], capped


def apply_rank_output(
    data: dict[str, Any],
    finalists: list[tuple[str, dict[str, Any]]],
    max_candidates: int,
    rank_job_id: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Map the ranker's keys back to validated finalists. Returns (final, rejected, report).

    Only known keys count; order is the ranker's; anything beyond max_candidates is cut
    and recorded; a finalist the ranker neither selected nor explained is recorded with
    exactly that fact, never with an invented reason."""
    by_key = dict(finalists)
    report: dict[str, Any] = {
        "unknown_keys": [],
        "cut_over_max": [],
        "unaccounted_keys": [],
        "duplicates": 0,
        "not_selected": 0,
    }
    final: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    decided: set[str] = set()

    def rej(key: str, code: str, reason: str) -> None:
        cand = by_key[key]
        row = _reject(cand, cand["moment_ids"], "unspecified", code, reason)
        row["job_id"] = rank_job_id
        rejected.append(row)
        decided.add(key)

    for item in data.get("selected") or []:
        key = str((item or {}).get("key") or "") if isinstance(item, dict) else ""
        if key not in by_key:
            report["unknown_keys"].append(key)
            continue
        if key in decided:
            continue
        if len(final) >= max_candidates:
            report["cut_over_max"].append(key)
            rej(key, "rank_cap", f"the global ranking listed more than {max_candidates}")
            continue
        cand = dict(by_key[key])
        cand["job_id"] = cand.get("job_id")
        cand["rank_reason"] = str(item.get("reason") or "")
        final.append(cand)
        decided.add(key)
    for item in data.get("duplicates") or []:
        if not isinstance(item, dict):
            continue
        key, other = str(item.get("key") or ""), str(item.get("duplicate_of") or "")
        if key not in by_key:
            report["unknown_keys"].append(key)
            continue
        if key in decided:
            continue
        of = f" Duplicate of: {by_key[other]['title']}." if other in by_key else ""
        rej(key, "duplicate_lesson", (str(item.get("reason") or "") + of).strip())
        report["duplicates"] += 1
    for item in data.get("not_selected") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "")
        if key not in by_key:
            report["unknown_keys"].append(key)
            continue
        if key in decided:
            continue
        rej(key, "not_selected_globally", str(item.get("reason") or ""))
        report["not_selected"] += 1
    for key, _cand in finalists:
        if key not in decided:
            report["unaccounted_keys"].append(key)
            rej(
                key,
                "rank_unaccounted",
                "the global ranking neither selected nor explained this finalist",
            )
    return final, rejected, report


def _valid_rank_output(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and all(
            isinstance(data.get(k, []), list) for k in ("selected", "duplicates", "not_selected")
        )
        and any(k in data for k in ("selected", "duplicates", "not_selected"))
    )


async def _global_rank(
    session: AsyncSession,
    ws: uuid.UUID,
    run_id: uuid.UUID,
    start: datetime,
    max_candidates: int,
    shards_n: int,
    finalists_pool: list[dict[str, Any]],
    stored_rank_job: Any,
    result: SelectionResult,
    coverage: dict[str, Any],
    activity: Any,
    on_the_list: list[dict[str, str]] | None = None,
) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """Run (or resume) the run's one ranking job. Returns (ok, final, rejected).

    Not ok means the result/coverage already say why and nothing may be saved."""
    key_text = selection_key_text(ws, run_id, stage="rank")
    row: dict[str, Any] = {
        "stage": "rank",
        "status": None,
        "job_id": None,
        "shards": shards_n,
        "finalists": len(finalists_pool),
        "detail": None,
        "retry_at": None,
    }
    coverage["rank"] = row
    late: list[dict[str, Any]] = []
    requeue = False
    if stored_rank_job is not None:
        req = replay_request(stored_rank_job, key_text)
        stored = parse_rank_finalists(job_prompt_text(stored_rank_job.request_json))
        if req is None or not stored:
            row.update(status="failed", job_id=str(stored_rank_job.id))
            result.status = "failed"
            result.detail = (
                f"the ranking job {stored_rank_job.id} of this run could not be rebuilt "
                "exactly; nothing was saved. Start a new selection."
            )
            return False, [], []
        by_ids = {frozenset(c["moment_ids"]): c for c in finalists_pool}
        finalists: list[tuple[str, dict[str, Any]]] = []
        gone: list[str] = []
        for key, ids in stored.items():
            cand = by_ids.pop(ids, None)
            if cand is None:
                gone.append(key)
            else:
                finalists.append((key, cand))
        late = list(by_ids.values())
        row.update(finalists=len(finalists), no_longer_finalists=gone)
        requeue = job_can_requeue(stored_rank_job)
    else:
        finalists = [(f"F{i}", c) for i, c in enumerate(finalists_pool, start=1)]
        strategy = await load_effective_strategy(session, ws)
        req = LLMRequest(
            job_type=JOB_TYPE,
            agent_name=RANK_AGENT_NAME,
            messages=[
                {
                    "role": "user",
                    "content": build_rank_prompt(
                        strategy.text, finalists, max_candidates, start, shards_n, on_the_list
                    ),
                }
            ],
            system=rank_system_for(lane_profile.profile_for(ws), owner=news_rules.owner_policy(ws)),
            output_schema=RANK_OUTPUT_SCHEMA,
            # Every finalist remains explicit; reduction rounds can be added if measured
            # prompt size approaches the provider context window.
            max_tokens=16384,
            prompt_version=(
                RANK_PROMPT_VERSION
                if lane_profile.profile_for(ws) is None
                else RANK_LANES_PROMPT_VERSION
            ),
            workspace_id=ws,
            run_id=run_id,
            idempotency_key=key_text,
        )

    activity(
        f"Global ranking: {len(finalists)} validated finalists from {shards_n} shards "
        f"(choosing at most {max_candidates})"
    )
    try:
        if requeue:
            llm = await _llm.complete(req, requeue_failed=True)
        else:
            llm = await _llm.complete(req)
    except LLMUnavailable as exc:
        if exc.job_id:
            result.job_ids.append(exc.job_id)
        row.update(
            job_id=str(exc.job_id) if exc.job_id else None,
            status=exc.status,
            detail=exc.detail,
            retry_at=exc.retry_at.isoformat() if exc.retry_at else None,
        )
        result.retry_at = exc.retry_at or result.retry_at
        result.status = exc.status
        result.detail = (
            f"global ranking {exc.status}: {exc.detail}. All {shards_n} shard jobs finished "
            "and are kept; nothing was saved and earlier candidates are untouched. Retrying "
            "resumes the same ranking job."
        )
        return False, [], []

    result.job_ids.append(llm.job_id)
    row["job_id"] = str(llm.job_id)
    activity("Global ranking returned; applying it", job_id=llm.job_id)
    data = llm.structured if isinstance(llm.structured, dict) else None
    if data is None:
        try:
            data = json.loads(llm.text)
        except (TypeError, ValueError):
            data = None
    if not _valid_rank_output(data):
        row.update(status="invalid_output", detail="ranking job returned no usable JSON")
        result.status = "failed"
        result.detail = (
            "the global ranking job returned no usable answer; nothing was saved and earlier "
            "candidates are untouched. Start a new selection to rank again."
        )
        return False, [], []

    final, rejected, report = apply_rank_output(data, finalists, max_candidates, llm.job_id)
    for cand in late:
        cut = _reject(
            cand,
            cand["moment_ids"],
            "unspecified",
            "not_ranked",
            "became a finalist after this run's ranking job was built (the evidence changed); "
            "run a new selection to rank it",
        )
        cut["job_id"] = cand.get("job_id")
        rejected.append(cut)
    row.update(
        status="succeeded",
        selected=len(final),
        rank_reasons=[
            {"moment_ids": c["moment_ids"], "title": c["title"], "reason": c.get("rank_reason")}
            for c in final
        ],
        not_ranked=len(late),
        **report,
    )
    if report["unaccounted_keys"] or report["unknown_keys"] or late:
        extra = (
            f"Global ranking: {len(report['unaccounted_keys'])} finalist(s) neither selected "
            f"nor explained, {len(report['unknown_keys'])} unknown key(s) ignored, "
            f"{len(late)} finalist(s) not ranked (see coverage.rank)."
        )
        result.detail = f"{result.detail} {extra}" if result.detail else extra
    return True, final, rejected


async def _filmed_check(
    session: AsyncSession,
    ws: uuid.UUID,
    run_id: uuid.UUID,
    final: list[dict[str, Any]],
    result: SelectionResult,
    coverage: dict[str, Any],
    activity: Any,
) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """Hold back every idea that would make a video he already filmed again
    (T-27672). Returns (ok, kept, rejected); not ok means the result and coverage
    already say why and nothing may be saved, exactly like the ranking."""
    row: dict[str, Any] = {"stage": "filmed", "status": "skipped", "job_id": None}
    coverage["filmed"] = row
    if not final:
        row["detail"] = "no ideas to check"
        return True, final, []
    filmed = await filmed_repeats.filmed_videos(session, ws)
    row["filmed"] = len(filmed)
    if not filmed:
        row["detail"] = "nothing filmed yet"
        return True, final, []

    req = filmed_repeats.build_request(ws, run_id, filmed, final)
    activity(f"Checking {len(final)} idea(s) against {len(filmed)} filmed video(s)")
    try:
        llm = await _llm.complete(req, requeue_failed=True)
    except LLMUnavailable as exc:
        if exc.job_id:
            result.job_ids.append(exc.job_id)
        row.update(
            job_id=str(exc.job_id) if exc.job_id else None,
            status=exc.status,
            detail=exc.detail,
            retry_at=exc.retry_at.isoformat() if exc.retry_at else None,
        )
        result.retry_at = exc.retry_at or result.retry_at
        result.status = exc.status
        result.detail = (
            f"the filmed-video check {exc.status}: {exc.detail}. Nothing was saved and "
            "earlier candidates are untouched; retrying resumes the same check."
        )
        return False, [], []

    result.job_ids.append(llm.job_id)
    row["job_id"] = str(llm.job_id)
    data = llm.structured if isinstance(llm.structured, dict) else None
    if data is None:
        try:
            data = json.loads(llm.text)
        except (TypeError, ValueError):
            data = None
    if not filmed_repeats.valid_output(data):
        row.update(status="invalid_output", detail="the filmed-video check returned no verdicts")
        result.status = "failed"
        result.detail = (
            "the filmed-video check returned no usable answer; nothing was saved and "
            "earlier candidates are untouched. Start a new selection to check again."
        )
        return False, [], []

    verdicts = filmed_repeats.read_verdicts(data, filmed, len(final))
    kept: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for i, cand in enumerate(final, start=1):
        video = verdicts.repeats.get(filmed_repeats.idea_key(i))
        if video is None:
            kept.append(cand)
            continue
        dup = _reject(
            cand,
            cand["moment_ids"],
            "unspecified",
            "duplicate_filmed",
            filmed_repeats.reason_for(video),
        )
        dup["job_id"] = cand.get("job_id")
        dup["filmed_id"] = str(video.id)
        rejected.append(dup)
    row.update(
        status="succeeded",
        checked=len(final),
        repeats=len(rejected),
        repeated=[
            {"title": r["title"], "filmed_id": r["filmed_id"], "reason": r["reason"]}
            for r in rejected
        ],
        unknown_keys=verdicts.unknown_keys,
        unanswered=verdicts.unanswered,
    )
    if rejected:
        activity(
            f"{len(rejected)} of {len(final)} ideas would repeat a video already filmed; "
            f"proposing {len(kept)}"
        )
    return True, kept, rejected


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


async def _workspace_moment_ids(
    session: AsyncSession, workspace_id: uuid.UUID, ids: list[str]
) -> set[str]:
    uuids = []
    for i in ids:
        try:
            uuids.append(uuid.UUID(str(i)))
        except ValueError:
            continue
    if not uuids:
        return set()
    rows = (
        await session.execute(
            select(EvidenceMoment.id).where(
                EvidenceMoment.workspace_id == workspace_id, EvidenceMoment.id.in_(uuids)
            )
        )
    ).scalars()
    return {str(r) for r in rows}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso_z(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


@dataclass
class ShardSpec:
    shard: int
    shards: int
    request: LLMRequest
    moment_ids: list[str]
    requeue_failed: bool = False
    job_status: str | None = None  # stored job status when resuming
    # News shard only: anchors that may be cited but are not accounted for here.
    context_ids: list[str] = field(default_factory=list)


async def _stored_shard_specs(
    session: AsyncSession, ws: uuid.UUID, run_id: uuid.UUID
) -> tuple[list[ShardSpec], Any, str | None]:
    """Rebuild the exact requests of a run that already has jobs.

    Returns (shard specs, stored ranking job or None, problem)."""
    jobs = (
        (
            await session.execute(
                select(LLMJob).where(
                    LLMJob.workspace_id == ws,
                    LLMJob.job_type == JOB_TYPE,
                    LLMJob.run_id == run_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not jobs:
        return [], None, None
    specs: list[ShardSpec] = []
    rank_job = None
    expected = None
    for job in jobs:
        meta = parse_selection_header(job_prompt_text(job.request_json))
        if meta is None:
            return [], None, f"job {job.id} has no selection header; start a new selection"
        if meta["stage"] == "rank":
            rank_job = job
            continue
        key = selection_key_text(ws, run_id, meta["shard"], meta["shards"])
        req = replay_request(job, key)
        if req is None:
            return [], None, f"job {job.id} could not be rebuilt exactly; start a new selection"
        expected = meta["shards"]
        specs.append(
            ShardSpec(
                shard=meta["shard"] or 1,
                shards=meta["shards"],
                request=req,
                moment_ids=meta["moment_ids"],
                context_ids=meta.get("context_ids") or [],
                requeue_failed=job_can_requeue(job),
                job_status=job.status,
            )
        )
    specs.sort(key=lambda s: s.shard)
    if expected is None or len(specs) != expected or len({s.shard for s in specs}) != expected:
        return (
            specs,
            rank_job,
            (
                f"run has {len(specs)} of {expected} shard jobs (interrupted while enqueueing); "
                "start a new selection"
            ),
        )
    return specs, rank_job, None


_FAILURE_ORDER = ("failed", "invalid_output", "cancelled", "waiting_capacity", "timeout")


def _supersedable(
    row: TopicCandidate, scoped_ids: set[str] | None, adds_only: bool = False
) -> bool:
    """Whether a run may withdraw this row. A whole-week run may withdraw any
    (it re-proposes the week whole); a run scoped to some sources only rows that
    cite one of its own moments; a run that only adds, none."""
    if adds_only:
        return False
    if scoped_ids is None:
        return True
    return any(str(i) in scoped_ids for i in (row.moment_ids or []))


async def select_candidates(
    sessionmaker_or_session: SessionSource,
    workspace_id: uuid.UUID | str,
    week_start: date | datetime | str,
    *,
    max_candidates: int = 6,
    selection_run_id: uuid.UUID | None = None,
    on_activity: Any = None,
    source_ids: list[uuid.UUID] | None = None,
    adds_only: bool = False,
    week_news_counts: bool = False,
    software_only: bool = False,
    video_formats: list[str] | None = None,
) -> SelectionResult:
    """Run (or resume) one selection for a week.

    `adds_only` (an idea he said on a call, a research run he started): the run
    only ever ADDS ideas. Nothing already on the week is withdrawn, and an idea
    that repeats one already on the list, this week included, is recorded as a
    duplicate instead of saved twice.

    `week_news_counts` (the daily news step, 14-Oct): news ideas already on this
    week's list count toward the weekly news ceiling. A run Ziv asked for himself
    leaves it off, so asking for news is never refused by the engine's own ones.

    Passing the `selection_run_id` of a run whose jobs already exist resumes it: the
    stored requests are replayed under the same idempotency keys, so the queue returns
    the existing jobs (finished ones immediately) and nothing is enqueued twice.
    """
    ws = coerce_uuid(workspace_id)
    start, _end = week_bounds(week_start)
    # None for every workspace not named in TCE_WORKSPACE_LANE_PROFILES: the owner
    # path below is then exactly what it was.
    profile = lane_profile.profile_for(ws)
    cap = profile.max_candidates if profile is not None else MAX_CANDIDATES_CAP
    if profile is None and not source_ids and news_rules.owner_policy(ws):
        cap = lineup.week_limit(ws)
    max_candidates = max(0, min(int(max_candidates), cap))
    owner_editorial = profile is None and news_rules.owner_policy(ws)
    software_only = software_only and owner_editorial
    from tce.editorial.video_formats import FORMAT_KEY, assignment, normalize_formats

    lengths = normalize_formats(video_formats) if video_formats else []
    # 17-Dec: a client whose ideas carry a planned length gets one on every idea, and may
    # ask for one; a run with lengths only adds, so it never withdraws an approved idea.
    client_lengths = profile is not None and profile.length_names is not None
    if client_lengths and not lengths:
        lengths = ["short", "medium", "regular"]
    if lengths and not (owner_editorial or client_lengths):
        raise ValueError("Length selection is unavailable here.")
    # A targeted search adds to the list. A short search cannot withdraw
    # every medium or regular topic the owner already considered for this week.
    if lengths:
        adds_only = True
    system_prompt = OWNER_SYSTEM_PROMPT if owner_editorial else SYSTEM_PROMPT
    if lengths:
        system_prompt += _length_brief(lengths)
    elif owner_editorial and max_candidates > 15:
        system_prompt += (
            "\nLook for distinct, filmable lessons at three lengths. For a full week aim for "
            "30 single actions with a visible payoff in 10-20 seconds, 10 worked examples "
            "that teach a decision and a check in 30-60 seconds, and 10 regular stories "
            "of 2-3 minutes that need context. Write the actual action and payoff into lesson. Never pad "
            "the list, repeat a takeaway or weaken the evidence rules to reach the goal."
        )
    if software_only:
        system_prompt += (
            "\n" + SOFTWARE_HUNT + " Return only true software_demo candidates. Explain the trigger, "
            "what the software does and what the viewer will see in plain words. Prefer distinct "
            "working features with a demonstrated or measured source and pinned code reference. "
            "A copy or coaching lesson sourced from a commit does not fill a requested code slot."
        )
    if profile is not None:
        system_prompt = profile.system_prompt
        if client_lengths:
            system_prompt += (
                "\nSet video_format on every candidate to the length that fits the idea best, "
                f"one of: {', '.join(lengths)}. short = one thought in 20-30 seconds, with no "
                "story; medium = one complete point in about a minute; regular = the whole "
                "picture and her own story in 2-3 minutes. Vary the lengths across the ideas."
            )
    output_schema = (
        lane_profile.output_schema_for(OUTPUT_SCHEMA, profile)
        if profile is not None
        else (OWNER_OUTPUT_SCHEMA if owner_editorial else OUTPUT_SCHEMA)
    )
    if lengths:
        output_schema = deepcopy(output_schema)
        item = output_schema["properties"]["candidates"]["items"]
        item["properties"]["video_format"] = {"type": "string", "enum": lengths}
        item["required"].append("video_format")
    gate_names = profile.gate_names if profile is not None else REJECTION_GATES
    run_id = selection_run_id or uuid.uuid4()

    def activity(msg: str, **kw: Any) -> None:
        if on_activity:
            on_activity(msg, **kw)

    async with open_session(sessionmaker_or_session) as session:
        activity("Building evidence pool")
        # The owner call is exactly the original one (callers and tests replace
        # collect_pool with the four-argument signature).
        plan = (
            await collect_pool(session, ws, start, source_ids)
            if profile is None
            else await collect_pool(session, ws, start, source_ids, profile=profile)
        )
        result = SelectionResult(
            selection_run_id=run_id,
            status="complete",
            pool_size=len(plan.moments),
            week_pool=plan.week_total,
            reserve_pool=plan.reserve_included,
            max_candidates=max_candidates,
        )
        coverage: dict[str, Any] = {
            "window": {
                "timezone": WEEK_TIMEZONE,
                "start_utc": _iso_z(plan.window_start),
                "end_utc": _iso_z(plan.window_end),
            },
            "week_moments": plan.week_total,
            "reserve": {
                "eligible": plan.reserve_eligible,
                "included": plan.reserve_included,
                "omitted": plan.reserve_eligible - plan.reserve_included,
                "policy": f"evergreen reserve: at most {RESERVE_POOL_LIMIT} unused earlier "
                "moments, newest first, round robin across sources"
                + (f", with up to {OWNER_HISTORICAL_BUILD_SLOTS} historical projects rotated weekly"
                   if not source_ids and profile is None and news_rules.owner_policy(ws) else ""),
            },
            "shards": [],
            "considered": 0,
            "unaccounted_moment_ids": [],
            "not_in_this_run_moment_ids": [],
            "no_longer_eligible_moment_ids": [],
            "complete": False,
        }
        result.coverage = coverage

        specs, stored_rank_job, problem = await _stored_shard_specs(session, ws, run_id)
        if problem:
            result.status = "failed"
            result.detail = problem
            return result
        pool_by_id = {pm.id: pm for pm in plan.moments}
        if specs:
            result.resumed = True
            # A resumed news shard needs its anchors back in reach, or every news
            # candidate it produced would now fail as an ineligible citation. They
            # are not in the week's pool (a month-old commit, a standing fact), so
            # they are reloaded by id. include_standing=False: only what the stored
            # prompt actually showed the model is citable.
            resumed_context = sorted({i for s in specs for i in s.context_ids})
            if resumed_context:
                for pm in await load_context(
                    session, ws, resumed_context, include_standing=False
                ):
                    pool_by_id.setdefault(pm.id, pm)
            if owner_editorial and SOFTWARE_HUNT in (specs[0].request.system or ""):
                software_only = True
            stored_max = parse_selection_header(specs[0].request.messages[0]["content"])
            stored_lengths = (stored_max or {}).get("video_formats", [])
            if (lengths and set(lengths) != set(stored_lengths)) or (stored_lengths and not owner_editorial):
                result.status = "failed"
                result.detail = "These lengths differ from the original selection. Start a fresh selection."
                return result
            if stored_lengths:
                lengths = stored_lengths
                adds_only = True
            if stored_max and stored_max["max_candidates"] is not None:
                max_candidates = result.max_candidates = stored_max["max_candidates"]
            in_run = {i for s in specs for i in s.moment_ids}
            coverage["not_in_this_run_moment_ids"] = [
                pm.id for pm in plan.moments if pm.in_week and pm.id not in in_run
            ]
            coverage["no_longer_eligible_moment_ids"] = sorted(
                i for i in in_run if i not in pool_by_id
            )
        elif plan.moments and max_candidates > 0:
            rest, news = split_news(plan.moments)
            shards = plan_shards(rest)
            # News gets one dedicated final shard, seated beside the anchors it
            # names so a candidate can cite them. Empty when the lane is off or
            # the week had nothing, in which case nothing below changes at all.
            news_context: list[PoolMoment] = []
            if news:
                news_context = await load_context(session, ws, anchor_ids_for(news))
                shards.append(news)
            contexts: dict[int, list[PoolMoment]] = (
                {len(shards): news_context} if news else {}
            )
            for pm in news_context:
                pool_by_id.setdefault(pm.id, pm)
            activity(f"Loading strategy and feedback ({len(plan.moments)} moments in pool)")
            strategy = await load_effective_strategy(session, ws)
            # Plan item 8 (27-Sep-2026): the idea-picker follows his post rules too.
            rules = await lineup.post_rules(session, ws)
            strategy_text = (
                strategy.text
                + "\n\nHIS POST RULES (they win over any call to action above):\n"
                + rules
            )
            feedback = await summarize_feedback(session, ws)
            feedback_text = feedback.to_prompt_text()
            for i, shard in enumerate(shards, start=1):
                prompt = build_selection_prompt(
                    strategy_text,
                    feedback_text,
                    shard,
                    max_candidates,
                    start,
                    shard=i,
                    shards=len(shards),
                    total_moments=len(plan.moments),
                    context=contexts.get(i),
                    profile=profile,
                    video_formats=lengths,
                    scoped=bool(source_ids),
                )
                specs.append(
                    ShardSpec(
                        shard=i,
                        shards=len(shards),
                        moment_ids=[pm.id for pm in shard],
                        context_ids=[pm.id for pm in contexts.get(i, [])],
                        request=LLMRequest(
                            job_type=JOB_TYPE,
                            agent_name=AGENT_NAME,
                            messages=[{"role": "user", "content": prompt}],
                            system=system_prompt,
                            output_schema=output_schema,
                            max_tokens=8192,
                            prompt_version=PROMPT_VERSION,
                            workspace_id=ws,
                            run_id=run_id,
                            # one job per shard of this run: a new run is a fresh
                            # selection, a resumed run replays the same keys
                            idempotency_key=selection_key_text(ws, run_id, i, len(shards)),
                        ),
                    )
                )

        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        if not specs:
            result.status = "no_evidence" if not plan.moments else "complete"
            if not plan.moments:
                result.detail = "No eligible evidence moments for this week"
            # max_candidates=0 asks for nothing: say so rather than claim coverage
            coverage["complete"] = not plan.moments
        else:
            n_moments = sum(len(s.moment_ids) for s in specs)
            done = {"n": 0}
            activity(
                f"Waiting for {len(specs)} subscription selection job(s) covering "
                f"{n_moments} moments" + (" (resumed)" if result.resumed else "")
            )

            in_flight = asyncio.Semaphore(MAX_IN_FLIGHT_SHARDS)

            async def run_shard(spec: ShardSpec) -> tuple[ShardSpec, Any, Any]:
                async with in_flight:
                    try:
                        if spec.requeue_failed:
                            llm = await _llm.complete(spec.request, requeue_failed=True)
                        else:
                            llm = await _llm.complete(spec.request)
                        outcome: tuple[ShardSpec, Any, Any] = (spec, llm, None)
                    except LLMUnavailable as exc:
                        outcome = (spec, None, exc)
                done["n"] += 1
                activity(
                    f"Selection shard {spec.shard}/{spec.shards} "
                    f"{'returned' if outcome[1] else outcome[2].status} "
                    f"({done['n']} of {len(specs)} finished)",
                    job_id=outcome[1].job_id if outcome[1] else outcome[2].job_id,
                )
                return outcome

            outcomes = await asyncio.gather(*(run_shard(s) for s in specs))

            shard_rows: list[dict[str, Any]] = []
            parsed: list[tuple[ShardSpec, uuid.UUID, dict[str, Any]]] = []
            for spec, llm, exc in outcomes:
                row: dict[str, Any] = {
                    "shard": spec.shard,
                    "shards": spec.shards,
                    "moments": len(spec.moment_ids),
                    "job_id": None,
                    "status": None,
                    "detail": None,
                    "retry_at": None,
                }
                if exc is not None:
                    row.update(
                        job_id=str(exc.job_id) if exc.job_id else None,
                        status=exc.status,
                        detail=exc.detail,
                        retry_at=exc.retry_at.isoformat() if exc.retry_at else None,
                    )
                    if exc.job_id:
                        result.job_ids.append(exc.job_id)
                    if exc.retry_at and (result.retry_at is None or exc.retry_at > result.retry_at):
                        result.retry_at = exc.retry_at
                else:
                    result.job_ids.append(llm.job_id)
                    row["job_id"] = str(llm.job_id)
                    data = llm.structured if isinstance(llm.structured, dict) else None
                    if data is None:
                        try:
                            data = json.loads(llm.text)
                        except (TypeError, ValueError):
                            data = None
                    if not isinstance(data, dict):
                        row.update(status="invalid_output", detail="job returned no valid JSON")
                    else:
                        row["status"] = "succeeded"
                        parsed.append((spec, llm.job_id, data))
                shard_rows.append(row)
            coverage["shards"] = shard_rows
            result.job_id = result.job_ids[0] if result.job_ids else None

            bad = [r for r in shard_rows if r["status"] != "succeeded"]
            if bad:
                # A shard that did not finish is NOT evidence that its moments were weak:
                # save nothing, supersede nothing, report every shard's state.
                statuses = {r["status"] for r in bad}
                worst = next((s for s in _FAILURE_ORDER if s in statuses), "failed")
                result.status = "failed" if worst == "invalid_output" else worst
                result.detail = (
                    "; ".join(
                        f"shard {r['shard']}/{r['shards']} {r['status']}"
                        + (f": {r['detail']}" if r["detail"] else "")
                        for r in bad
                    )
                    + f". {len(shard_rows) - len(bad)} of {len(shard_rows)} shard(s) finished; "
                    "nothing was saved and earlier candidates are untouched. Retrying resumes "
                    "the same jobs."
                )
                return result

            all_cited = [
                str(i)
                for _spec, _job, data in parsed
                for c in (data.get("candidates") or [])
                if isinstance(c, dict)
                for i in (c.get("moment_ids") or [])
            ]
            ws_ids = await _workspace_moment_ids(session, ws, all_cited)
            unaccounted: list[str] = []
            for spec, job_id, data in parsed:
                shard_ids = set(spec.moment_ids)
                # Context anchors are citable here but were never in spec.moment_ids,
                # so they cannot turn up in `missing` below: accounted exactly once,
                # in their own shard.
                shard_pool = [
                    pool_by_id[i]
                    for i in [*spec.moment_ids, *spec.context_ids]
                    if i in pool_by_id
                ]
                raw_candidates = data.get("candidates") or []
                acc, rej = enforce_candidates(raw_candidates, shard_pool, ws_ids, profile=profile,
                                              software_only=software_only, video_formats=lengths)
                accounted = {
                    str(i)
                    for c in raw_candidates
                    if isinstance(c, dict)
                    for i in (c.get("moment_ids") or [])
                }
                dropped_rejections = 0
                for r in data.get("rejections") or []:
                    if not isinstance(r, dict):
                        continue
                    ids = [str(i) for i in (r.get("moment_ids") or [])]
                    kept = [i for i in ids if i in shard_ids]
                    if ids and not kept:
                        # cites nothing this shard was shown (another tenant, a guess):
                        # not persisted, only counted
                        dropped_rejections += 1
                        continue
                    accounted.update(kept)
                    gate = r.get("gate") if r.get("gate") in gate_names else None
                    rej.append(
                        _reject(
                            r,
                            kept,
                            gate or "unspecified",
                            "model_rejected",
                            str(r.get("reason") or ""),
                        )
                    )
                for item in acc + rej:
                    item["job_id"] = job_id
                for item in acc:
                    item["shard"] = spec.shard
                accepted.extend(acc)
                rejected.extend(rej)
                missing = [i for i in spec.moment_ids if i not in accounted]
                unaccounted.extend(missing)
                for row in shard_rows:
                    if row["shard"] == spec.shard:
                        row.update(
                            accounted=len(shard_ids) - len(missing),
                            unaccounted=len(missing),
                            rejections_dropped=dropped_rejections,
                        )
            coverage["considered"] = sum(len(s.moment_ids) for s in specs)
            coverage["unaccounted_moment_ids"] = unaccounted
            coverage["complete"] = not unaccounted and not coverage["not_in_this_run_moment_ids"]
            notes = []
            if unaccounted:
                notes.append(
                    f"{len(unaccounted)} of {coverage['considered']} moments were not accounted "
                    "for by the model (coverage.unaccounted_moment_ids); they are not recorded "
                    "as rejections."
                )
            if coverage["not_in_this_run_moment_ids"]:
                notes.append(
                    f"{len(coverage['not_in_this_run_moment_ids'])} week moments arrived after "
                    "this resumed run started and were not judged "
                    "(coverage.not_in_this_run_moment_ids); run a new selection to include them."
                )
            result.detail = " ".join(notes) or None

        # A run is saved once. A second request resuming an already saved run (double
        # click, two processes) returns what was saved instead of writing it again.
        saved = (
            (
                await session.execute(
                    select(TopicCandidate).where(
                        TopicCandidate.workspace_id == ws,
                        TopicCandidate.selection_run_id == run_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if saved:
            result.candidates = [
                candidate_to_json(r)
                for r in sorted(saved, key=lambda r: r.rank or 0)
                if r.origin == ORIGIN_SELECTOR
            ]
            result.rejected = [
                {
                    "moment_ids": list(r.moment_ids or []),
                    "gate": (r.gates or {}).get("_rejection", {}).get("gate"),
                    "code": (r.gates or {}).get("_rejection", {}).get("code"),
                    "reason": r.editor_notes,
                    "title": r.title,
                }
                for r in saved
                if r.origin == ORIGIN_SELECTOR_REJECTED
            ]
            result.detail = "this selection run was already saved; returning the saved rows"
            return result

        scoped_ids = {pm.id for pm in plan.moments} if source_ids else None

        # Existing week rows are only READ here; nothing is superseded until the ranking
        # has succeeded, so a failed or waiting ranking leaves the week untouched.
        existing = (
            (
                await session.execute(
                    select(TopicCandidate).where(
                        TopicCandidate.workspace_id == ws, TopicCandidate.week_start == start
                    )
                )
            )
            .scalars()
            .all()
        )
        # Refreshing a week must not discard a length the creator already chose.
        protected = {
            row.id: row for row in existing
            if owner_editorial and row.status == "proposed" and assignment(row)
        }
        kept_sets = {
            frozenset(str(i) for i in row.moment_ids)
            for row in existing
            if (row.status in USED_STATUSES or row.id in protected) and row.moment_ids
        }

        # Ideas from OTHER weeks that are still on his list. Same-week repeats are
        # already handled above (same evidence) and by the supersede pass below (the
        # week is re-proposed whole); what nothing caught was a lesson raised again
        # by a neighbouring week's evidence.
        on_the_list = (
            (
                await session.execute(
                    select(TopicCandidate)
                    .where(
                        TopicCandidate.workspace_id == ws,
                        # A run that only adds has no supersede pass behind it,
                        # so this week's own list is checked too.
                        true() if adds_only else TopicCandidate.week_start != start,
                        TopicCandidate.status.in_(LIVE_STATUSES),
                        # A filmed talk with an agent is a video's name, not an idea.
                        TopicCandidate.origin != ORIGIN_AGENT_TALK,
                    )
                    .order_by(TopicCandidate.week_start.desc())
                    .limit(ON_THE_LIST_LIMIT)
                )
            )
            .scalars()
            .all()
        )

        if protected and not adds_only:
            on_the_list = [*protected.values(), *on_the_list]
        deduped = []
        for cand in accepted:
            if frozenset(cand["moment_ids"]) in kept_sets:
                dup = _reject(
                    cand,
                    cand["moment_ids"],
                    "unspecified",
                    "already_selected",
                    "the same evidence is already selected this week",
                )
                dup["job_id"] = cand.get("job_id")
                rejected.append(dup)
            else:
                deduped.append(cand)

        if profile is not None:
            # A profiled week is filled lane by lane in code (best of each lane up
            # to its target, then the best remaining). The owner's global ranking
            # job is not used: its prompt is written for his coaching audience.
            coverage["rank"] = {
                "stage": "rank",
                "status": "lane_mix",
                "detail": "filled by lane: "
                + ", ".join(f"{lane.key} {lane.target}" for lane in profile.lanes),
            }
            final, below = lane_profile.fill_lane_mix(deduped, profile, max_candidates)
            for extra in below:
                cut = _reject(
                    extra,
                    extra["moment_ids"],
                    "unspecified",
                    "below_cut",
                    f"the week's {max_candidates} slots went to stronger ideas in each lane",
                )
                cut["job_id"] = extra.get("job_id")
                rejected.append(cut)
        elif len(specs) > 1 and len(deduped) > 1:
            finalists_pool, capped = cap_per_shard(deduped, max_candidates)
            rejected.extend(capped)
            rank_ok, final, rank_rejected = await _global_rank(
                session,
                ws,
                run_id,
                start,
                max_candidates,
                len(specs),
                finalists_pool,
                stored_rank_job,
                result,
                coverage,
                activity,
                [{"title": r.title, "lesson": r.lesson} for r in on_the_list],
            )
            if not rank_ok:
                return result
            if news_rules.owner_policy(ws) and not adds_only:
                final, rank_rejected, build_lane = keep_build_lane(
                    final,
                    rank_rejected,
                    finalists_pool,
                    max_candidates,
                    is_repeat=lambda c: find_duplicate(c, on_the_list) is not None,
                )
                coverage["rank"]["build_lane"] = build_lane
                if build_lane["kept"]:
                    activity(
                        f"Kept {build_lane['kept']} build idea(s) the ranking left out, so "
                        f"the week holds up to {OWNER_BUILD_SLOTS} ideas from his builds"
                    )
                final, rank_rejected, news_lane = keep_news_lane(
                    final,
                    rank_rejected,
                    finalists_pool,
                    max_candidates,
                    is_repeat=lambda c: find_duplicate(c, on_the_list) is not None,
                )
                coverage["rank"]["news_lane"] = news_lane
                if news_lane["kept"]:
                    activity(
                        f"Kept {news_lane['kept']} news idea(s) the ranking left out, so "
                        f"the week holds up to {OWNER_NEWS_SLOTS} AI news idea"
                    )
            rejected.extend(rank_rejected)
        else:
            coverage["rank"] = {
                "stage": "rank",
                "status": "skipped",
                "detail": "one shard judged the whole pool"
                if len(specs) <= 1
                else f"{len(deduped)} finalist(s): nothing to rank across shards",
            }
            deduped.sort(key=lambda c: c["rank_score"], reverse=True)
            for extra in deduped[max_candidates:]:
                cut = _reject(
                    extra,
                    extra["moment_ids"],
                    "unspecified",
                    "below_cut",
                    f"ranked below the top {max_candidates}",
                )
                cut["job_id"] = extra.get("job_id")
                rejected.append(cut)
            final = deduped[:max_candidates]

        # The ranker is told what is already on the list, but it is a model and the
        # list is what he reads. This is the net under that: a repeat is recorded
        # with the idea it repeats, never dropped without a word.
        kept: list[dict[str, Any]] = []
        for cand in final:
            hit = find_duplicate(cand, on_the_list)
            if hit is None:
                kept.append(cand)
                continue
            row, score = hit
            dup = _reject(
                cand,
                cand["moment_ids"],
                "unspecified",
                "duplicate_existing",
                score.reason(row.title),
            )
            dup["job_id"] = cand.get("job_id")
            rejected.append(dup)
        if len(kept) != len(final):
            activity(
                f"{len(final) - len(kept)} of {len(final)} ideas already on the list; "
                f"proposing {len(kept)}"
            )
        final = kept

        # The word check cannot see a rewording (T-27672: the 18 Oct lead video came
        # back on 30 Nov in new words). One model question against everything he
        # has filmed, before anything is saved.
        filmed_ok, final, filmed_rejected = await _filmed_check(
            session, ws, run_id, final, result, coverage, activity
        )
        if not filmed_ok:
            return result
        rejected.extend(filmed_rejected)

        # Third lane: the floor, the margin and the ceiling, applied to the week's
        # set as a whole because they are about the week, not about one idea. With
        # no news in the set this is a no-op and `final` is returned untouched.
        # A profiled workspace's trend lane is a lane of its own with a weekly target;
        # the owner's one-news-idea ceiling does not apply to it.
        if profile is None and any(c.get("news") for c in final):
            # The daily news step adds to a week that may already hold a news
            # idea. Those count, so the ceiling is a week's ceiling, not a run's.
            already = (
                sum(
                    1
                    for row in existing
                    if row.news_item_id is not None and row.status in LIVE_STATUSES
                )
                if week_news_counts
                else 0
            )
            decision = news_rules.apply_slot_rules(
                final,
                is_news=lambda c: bool(c.get("news")),
                score_of=lambda c: float(c.get("rank_score") or 0.0),
                story_weight_of=lambda c: (c.get("news") or {}).get("story_weight", "small"),
                already=already,
                owner_workspace=ws,
            )
            for cand, code, reason in decision.rejected:
                out = _reject(cand, cand["moment_ids"], "unspecified", code, reason)
                out["job_id"] = cand.get("job_id")
                # Keep the evidence visible on the card, but never as reserve: a
                # news idea must not resurface weeks later through "more ideas".
                out["citations_private"] = cand.get("citations_private") or []
                rejected.append(out)
            if decision.rejected:
                activity(
                    f"{len(decision.rejected)} news idea(s) held back by the weekly "
                    f"news rules; proposing {len(decision.kept)}"
                )
            final = decision.kept

        # supersede proposed + prior selector rejections; never touch
        # selected/recorded/published/editor-rejected/calibration rows.
        # A run scoped to some sources (a spoken idea, a research run) ADDS ideas:
        # it may only replace rows drawn from its own moments, never the rest of
        # the week he has not looked at yet.
        for row in existing:
            if row.id in protected or not _supersedable(row, scoped_ids, adds_only):
                continue
            # He added it past the gates himself; a new run does not get to undo that.
            if row.origin == ORIGIN_OWNER_OVERRIDE:
                continue
            if row.status == "proposed" or (
                row.origin == ORIGIN_SELECTOR_REJECTED and row.status == "rejected"
            ):
                row.status = "withdrawn"
                row.editor_notes = (
                    (row.editor_notes + "\n") if row.editor_notes else ""
                ) + f"superseded by selection run {run_id}"
                result.superseded += 1

        now = _now()
        rows: list[TopicCandidate] = []
        for rank, cand in enumerate(final, start=1):
            gates = dict(cand["gates"])
            if news_rules.owner_policy(ws) and cand.get("news"):
                gates["_news_category"] = cand["news"].get("news_category", "other")
                gates["_news_recovery"] = {
                    "state": "qualified", "policy": news_rules.OWNER_POLICY_VERSION,
                }
            row = TopicCandidate(
                workspace_id=ws,
                week_start=start,
                selection_run_id=run_id,
                moment_ids=cand["moment_ids"],
                title=cand["title"],
                lesson=cand["lesson"],
                audience=cand["audience"],
                reasons_to_care=cand["reasons_to_care"],
                public_angle=cand["public_angle"],
                public_safety_notes=cand["public_safety_notes"],
                gates=gates,
                rank=rank,
                rank_score=cand["rank_score"],
                freshness_role=cand["freshness_role"],
                citations_private=cand["citations_private"],
                status="proposed",
                prompt_version=PROMPT_VERSION,
                job_id=cand.get("job_id"),
                origin=ORIGIN_SELECTOR,
                created_at=now,
                updated_at=now,
                # Third lane: present means news-led, which is what the recorder's
                # Timely badge reads and what the expiry sweep acts on.
                news_item_id=_coerce_news_id(cand.get("news")),
                expires_at=(cand.get("news") or {}).get("expires_at"),
            )
            session.add(row)
            rows.append(row)
        for rej in rejected:
            gates = rej.get("gates") or {}
            gates = dict(gates) if isinstance(gates, dict) else {}
            gates["_rejection"] = {
                "gate": rej["gate"],
                "code": rej["code"],
                "reason": rej["reason"],
            }
            reserve = rej["code"] in RESERVE_CODES and bool(rej.get("citations_private"))
            cited_news = [
                pool_by_id[value] for value in rej["moment_ids"]
                if value in pool_by_id
                and pool_by_id[value].source.source_kind == news_rules.NEWS_KIND
            ]
            retained_news = news_rules.owner_policy(ws) and bool(cited_news)
            news = _news_fields(cited_news) if retained_news else None
            if retained_news:
                from tce.models.news import NewsItem
                from tce.news.discovery import selection_fingerprint

                citations = [
                    _citation(pool_by_id[value]) for value in rej["moment_ids"]
                    if value in pool_by_id
                ]
                # Raw model rejections may cite only the announcement. Keep its
                # stored anchors too, without pretending they passed a gate.
                pm = cited_news[0]
                for value in (pm.moment.news_ref or {}).get("anchor_moment_ids") or []:
                    if value in pool_by_id and value not in rej["moment_ids"]:
                        citations.append(_citation(pool_by_id[value]))
                rej["citations_private"] = citations
                code = rej["code"]
                state = (
                    "waiting_for_slot" if code in RESERVE_CODES | {"news_ceiling", "news_margin"}
                    else "waiting_for_evidence" if code in {"news_floor", "news_needs_anchor"}
                    or rej["gate"] == "connects_to_ziv_work"
                    else "needs_angle" if rej["gate"] == "concrete_supported_substance"
                    and code not in {"invented_outcome", "invalid_citation"}
                    else "hard_reject"
                )
                gates["_news_recovery"] = {
                    "state": state, "policy": news_rules.OWNER_POLICY_VERSION,
                    "fingerprint": await selection_fingerprint(session, ws, pm.source, pm.moment),
                }
                item_id = _coerce_news_id(news)
                item = await session.get(NewsItem, item_id) if item_id else None
                if item is not None and item.workspace_id == ws:
                    gates["_news_recovery"]["retry_nonce"] = (
                        item.editorial_meta or {}
                    ).get("retry_nonce")
                gates["_news_category"] = (news or {}).get("news_category", "other")
            # A news candidate that lost its week must never be promotable by
            # "more ideas": it would come back weeks later as a fresh card about
            # something that already happened. Belt and braces with _pick_reserve,
            # which keeps news moments out of the pool in the first place.
            if reserve and news_rules.is_news_led(rej.get("citations_private") or []):
                reserve = False
            gates["_reserve"] = reserve
            # Preserve the creator's length if a rejected idea is added anyway.
            # Ignore private metadata supplied in a raw model rejection.
            if len(lengths) == 1:
                gates[FORMAT_KEY] = lengths[0]
            elif not reserve or gates.get(FORMAT_KEY) not in lengths:
                gates.pop(FORMAT_KEY, None)
            session.add(
                TopicCandidate(
                    workspace_id=ws,
                    week_start=start,
                    selection_run_id=run_id,
                    moment_ids=rej["moment_ids"],
                    title=rej["title"] or f"Rejected: {rej['code']}",
                    lesson=rej["lesson"],
                    audience=rej["audience"],
                    reasons_to_care=rej.get("reasons_to_care") or [],
                    public_angle=rej["public_angle"],
                    public_safety_notes=None,
                    gates=gates,
                    rank_score=rej.get("rank_score") if reserve or retained_news else None,
                    freshness_role="news" if retained_news else "evergreen",
                    citations_private=rej.get("citations_private") or []
                    if reserve or retained_news else [],
                    news_item_id=_coerce_news_id(news),
                    expires_at=(news or {}).get("expires_at"),
                    status="rejected",
                    editor_notes=rej["reason"],
                    prompt_version=PROMPT_VERSION,
                    job_id=rej.get("job_id"),
                    origin=ORIGIN_SELECTOR_REJECTED,
                    created_at=now,
                    updated_at=now,
                )
            )
        await session.commit()
        activity(f"Selection saved: {len(rows)} candidates, {len(rejected)} rejections")

        result.candidates = [candidate_to_json(r) for r in rows]
        result.rejected = [
            {k: rej[k] for k in ("moment_ids", "gate", "code", "reason", "title")}
            for rej in rejected
        ]
        return result
