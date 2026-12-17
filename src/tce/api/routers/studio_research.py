"""Private research and performance feedback for Hook Studio and Trend Studio."""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select

from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.api.routers.hooks import _http, require_owner
from tce.editorial.lineup import pinned_code_ref, shows_software_behavior
from tce.editorial.news_workflow import parked_news_stories, public_primary_url
from tce.editorial.solution_names import PUBLIC_BUILD_SOLUTIONS
from tce.hooks import format_library, library, studio_outcomes, studio_research, trend_idea
from tce.hooks.catalog import HOOKS
from tce.hooks.formats import FORMATS
from tce.models.editorial import EvidenceMoment, EvidenceSource, RecordingUpload, TopicCandidate
from tce.models.editorial_workspace import TopicDecision, WeeklyLineupItem
from tce.models.news import NewsAppraisal, NewsItem

router = APIRouter(prefix="/hooks", tags=["hooks"])


class Source(BaseModel):
    url: str = Field(min_length=10, max_length=1500)
    title: str = Field(min_length=1, max_length=200)
    observation: str = Field(min_length=1, max_length=600)
    region: str = Field(min_length=1, max_length=80)
    platform: Literal["youtube", "instagram", "tiktok", "facebook", "linkedin", "other"]
    kind: Literal["trend", "evergreen", "audience_question"]
    observed_on: date
    expires_on: date | None = None


class Result(BaseModel):
    upload_id: uuid.UUID
    render_ref: str = Field(min_length=1, max_length=40)
    platform: Literal["youtube", "instagram", "tiktok", "facebook", "linkedin"]
    post_url: str = Field(min_length=10, max_length=1500)
    published_on: date
    observed_on: date
    metric: str = Field(min_length=1, max_length=80)
    value: float = Field(ge=0, allow_inf_nan=False)
    exposures: int | None = Field(default=None, gt=0)
    organic: bool = True
    confirmed_version: bool = False


class Retry(BaseModel):
    source_ids: list[str] | None = Field(default=None, max_length=10)


_AI_TOPIC = re.compile(
    r"\b(?:AI|artificial intelligence|Copilot|Codex|ChatGPT|Claude|Gemini|coding agents?|language models?)\b",
    re.I,
)


async def _recent_primary_sources(db: Any, ws: uuid.UUID) -> list[dict[str, str]]:
    """Verified announcements for proposed experiments, before a pitch exists."""
    now = datetime.now(UTC).replace(tzinfo=None)
    has_candidate = select(TopicCandidate.id).where(
        TopicCandidate.workspace_id == ws, TopicCandidate.news_item_id == NewsItem.id
    ).exists()
    verdict = (
        select(NewsAppraisal.verdict)
        .where(NewsAppraisal.workspace_id == ws, NewsAppraisal.news_item_id == NewsItem.id)
        .order_by(NewsAppraisal.created_at.desc(), NewsAppraisal.id.desc())
        .limit(1).scalar_subquery()
    )
    rows = (await db.execute(
        select(NewsItem.title, NewsItem.primary_url, NewsItem.publisher, NewsItem.published_at,
               NewsItem.summary, NewsItem.editorial_meta, verdict)
        .where(NewsItem.workspace_id == ws, NewsItem.matched.is_(True),
               NewsItem.published_at.between(now - timedelta(days=7), now),
               NewsItem.superseded_by.is_(None), NewsItem.content_sha256.is_not(None),
               NewsItem.primary_url.is_not(None), NewsItem.source_tier.in_(("1a", "1b")),
               ~has_candidate)
        .order_by(func.date(NewsItem.published_at).desc(), case((verdict == "publish", 0), else_=1),
                  NewsItem.published_at.desc(), NewsItem.id).limit(120)
    )).all()
    _, parked_urls = await parked_news_stories(db, ws)
    items: list[dict[str, str]] = []
    counts: dict[str, int] = {}
    urls: set[str] = set()
    for title, url, publisher, published, summary, meta, appraisal in rows:
        if appraisal == "reject":
            continue
        if (meta or {}).get("news_category") not in (None, "ai", "unknown"):
            continue
        if (meta or {}).get("news_category") != "ai" and not _AI_TOPIC.search(f"{title} {publisher or ''}"):
            continue
        url = public_primary_url(url)
        if not url or url in parked_urls or url in urls:
            continue
        publisher = publisher or urlsplit(url).hostname
        if counts.get(publisher, 0) >= 2:
            continue
        urls.add(url)
        counts[publisher] = counts.get(publisher, 0) + 1
        items.append({"title": title, "url": url, "date": published.date().isoformat(),
                      "publisher": publisher, "appraisal": appraisal or "unappraised",
                      "summary": " ".join((summary or "").split())[:450]})
        if len(items) >= 8:
            break
    return items


