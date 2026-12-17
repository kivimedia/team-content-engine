"""New ideas from a call: an idea he says out loud, or a research run he starts.

Neither path writes a TopicCandidate. Each one only records EVIDENCE - his own
spoken words, or a published announcement after the usual match and appraisal -
and then runs the selector scoped to that evidence, in its adds-only mode. So the
four gates, the anchor rule, the no-invented-outcome check and the duplicate check
decide exactly as they do for a call or a commit, and nothing already on his week
is withdrawn. `tests/unit/test_no_ungated_topic_source.py` holds that line.

Progress lives in `editorial.status` (in memory, like a packet): a restart loses
the progress line, never the evidence, and the next weekly selection sees it.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.orm import load_only

from tce.db.workspace_filter import workspace_language
from tce.editorial import status as job_status
from tce.editorial.common import current_week_start, open_session
from tce.editorial.lane_profile import PILLAR_KINDS
from tce.models.editorial import EvidenceMoment, EvidenceSource, TopicCandidate

logger = structlog.get_logger()

SPOKEN_KIND = "spoken_idea"
KIND_SPOKEN = "spoken_idea"
KIND_RESEARCH = "idea_research"
MAX_RESEARCH_URLS = 6
MAX_RESEARCH_IDEAS = 3
SEED_DAYS = 21
# T-27536 (Ziv, 5-Dec): "I need it to be 180 days." The furthest a hunt in his calls or
# commits looks back. Past it the spoken result says so; it never trims quietly.
MAX_DAYS = 180
BUILD_MAX_DAYS = 300
# How many of his calls or commit groups one hunt reads. He logs about 70 commit
# groups a day, so these are spread across the whole window he asked for, never
# just the newest (which was about one day of commits).
MAX_SOURCES_READ = 60

# 27-Sep: "research new topics, decide how many, choose a specific type of videos".
# A topic's type (its lane) is a fact of its evidence, so each type is found where
# that evidence lives: news on the web, coaching in his calls, build in his commits.
OWNER_KINDS = ("any", "news", "coaching", "build")
# 5-Oct: a lane workspace (Matan) asks by lane. Trend reactions are found on the
# web like news; clips and seeds are his curated, evergreen evidence.
# 23-Oct: the sales_coach workspace (Connie) asks by her lanes the same way: news on
# the web, her published teaching pages and her practice-room prompts as evergreen.
# 28-Oct: the fire_performer workspace (Brant) the same way: records and stunts in the
# news, fire history pages and his own story prompts as evergreen.
# 03-Nov: the florist_coach workspace (Tim) the same way: other small businesses' sales
# ideas in the news, lessons from his courses and his coaching-room prompts as evergreen.
# 05-Nov: the clown_poet workspace (Chris) the same way: creativity and play in the news,
# his parent-and-artist prompts and typewriter and poem pages as evergreen.
# 06-Nov: the wedding_coach demo workspace (a fictional creator) the same way.
# 17-Dec: the two family_home workspaces: the prompts of each one's three approved pillars.
# 17-Dec: the reset_coach workspace (Elad) like Chris's: food and drink in the news, food
# and nutrition pages and his consistency prompts as evergreen.
LANE_KINDS = ("trend_reaction", "magic_clip", "behind_scenes",
              "in_the_wild", "from_teaching", "practice_room",
              "taming_fire", "sacred_flame", "keeper_of_flame",
              "smart_ideas", "from_my_courses", "coaching_room",
              "parent_artist", "creative_life", "typewriter_poetry",
              "dance_floor_stories", "wedding_news", "party_craft",
              "family_decision", "why_israel_now", "family_questions",
              "buying_steps", "homes_they_love", "after_the_keys",
              "tasty_enough", "hidden_calories", "consistency")
# 17-Dec: a workspace whose lanes are all pillars has no news lane and no web search, so
# "any" (and "news") reads the prompts of every pillar it has.
ALL_PILLARS = "all_pillars"
KINDS = (*OWNER_KINDS, *LANE_KINDS, ALL_PILLARS)
KIND_LABEL = {"any": "", "news": "news", "coaching": "coaching", "build": "build",
              "trend_reaction": "trend", "magic_clip": "clip", "behind_scenes": "story",
              "in_the_wild": "negotiation", "from_teaching": "teaching",
              "practice_room": "practice", "taming_fire": "record",
              "sacred_flame": "fire history", "keeper_of_flame": "story",
              "smart_ideas": "smart idea", "from_my_courses": "course",
              "coaching_room": "coaching", "parent_artist": "parent and artist",
              "creative_life": "creative life", "typewriter_poetry": "typewriter poetry",
              "dance_floor_stories": "dance floor", "wedding_news": "wedding news",
              "party_craft": "party craft", "family_decision": "family decision",
              "why_israel_now": "why Israel now", "family_questions": "family questions",
              "buying_steps": "buying steps", "homes_they_love": "homes they love",
              "after_the_keys": "after the keys", "tasty_enough": "plate",
              "hidden_calories": "hidden calories", "consistency": "consistency",
              ALL_PILLARS: ""}
KIND_SOURCES = {"coaching": ("fathom_meeting",), "build": ("github_commit_group",),
                "magic_clip": ("curated_clip",), "behind_scenes": ("story_seed",),
                "from_teaching": ("curated_clip",), "practice_room": ("story_seed",),
                "sacred_flame": ("curated_clip",), "keeper_of_flame": ("story_seed",),
                "from_my_courses": ("curated_clip",), "coaching_room": ("story_seed",),
                "parent_artist": ("story_seed",), "typewriter_poetry": ("curated_clip",),
                "dance_floor_stories": ("story_seed",), "party_craft": ("curated_clip",),
                "family_decision": ("pillar_one",), "why_israel_now": ("pillar_two",),
                "family_questions": ("pillar_three",), "buying_steps": ("pillar_one",),
                "homes_they_love": ("pillar_two",), "after_the_keys": ("pillar_three",),
                "tasty_enough": ("curated_clip",), "consistency": ("story_seed",),
                ALL_PILLARS: PILLAR_KINDS}
KIND_WHERE = {"coaching": "calls", "build": "commits", "magic_clip": "clips",
              "behind_scenes": "story seeds", "from_teaching": "teaching pages",
              "practice_room": "practice prompts", "sacred_flame": "fire history pages",
              "keeper_of_flame": "story prompts", "from_my_courses": "course lessons",
              "coaching_room": "coaching prompts", "parent_artist": "parent and artist prompts",
              "typewriter_poetry": "typewriter and poem pages",
              "dance_floor_stories": "dance floor prompts", "party_craft": "party craft pages",
              "tasty_enough": "food and nutrition pages", "consistency": "consistency prompts",
              **dict.fromkeys(("family_decision", "why_israel_now", "family_questions",
                               "buying_steps", "homes_they_love", "after_the_keys",
                               ALL_PILLARS), "pillar prompts")}
EVERGREEN_KINDS = ("magic_clip", "behind_scenes", "from_teaching", "practice_room",
                   "sacred_flame", "keeper_of_flame", "from_my_courses", "coaching_room",
                   "parent_artist", "typewriter_poetry", "dance_floor_stories", "party_craft",
                   "family_decision", "why_israel_now", "family_questions",
                   "buying_steps", "homes_they_love", "after_the_keys", "tasty_enough",
                   "consistency", ALL_PILLARS)
# A lane workspace's "news" is its news lane.
NEWS_LANES = ("trend_reaction", "in_the_wild", "taming_fire", "smart_ideas", "creative_life",
              "wedding_news", "hidden_calories")


def kinds_for(ws: uuid.UUID | str | None) -> tuple[str, ...]:
    """The research types this workspace may ask for: owners keep their four."""
    from tce.editorial.lane_profile import profile_for

    profile = profile_for(ws)
    if profile is None:
        return OWNER_KINDS
    kinds = ("any", *[k for k in LANE_KINDS if k in profile.lane_keys])
    return kinds if profile.has_news_lane else (*kinds, ALL_PILLARS)


def resolve_kind(ws: uuid.UUID | str | None, kind: str) -> str:
    """A lane workspace's \"news\" is its news lane; owners' kinds pass through.

    With no news lane there is nothing to look for on the web: "any" and "news" read the
    prompts of every pillar.
    """
    if kind in ("any", "news") and ALL_PILLARS in kinds_for(ws):
        return ALL_PILLARS
    if kind == "news":
        lane = next((k for k in NEWS_LANES if k in kinds_for(ws)), None)
        if lane is not None:
            return lane
    return kind


MAX_IDEAS_ASKED = 10


def pages_for(count: int) -> int:
    """How many pages a web search reads for the number of ideas he asked for."""
    return max(MAX_RESEARCH_URLS, min(20, 2 * int(count) + 2))


def _topics_word(n: int, kind: str) -> str:
    label = KIND_LABEL.get(kind, "")
    return f"{n} new {label + ' ' if label else ''}topic{'s' if n != 1 else ''}"


async def _tell_his_phone(sm: Any, ws: uuid.UUID, run_id: uuid.UUID, ideas: list[dict], kind: str) -> None:
    """Closed the app? The topics are on his list, and his phone is told once."""
    if not ideas:
        return
    from tce.editorial import notify

    try:
        async with open_session(sm) as db:
            event = await notify.record_event(db, ws, {
                "kind": "new_topics",
                "dedupe_key": f"new_topics:{run_id}",
                "title": _topics_word(len(ideas), kind).capitalize(),
                "body": "; ".join(str(i.get("title") or "") for i in ideas)[:300],
                "path": "/topics",
            })
            if event is not None:
                await notify.deliver(db, ws, event)
            await db.commit()
    except Exception:  # a failed buzz never loses the topics themselves
        logger.warning("idea_lane.notify_failed", exc_info=True)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


# ---------------------------------------------------------------------------
# An idea he said
# ---------------------------------------------------------------------------


async def record_spoken_idea(
    session: Any,
    ws: uuid.UUID,
    *,
    run_id: uuid.UUID,
    said: str,
    idea: str,
    angle: str | None = None,
    by: str = "voice",
    call_id: str | None = None,
    video_format: str | None = None,
    now: datetime | None = None,
) -> tuple[EvidenceSource, EvidenceMoment]:
    """His words, kept verbatim, as one evidence source with one moment.

    Written by a person like a standing fact, so the extractor never reads it
    (it is not in EXTRACTABLE_KINDS), and quoted, because it is exactly what he
    said.
    """
    now = now or _now()
    said = str(said or "").strip()[:4000]
    idea = _clean(idea, 2000)
    angle = _clean(angle, 2000) or None
    if not said or not idea:
        raise ValueError("an idea needs his words and a one-line summary")
    digest = hashlib.sha256(f"{said}\n{idea}\n{angle or ''}".encode()).hexdigest()
    source = EvidenceSource(
        id=uuid.uuid4(),
        workspace_id=ws,
        source_kind=SPOKEN_KIND,
        external_id=str(run_id),
        title=idea[:500],
        occurred_at=now,
        fetched_at=now,
        version_hash=digest,
        revision=1,
        fetch_status="ok",
        payload_private={"said": said, "idea": idea, "angle": angle, "call_id": call_id},
        meta={"origin": "voice_idea", "run_id": str(run_id), "by": by, "call_id": call_id,
              **({"video_format": video_format} if video_format else {})},
    )
    session.add(source)
    await session.flush()
    moment = EvidenceMoment(
        id=uuid.uuid4(),
        workspace_id=ws,
        source_id=source.id,
        source_version_hash=digest,
        excerpt_private=said,
        context_private=angle,
        lesson_summary=idea,
        claim_type="quoted",
        speaker="Ziv",
        speaker_confidence="high",
        # A Hebrew workspace's spoken idea is Hebrew; every other one stays "en".
        language=workspace_language(ws),
        sensitivity_flags=[],
        status="active",
    )
    session.add(moment)
    await session.flush()
    return source, moment


def _rejection_said(rej: dict[str, Any]) -> str:
    gate = str(rej.get("gate") or "").replace("_", " ")
    reason = _clean(rej.get("reason"), 300)
    if rej.get("code") == "duplicate_existing":
        return f"It is already on your list: {reason}"
    if gate and gate != "unspecified":
        return f"It did not pass the {gate} check: {reason}"
    return reason


async def _mark_origin(sm: Any, ws: uuid.UUID, ids: list[str], note: str) -> None:
    if not ids:
        return
    async with open_session(sm) as db:
        rows = (
            await db.execute(
                select(TopicCandidate).where(
                    TopicCandidate.workspace_id == ws,
                    TopicCandidate.id.in_([uuid.UUID(i) for i in ids]),
                )
            )
        ).scalars().all()
        for row in rows:
            row.editor_notes = ((row.editor_notes + "\n") if row.editor_notes else "") + note
        await db.commit()


async def run_spoken_idea(
    sm: Any,
    ws: uuid.UUID,
    run_id: uuid.UUID,
    source_id: uuid.UUID,
    *,
    write_script: bool,
    video_format: str | None = None,
    by: str = "voice",
) -> None:
    """Gate the idea, and on a pass start its script. Never raises."""
    from tce.editorial.selector import select_candidates

    key = str(run_id)

    def on_activity(msg: str, **kw: Any) -> None:
        job_status.update(ws, KIND_SPOKEN, key, current_activity=msg, job_id=kw.get("job_id"))

    try:
        result = await select_candidates(
            sm,
            ws,
            current_week_start(),
            max_candidates=1,
            selection_run_id=run_id,
            on_activity=on_activity,
            source_ids=[source_id],
            adds_only=True,
            **({"video_formats": [video_format]} if video_format else {}),
        )
    except Exception as exc:
        logger.exception("idea_lane.spoken_failed", run_id=key)
        job_status.update(
            ws, KIND_SPOKEN, key, state="failed", finished_at=_now().isoformat(),
            current_activity="The check stopped with an error", detail=type(exc).__name__,
            said=f"The check stopped with an error ({type(exc).__name__}). Your words are kept.",
        )
        return

    if result.status == "waiting_capacity":
        job_status.update(
            ws, KIND_SPOKEN, key, state="waiting", detail=result.detail,
            said="is waiting for the writing computer to be free; your words are kept and "
            "it carries on by itself",
        )
        return
    if result.status not in ("complete", "no_evidence"):
        job_status.update(
            ws, KIND_SPOKEN, key, state="failed", finished_at=_now().isoformat(),
            detail=result.detail, said=f"could not be checked: {result.detail or result.status}",
        )
        return

    if not result.candidates:
        why = _rejection_said(result.rejected[0]) if result.rejected else "No idea came out of it."
        job_status.update(
            ws, KIND_SPOKEN, key, state="done", finished_at=_now().isoformat(),
            result={"saved": False, "rejected": result.rejected},
            said=f"was not saved. {why}",
        )
        return

    cand = result.candidates[0]
    cid = cand["id"]
    origin = {"workspace": "Your idea", "voice": "Your idea, said on a call"}.get(by, "Your idea, typed in Topics")
    await _mark_origin(sm, ws, [cid], origin)
    script_started = False
    if write_script:
        script_started = await _start_script(sm, ws, uuid.UUID(cid), by=by)
    job_status.update(
        ws, KIND_SPOKEN, key, state="done", finished_at=_now().isoformat(),
        result={
            "saved": True, "candidate_id": cid, "title": cand.get("title"),
            "script_started": script_started, "gates": cand.get("gates"),
            **({"video_format": cand["video_format"]} if cand.get("video_format") else {}),
        },
        said=(
            f'is saved as "{cand.get("title")}"'
            + (f' for a {cand["video_format"]} video' if cand.get("video_format") else "")
            + ("; its script is being written now" if script_started else "")
        ),
    )


async def _start_script(sm: Any, ws: uuid.UUID, cid: uuid.UUID, *, by: str) -> bool:
    """Start the script the way the Write script button does, in the background."""
    import asyncio

    from tce.api.routers.editorial import _run_packet

    if job_status.is_running(ws, "packet", str(cid)):
        return True
    job_status.start(ws, "packet", str(cid), "Queued packet", candidate_id=str(cid))
    task = asyncio.create_task(_run_packet(sm, ws, cid, None))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return True


_BACKGROUND: set[Any] = set()


# ---------------------------------------------------------------------------
# A research run he started
# ---------------------------------------------------------------------------


SEED_QUERIES = 3
SEED_QUERY = "{term} new feature"


async def seed_queries(session: Any, ws: uuid.UUID, now: datetime | None = None) -> list[str]:
    """"Surprise me": news searches about the tools his recent work runs on.

    Never a feed and never a fixed list of sites. The lane only keeps an outside
    change that lands on one of his anchors, so the searches name his vendors:
    first the ones his own calls and commits of the last three weeks mention,
    then the rest of his vendors, rotated by day so hunts do not repeat.

    15-Oct (T-fa0f): the seeds used to be his raw lesson sentences ("Ziv turned
    down a finished piece..."). Three hunts got nine how-to blogs and all nine
    were rejected, and his private lessons went out as search text. Now nothing
    of his calls leaves the box: a search is a vendor name and two words.
    """
    from tce.models.news import NewsAnchor
    from tce.news.anchors import normalize

    now = now or _now()
    rows = (
        await session.execute(
            select(EvidenceMoment.lesson_summary, EvidenceMoment.excerpt_private)
            .join(EvidenceSource, EvidenceSource.id == EvidenceMoment.source_id)
            .where(
                EvidenceMoment.workspace_id == ws,
                EvidenceMoment.status == "active",
                EvidenceSource.source_kind.in_(("fathom_meeting", "github_commit_group")),
                EvidenceSource.occurred_at >= now - timedelta(days=SEED_DAYS),
            )
            .order_by(EvidenceSource.occurred_at.desc())
            .limit(30)
        )
    ).all()
    if not rows:
        # No recent work of his: the caller falls back to the lane profile's seeds.
        return []
    vendors = (
        await session.execute(
            select(NewsAnchor.term)
            .where(
                NewsAnchor.workspace_id == ws,
                NewsAnchor.kind == "vendor",
                NewsAnchor.active.is_(True),
            )
            .order_by(NewsAnchor.weight.desc(), NewsAnchor.normalized_term)
        )
    ).scalars().all()
    said = " " + normalize(" ".join(f"{a or ''} {b or ''}" for a, b in rows)) + " "
    mentioned = [v for v in vendors if f" {normalize(v)} " in said]
    rest = [v for v in vendors if v not in mentioned]
    if rest:
        turn = now.toordinal() % len(rest)
        rest = rest[turn:] + rest[:turn]
    picked = (mentioned + rest)[:SEED_QUERIES]
    return [SEED_QUERY.format(term=_clean(v, 80)) for v in picked]


async def run_idea_research(
    sm: Any,
    ws: uuid.UUID,
    run_id: uuid.UUID,
    *,
    topic: str | None,
    count: int = MAX_RESEARCH_IDEAS,
    kind: str = "any",
    days: int = SEED_DAYS,
    video_formats: list[str] | None = None,
    search: Any = None,
    fetch_text: Any = None,
    complete: Any = None,
) -> None:
    """Find new ideas of the kind he asked for, as many as he asked. Never raises."""
    key = str(run_id)
    count = max(1, min(MAX_IDEAS_ASKED, int(count or MAX_RESEARCH_IDEAS)))
    kind = resolve_kind(ws, kind)
    kind = kind if kind in KINDS else "any"
    if kind in (*LANE_KINDS, ALL_PILLARS) and kind not in kinds_for(ws):
        kind = "any"
    # 27-Sep: "five ideas from the last two weeks of Fathom" - his window, not ours.
    days, cut = _window(days, kind)
    try:
        if kind in KIND_SOURCES:
            await _run_from_his_work(sm, ws, run_id, topic=topic, count=count, kind=kind, days=days,
                                     cut=cut, video_formats=video_formats)
        else:
            await _run_idea_research(
                sm, ws, run_id, topic=topic, search=search, fetch_text=fetch_text,
                complete=complete, count=count, kind=kind, video_formats=video_formats,
            )
    except Exception as exc:
        logger.exception("idea_lane.research_failed", run_id=key)
        job_status.update(
            ws, KIND_RESEARCH, key, state="failed", finished_at=_now().isoformat(),
            detail=type(exc).__name__,
            said=f"stopped with an error ({type(exc).__name__}). Nothing on your list changed.",
        )


def _window(days: Any, kind: str) -> tuple[int, str]:
    """Bound the search by its source and disclose when the request was clipped."""
    limit = BUILD_MAX_DAYS if kind == "build" else MAX_DAYS
    asked = max(1, int(days or SEED_DAYS))
    if asked <= limit:
        return asked, ""
    return limit, f" ({limit} days is the furthest it looks back, so not the {asked} you asked for)"


def _when():
    """When the call or commit happened; when it was recorded only if that is unknown."""
    return func.coalesce(EvidenceSource.occurred_at, EvidenceSource.created_at)


def _spread(rows: list[tuple[uuid.UUID, datetime]], cap: int, since: datetime,
            until: datetime) -> list[uuid.UUID]:
    """At most `cap` ids, newest first, spread evenly over [since, until].

    `rows` is newest first. The window is cut into `cap` equal slices and each slice
    gives its newest row, so a busy last week cannot crowd out the months before it.
    Slices with nothing in them leave room that is filled evenly from the rest.
    """
    if len(rows) <= cap:
        return [r[0] for r in rows]
    span = max((until - since).total_seconds(), 1.0)
    taken: dict[int, int] = {}
    for i, (_id, when) in enumerate(rows):
        age = (until - when).total_seconds() if when is not None else span
        slot = min(cap - 1, max(0, int(age / span * cap)))
        taken.setdefault(slot, i)
    picked = set(taken.values())
    rest = [i for i in range(len(rows)) if i not in picked]
    need = cap - len(picked)
    if need > 0 and rest:
        step = len(rest) / need
        picked.update(rest[int(k * step)] for k in range(need))
    return [rows[i][0] for i in sorted(picked)]


async def _build_sample(
    db, ws: uuid.UUID, topic: str | None, since: datetime, until: datetime
) -> tuple[list[uuid.UUID], int, int]:
    """Sample current, usable commit groups across projects and the requested dates."""
    from tce.editorial import news_rules
    from tce.editorial.selector import source_is_excluded

    when = _when()
    moment = select(EvidenceMoment.id).where(
        EvidenceMoment.workspace_id == ws,
        EvidenceMoment.source_id == EvidenceSource.id,
        EvidenceMoment.status == "active",
        or_(
            EvidenceMoment.source_version_hash == EvidenceSource.version_hash,
            EvidenceMoment.source_version_hash == "",
            EvidenceMoment.source_version_hash.is_(None),
        ),
    )
    if news_rules.owner_policy(ws):
        # Commit extraction validates every reference before storing the moment.
        # Proposals and unpinned summaries cannot produce a demonstrated code idea.
        ref = EvidenceMoment.code_refs[0]
        moment = moment.where(
            EvidenceMoment.claim_type.in_(("demonstrated", "measured")),
            ref["path"].as_string() != "", ref["repo"].as_string() != "",
            func.length(ref["sha"].as_string()).in_((40, 64)),
        )
    if topic:
        term = _clean(topic, 80)
        moment = moment.where(or_(
            EvidenceSource.title.icontains(term, autoescape=True),
            EvidenceSource.meta["repo"].as_string().icontains(term, autoescape=True),
            EvidenceMoment.lesson_summary.icontains(term, autoescape=True),
        ))
    query = (
        select(EvidenceSource, when)
        .options(load_only(EvidenceSource.meta, EvidenceSource.fetch_status, EvidenceSource.external_id))
        .where(EvidenceSource.workspace_id == ws, EvidenceSource.source_kind == "github_commit_group",
               when.between(since, until), moment.exists())
        .order_by(when.desc(), EvidenceSource.id)
    )
    by_repo: dict[str, list[tuple[uuid.UUID, datetime]]] = {}
    for source, date in (await db.execute(query)).all():
        if source_is_excluded(source):
            continue
        repo = (source.meta or {}).get("repo")
        if not repo and "@" in source.external_id:
            repo = source.external_id.partition("@")[0]
        by_repo.setdefault(str(repo or "").casefold(), []).append((source.id, date))

    # Allocate one slot per repository before giving any a second. If there are more
    # projects than slots, spread their latest activity across the requested dates.
    heads = [rows[0] for rows in by_repo.values()]
    heads_in_sample = set(_spread(heads, MAX_SOURCES_READ, since, until))
    projects = [repo for repo, rows in by_repo.items() if rows[0][0] in heads_in_sample]
    slots = dict.fromkeys(projects, 0)
    free = MAX_SOURCES_READ
    while free and any(slots[repo] < len(by_repo[repo]) for repo in projects):
        for repo in projects:
            if free and slots[repo] < len(by_repo[repo]):
                slots[repo] += 1
                free -= 1
    ids = [ident for repo in projects
           for ident in _spread(by_repo[repo], slots[repo], since, until)]
    return ids, sum(map(len, by_repo.values())), sum(bool(repo) for repo in projects)


def _idea_summary(candidate: dict[str, Any]) -> dict[str, Any]:
    idea = {"candidate_id": candidate["id"], "title": candidate.get("title")}
    if candidate.get("video_format"):
        idea["video_format"] = candidate["video_format"]
    return idea


def _read_ideas(ideas: list[dict[str, Any]]) -> str:
    return "; ".join(f'"{i["title"]}"' + (f' ({i["video_format"]})' if i.get("video_format") else "")
                     for i in ideas)


async def _run_from_his_work(
    sm: Any, ws: uuid.UUID, run_id: uuid.UUID, *, topic: str | None, count: int, kind: str,
    days: int = SEED_DAYS, cut: str = "", video_formats: list[str] | None = None,
) -> None:
    """Coaching topics from his recent calls, build topics from his recent commits,
    through the same selector and gates as the weekly run, adds-only."""
    from tce.editorial import selector

    key = str(run_id)
    since = _now() - timedelta(days=days)
    where = KIND_WHERE[kind]
    evergreen = kind in EVERGREEN_KINDS
    job_status.update(ws, KIND_RESEARCH, key, current_activity=(
        f"Reading your {where}" if evergreen else f"Reading your recent {where}"))
    total = 0
    repositories = 0
    async with open_session(sm) as db:
        if kind == "build":
            source_ids, total, repositories = await _build_sample(db, ws, topic, since, _now())
        elif evergreen:
            # Clips and seeds are evergreen: a curated clip does not age out.
            q = select(EvidenceSource.id).where(
                EvidenceSource.workspace_id == ws,
                EvidenceSource.source_kind.in_(KIND_SOURCES[kind]),
            )
            if topic:
                q = q.where(EvidenceSource.title.ilike(f"%{_clean(topic, 80)}%"))
            source_ids = list((await db.execute(
                q.order_by(EvidenceSource.created_at.desc()).limit(MAX_SOURCES_READ))).scalars().all())
        else:
            # T-27536: the window is when he held the call or made the commit, and the
            # read is spread across all of it, not the newest MAX_SOURCES_READ.
            when = _when()
            q = select(EvidenceSource.id, when).where(
                EvidenceSource.workspace_id == ws,
                EvidenceSource.source_kind.in_(KIND_SOURCES[kind]),
                when >= since,
            )
            if topic:
                q = q.where(EvidenceSource.title.ilike(f"%{_clean(topic, 80)}%"))
            rows = [(r[0], r[1]) for r in (await db.execute(q.order_by(when.desc()))).all()]
            total = len(rows)
            source_ids = _spread(rows, MAX_SOURCES_READ, since, _now())
    if not source_ids:
        job_status.update(
            ws, KIND_RESEARCH, key, state="done", finished_at=_now().isoformat(),
            said=("found no commit groups with current, usable evidence" if kind == "build"
                  else f"found no {where} of yours")
            + ("" if evergreen else f" from the last {days} days{cut}")
            + (f" about {topic}" if topic else "") + ". Nothing on your list changed.",
            result={"ideas": [], "kind": kind},
        )
        return
    job_status.update(ws, KIND_RESEARCH, key, current_activity=f"Checking {len(source_ids)} {where} against your "
                      + ("checks" if evergreen else "four checks"))
    result = await selector.select_candidates(
        sm, ws, current_week_start(), max_candidates=count, selection_run_id=run_id,
        source_ids=source_ids, adds_only=True, software_only=(kind == "build"),
        **({"video_formats": video_formats} if video_formats else {}),
        on_activity=lambda msg, **kw: job_status.update(ws, KIND_RESEARCH, key, current_activity=msg),
    )
    if result.status == "waiting_capacity":
        job_status.update(ws, KIND_RESEARCH, key, state="waiting", detail=result.detail,
                          said="waits for the writing computer and carries on by itself.")
        return
    ideas = [_idea_summary(c) for c in result.candidates]
    await _mark_origin(sm, ws, [c["candidate_id"] for c in ideas],
                       f"From your {where}" if evergreen else f"From your recent {where}")
    if evergreen:
        looked = f"read {len(source_ids)} of your {where}"
    elif total > len(source_ids):
        looked = (f"read {len(source_ids)} of your {total} {where} from the last {days} days{cut}, "
                  "spread across the whole time")
    else:
        looked = f"read {len(source_ids)} of your {where} from the last {days} days{cut}"
    if kind == "build" and repositories:
        looked += f" across {repositories} {'repository' if repositories == 1 else 'repositories'}"
    if ideas:
        said = f"{looked}. {_topics_word(len(ideas), kind).capitalize()} on your list: " + _read_ideas(ideas) + "."
    else:
        why = _rejection_said(result.rejected[0]) if result.rejected else ""
        said = f"{looked}. Nothing new passed the requested topic checks. {why}".strip()
    job_status.update(ws, KIND_RESEARCH, key, state="done", finished_at=_now().isoformat(),
                      said=said, result={"ideas": ideas, "kind": kind, "sources": len(source_ids),
                                        **({"repositories_sampled": repositories} if kind == "build" else {})})
    await _tell_his_phone(sm, ws, run_id, ideas, kind)


async def _run_idea_research(
    sm: Any,
    ws: uuid.UUID,
    run_id: uuid.UUID,
    *,
    topic: str | None,
    search: Any,
    fetch_text: Any,
    complete: Any,
    count: int = MAX_RESEARCH_IDEAS,
    kind: str = "any",
    video_formats: list[str] | None = None,
) -> None:
    from tce import llm as _llm
    from tce.editorial.selector import select_candidates
    from tce.models.news import NewsAppraisal, NewsItem
    from tce.news import discovery
    from tce.news.feeds import is_blocked_host
    from tce.services.url_fetcher import fetch_url_text
    from tce.services.web_search import WebSearchService

    key = str(run_id)
    fetch_text = fetch_text or fetch_url_text
    complete = complete or _llm.complete

    def activity(msg: str, **extra: Any) -> None:
        job_status.update(ws, KIND_RESEARCH, key, current_activity=msg, **extra)

    def finish(said: str, **result: Any) -> None:
        job_status.update(
            ws, KIND_RESEARCH, key, state="done", finished_at=_now().isoformat(),
            said=said, result=result,
        )

    if topic:
        queries = [_clean(topic, 200)]
    else:
        async with open_session(sm) as db:
            queries = await seed_queries(db, ws)
        if not queries:
            # A lane workspace has no calls or commits; its profile seeds the trend lane.
            from tce.editorial.lane_profile import profile_for

            profile = profile_for(ws)
            queries = list(profile.research_seeds) if profile is not None else []
        if not queries:
            finish("found nothing to start from: no calls or commits in the last three weeks.")
            return

    service = search or WebSearchService()
    if not getattr(service, "api_key", True):
        finish(
            "could not search: web search is not set up on TCE (no search key). "
            "Nothing was looked at and nothing on your list changed.",
            queries=queries, web_status="no_key",
        )
        return

    activity(f"Searching the web for {len(queries)} question(s)")
    urls: list[str] = []
    blocked = 0
    pages = pages_for(count)
    per_query = max(3, pages // len(queries) + 1)
    for q in queries:
        try:
            hits = await service.search(q, count=per_query + 4, freshness="pm", raise_errors=True)
        except Exception as exc:
            finish(
                f"could not search the web ({type(exc).__name__}). Nothing on your list changed.",
                queries=queries, web_status="failed",
            )
            return
        taken = 0
        for hit in hits:
            url = str(hit.get("url") or "")
            if not url.startswith("http") or url in urls:
                continue
            # A news site's write-up is never the source; the lane confirms a
            # claim only from the announcement itself.
            if is_blocked_host(url):
                blocked += 1
                continue
            urls.append(url)
            taken += 1
            if taken >= per_query:
                break
    urls = urls[:pages]

    counts = {"pages": len(urls), "news_sites_skipped": blocked, "no_match": 0,
              "unreachable": 0, "matched": 0, "published": 0, "watched": 0, "rejected": 0,
              "waiting": 0}
    news_sources: list[uuid.UUID] = []
    anchor_ids: set[str] = set()
    for i, url in enumerate(urls, start=1):
        activity(f"Reading page {i} of {len(urls)}")
        async with open_session(sm) as db:
            out = await discovery.check_one(db, ws, url=url, fetch_text=fetch_text)
            await db.commit()
        status = out.get("status")
        if status == "no_match":
            counts["no_match"] += 1
            continue
        if status != "matched":
            counts["unreachable"] += 1
            continue
        counts["matched"] += 1
        item_id = uuid.UUID(out["item_id"])
        activity(f"Page {i} touches something you use; weighing it")
        async with open_session(sm) as db:
            done = await discovery.appraise_pending(db, ws, complete=complete, only_item=item_id)
            await db.commit()
            if done.get("waiting"):
                counts["waiting"] += 1
                continue
            item = await db.get(NewsItem, item_id)
            verdict = (
                await db.execute(
                    select(NewsAppraisal.verdict)
                    .where(NewsAppraisal.workspace_id == ws, NewsAppraisal.news_item_id == item_id)
                    .order_by(NewsAppraisal.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if verdict == "publish" and item is not None and item.evidence_source_id:
                counts["published"] += 1
                news_sources.append(item.evidence_source_id)
                moments = (
                    await db.execute(
                        select(EvidenceMoment).where(
                            EvidenceMoment.workspace_id == ws,
                            EvidenceMoment.source_id == item.evidence_source_id,
                        )
                    )
                ).scalars().all()
                for m in moments:
                    anchor_ids.update((m.news_ref or {}).get("anchor_moment_ids") or [])
            elif verdict == "watch":
                counts["watched"] += 1
            else:
                counts["rejected"] += 1

    about = f'"{topic}"' if topic else "what you have been working on"
    looked = (
        f"looked at {counts['pages']} pages about {about}"
        + (f" (skipped {blocked} news write-ups)" if blocked else "")
        + f": {counts['no_match']} touched nothing you use"
        + (f", {counts['watched']} are on the watchlist until you have something of yours to "
           "say about them" if counts["watched"] else "")
        + (f", {counts['rejected']} were not worth a video" if counts["rejected"] else "")
        + (f", {counts['waiting']} wait for the writing computer" if counts["waiting"] else "")
        + (f", {counts['unreachable']} would not load" if counts["unreachable"] else "")
        + "."
    )
    if not news_sources:
        finish(f"{looked} No new idea.", queries=queries, counts=counts, urls=urls,
               web_status="searched", ideas=[])
        return

    source_ids = list(dict.fromkeys(news_sources))
    if anchor_ids:
        async with open_session(sm) as db:
            anchor_sources = (
                await db.execute(
                    select(EvidenceMoment.source_id).where(
                        EvidenceMoment.workspace_id == ws,
                        EvidenceMoment.id.in_([uuid.UUID(a) for a in anchor_ids]),
                    )
                )
            ).scalars().all()
        source_ids += [s for s in anchor_sources if s not in source_ids]

    activity("Checking the finds against your four checks")
    result = await select_candidates(
        sm,
        ws,
        current_week_start(),
        max_candidates=count,
        selection_run_id=run_id,
        source_ids=source_ids,
        adds_only=True,
        **({"video_formats": video_formats} if video_formats else {}),
        on_activity=lambda msg, **kw: activity(msg),
    )
    if result.status == "waiting_capacity":
        job_status.update(
            ws, KIND_RESEARCH, key, state="waiting", detail=result.detail,
            said=f"{looked} The last check waits for the writing computer and carries on "
            "by itself.",
        )
        return
    ideas = [_idea_summary(c) for c in result.candidates]
    label = f"From research on {topic}" if topic else "From research on your recent work"
    await _mark_origin(sm, ws, [c["candidate_id"] for c in ideas], label)
    if ideas:
        names = _read_ideas(ideas)
        said = f"{looked} New on your list: {names}."
    else:
        why = _rejection_said(result.rejected[0]) if result.rejected else ""
        said = f"{looked} None of it made a new idea. {why}".strip()
    finish(
        said, queries=queries, counts=counts, urls=urls, web_status="searched", ideas=ideas,
        rejected=result.rejected,
    )
    await _tell_his_phone(sm, ws, run_id, ideas, kind)


# ---------------------------------------------------------------------------
# A rehearsal: how the voice test call says an idea or starts a hunt
# ---------------------------------------------------------------------------

# 27-Oct (T-fa0f): the nightly voice test call has to say an idea and ask for a
# hunt the way he does, or nothing proves the two tools still work on a call.
# The real paths keep his words as evidence the moment they arrive, ask the
# model, save topics, start scripts and buzz his phone, and a hunt finishes
# minutes after the call has hung up, so a test call could not tidy up after
# itself. A rehearsal goes as far as the first write and stops: the request is
# checked, his recent work is READ, and nothing is kept, searched, sent to a
# model or sent to his phone. Only the call tools ask for one, and only when
# the voice test call's own service set TCE_REHEARSAL=1.
REHEARSAL_SAID = "This was a rehearsal: nothing was kept, searched or sent to your phone."


def rehearse_spoken_idea(
    ws: uuid.UUID, run_id: uuid.UUID, *, idea: str, write_script: bool, video_format: str | None = None,
) -> None:
    """A test call's spoken idea: heard and answered, never kept or checked."""
    key = str(run_id)
    line = _clean(idea, 2000)
    job_status.start(ws, KIND_SPOKEN, key, "Rehearsal: the idea was heard",
                     idea=line, write_script=write_script, rehearsal=True)
    job_status.update(
        ws, KIND_SPOKEN, key, state="done", finished_at=_now().isoformat(),
        result={"saved": False, "rehearsal": True, **({"video_format": video_format} if video_format else {})},
        said=f'was heard as "{_clean(line, 200)}"'
             + (f" for a {video_format} video" if video_format else "") + f". {REHEARSAL_SAID}",
    )


async def rehearse_idea_research(
    sm: Any, ws: uuid.UUID, run_id: uuid.UUID, *, topic: str | None, count: int, kind: str,
    days: int = SEED_DAYS,
    video_formats: list[str] | None = None,
) -> dict[str, Any]:
    """A test call's hunt: reads where a real one would start, then stops. Never raises.

    Read only: the searches a real hunt would make, or how many of his calls or
    commits it would read. Never a web search, a model call, a topic or a buzz.
    """
    key = str(run_id)
    count = max(1, min(MAX_IDEAS_ASKED, int(count or MAX_RESEARCH_IDEAS)))
    days, cut = _window(days, kind)
    job_status.start(ws, KIND_RESEARCH, key, "Rehearsal: reading where a hunt would start",
                     topic=topic, count=count, type=kind, rehearsal=True)
    result: dict[str, Any] = {"ideas": [], "kind": kind, "rehearsal": True}
    try:
        if kind == "build":
            until = _now()
            async with open_session(sm) as db:
                source_ids, total, repositories = await _build_sample(
                    db, ws, topic, until - timedelta(days=days), until)
            result.update(sources=total, repositories_sampled=repositories)
            would = (f"would read {len(source_ids)} of your {total} usable commit groups "
                     f"from the last {days} days{cut}")
        elif kind in KIND_SOURCES:
            where = KIND_WHERE[kind]
            evergreen = kind in EVERGREEN_KINDS
            async with open_session(sm) as db:
                q = select(func.count(EvidenceSource.id)).where(
                    EvidenceSource.workspace_id == ws,
                    EvidenceSource.source_kind.in_(KIND_SOURCES[kind]),
                )
                if not evergreen:
                    q = q.where(_when() >= _now() - timedelta(days=days))
                if topic:
                    q = q.where(EvidenceSource.title.ilike(f"%{_clean(topic, 80)}%"))
                n = int((await db.execute(q)).scalar_one() or 0)
            result["sources"] = n
            would = f"would read {min(n, MAX_SOURCES_READ)} of your {where}" + (
                "" if evergreen else f" from the last {days} days{cut}")
        else:
            if topic:
                queries = [_clean(topic, 200)]
            else:
                async with open_session(sm) as db:
                    queries = await seed_queries(db, ws)
                if not queries:
                    from tce.editorial.lane_profile import profile_for

                    profile = profile_for(ws)
                    queries = list(profile.research_seeds) if profile is not None else []
            result["queries"] = queries
            would = ("would search the web for " + "; ".join(f'"{q}"' for q in queries)
                     if queries else "would find nothing to start from")
    except Exception as exc:
        logger.exception("idea_lane.rehearsal_failed", run_id=key)
        job_status.update(
            ws, KIND_RESEARCH, key, state="failed", finished_at=_now().isoformat(),
            detail=type(exc).__name__, result=result,
            said=f"stopped with an error ({type(exc).__name__}). {REHEARSAL_SAID}",
        )
        return result
    job_status.update(
        ws, KIND_RESEARCH, key, state="done", finished_at=_now().isoformat(),
        said=would + (f" for {' or '.join(video_formats)} videos" if video_formats else "")
             + f". {REHEARSAL_SAID}",
        result={**result, **({"video_formats": video_formats} if video_formats else {})},
    )
    return result