async def _build_demos(db: Any, ws: uuid.UUID) -> list[dict[str, str]]:
    """Current code evidence for an on-camera demo, with public names and no private excerpts."""
    repo = EvidenceSource.payload_private["repo"].as_string()
    ranked = select(
        EvidenceMoment.id, EvidenceMoment.lesson_summary, EvidenceMoment.sensitivity_flags,
        EvidenceMoment.code_refs, EvidenceMoment.created_at, repo.label("repo"),
        func.row_number().over(partition_by=repo, order_by=(EvidenceMoment.created_at.desc(), EvidenceMoment.id)).label("n"),
    ).join(EvidenceSource, EvidenceMoment.source_id == EvidenceSource.id).where(
        EvidenceMoment.workspace_id == ws, EvidenceSource.workspace_id == ws,
        EvidenceSource.source_kind == "github_commit_group", EvidenceSource.fetch_status == "ok",
        EvidenceMoment.status == "active", EvidenceMoment.source_version_hash == EvidenceSource.version_hash,
        EvidenceMoment.claim_type.in_(("demonstrated", "measured")), repo.in_(list(PUBLIC_BUILD_SOLUTIONS)),
    ).subquery()
    rows = (await db.execute(select(ranked).where(ranked.c.n <= 18)
                             .order_by(ranked.c.created_at.desc(), ranked.c.id))).mappings().all()
    decided = select(TopicDecision.id).where(TopicDecision.workspace_id == ws,
        TopicDecision.candidate_id == TopicCandidate.id, TopicDecision.decision.is_not(None)).exists()
    filmed = select(RecordingUpload.id).where(RecordingUpload.workspace_id == ws,
        RecordingUpload.candidate_id == TopicCandidate.id).exists()
    assigned = select(WeeklyLineupItem.id).where(WeeklyLineupItem.workspace_id == ws,
        WeeklyLineupItem.candidate_id == TopicCandidate.id, WeeklyLineupItem.status != "dropped").exists()
    used = {str(mid) for ids in (await db.execute(select(TopicCandidate.moment_ids).where(
        TopicCandidate.workspace_id == ws, or_(decided, filmed, assigned, TopicCandidate.status == "published")
    ))).scalars() for mid in (ids or [])}
    demos: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        key = row["repo"]
        refs = row["code_refs"] or []
        if key in seen or str(row["id"]) in used or row["sensitivity_flags"] or not refs:
            continue
        if not all(pinned_code_ref(ref) and ref["repo"] == key for ref in refs):
            continue
        behavior = " ".join((row["lesson_summary"] or "").split())
        if not shows_software_behavior(behavior):
            continue
        name, url = PUBLIC_BUILD_SOLUTIONS[key]
        demos.append({"product": name, "behavior": behavior[:640], "moment_id": str(row["id"]),
                      "public_url": url or ""})
        seen.add(key)
    return demos


@router.get("/workshop")
async def editorial_workshop(ws: uuid.UUID = Depends(require_owner),
                             sm: Any = Depends(get_editorial_sessionmaker)):
    """Opening recipes, filming formats and separately dated research for a planning call."""
    signals = [s for s in studio_research.signals(ws) if s.get("fits") and not s.get("expired")]
    async with sm() as db:
        announcements = await _recent_primary_sources(db, ws)
        demos = await _build_demos(db, ws)
    return {
        "primary_announcements": announcements,
        "build_demos": demos,
        "openings": [{"name": h.name, "record": h.record} for h in HOOKS],
        "formats": [{"name": f.name, "what": f.what} for f in FORMATS],
        "signals": [
            {k: s.get(k) for k in ("title", "kind", "platform", "observed_on", "observation", "url")}
            for s in signals[:8]
        ],
    }


@router.get("/research")
async def research_page(
    ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker)
):
    return await studio_outcomes.page(sm, ws)


@router.post("/research/sources")
async def import_source(body: Source, ws: uuid.UUID = Depends(require_owner)):
    try:
        return await studio_research.import_signal(ws, body.model_dump())
    except library.HookError as error:
        raise _http(error) from None


@router.post("/research/outcomes")
async def save_result(
    body: Result,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
):
    try:
        return await studio_outcomes.add(sm, ws, body.model_dump())
    except library.HookError as error:
        raise _http(error) from None


@router.post("/formats/{format_id}/research/retry")
async def retry(
    format_id: str,
    body: Retry,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
):
    try:
        studio_research.selected_signals(ws, body.source_ids)
        if body.source_ids:
            await format_library.decide(ws, format_id, "want")
        generation, run = await trend_idea.begin(ws, format_id, body.source_ids)
        if run:
            background.add_task(trend_idea.think, sm, ws, format_id, generation)
        return {
            "state": "writing",
            "generation": generation,
            "format_id": format_id,
            "source_ids": body.source_ids or [],
        }
    except library.HookError as error:
        raise _http(error) from None
