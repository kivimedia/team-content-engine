"""Trend ideas TCE keeps ready before he asks (T-29568).

Ziv, 16-Dec-2026, after a weekly call where TCE could name only one trend: "TCE should
do for trends what it already does for topics: keep researching and keep trend ideas
ready, so it can say I already spotted ten trends we should do next and made ten ideas
for them", and "build each trend idea from things I already said on calls, with the
facts to confirm listed".

So for every trend in the studio he has not decided on yet (no yes, no no), TCE keeps
ONE idea ready: the trend reshaped around something he said to TCE on a talk (his
spoken ideas) or on a recorded call, with what it builds on and every fact the video
would state about him listed for him to confirm. It is kept in hooks.json beside his
yes and no ("trend_suggestions"), written in the background on the subscription
(batch lane: a person waiting on a call always goes first), refreshed weekly and
retried after a failure. Nothing is put on a video, no topic is saved and no script
is written here: on his yes on the call the voice saves it as a new idea in his words.

Only the owner's workspaces: a client's calls are not read for this.

The compact read (overview) is what the call uses to know every trend TCE supports
and say how many there are, instead of the planning workshop's whole dump.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select

from tce import llm as _llm
from tce.db.workspace_filter import owner_workspace_ids
from tce.editorial.common import open_session
from tce.hooks import library, studio_research, trend_idea
from tce.hooks.formats import BY_ID, FORMATS, Format
from tce.llm import LLMRequest

logger = structlog.get_logger()

JOB_TYPE = "trend_suggestion"  # not interactive: nobody waits on it, so it runs as batch
AGENT = "trend_suggestion_writer"
PROMPT_VERSION = "trend_suggestion.v1"
STORE_KEY = "trend_suggestions"
MAX_READY = 10            # "I already spotted ten trends we should do next"
FRESH_DAYS = 7            # a ready idea is written again after a week, with newer call words
RETRY_HOURS = 6           # a failed one is tried again after this
WRITING_STALE_MINUTES = 30  # a write that died with its process is started again
CALL_DAYS = 60
CALL_WORDS_MAX = 24
WHAT_MAX = 160
POLL_FIRST_SECONDS = 180
POLL_EVERY_SECONDS = 6 * 3600

_OPENING = "You plan ONE short talking video for a creator, in a trending format he said yes to."
_CALLS_RULE = "Use the creator's private voice evidence for cadence only. Never quote calls or reveal private client details."
assert _OPENING in trend_idea.SYSTEM and _CALLS_RULE in trend_idea.SYSTEM  # the writer's rules, kept in step

SYSTEM = (
    trend_idea.SYSTEM.replace(
        _OPENING,
        "You plan ONE short talking video for a creator, in a trending format TCE suggests to him. "
        "He has not said yes to the trend yet; he will hear your idea read out on a call and say yes, "
        "change it, or no.",
    ).replace(
        _CALLS_RULE,
        "Use the voice examples for cadence only. Build the idea from THINGS HE SAID ON CALLS: "
        "pick the one or two that fit this trend best and reshape them into its steps. Never name "
        "a client or reveal a private client detail.",
    )
    + """

This idea is a suggestion, so two more fields:
- "from_calls": the ids of the things he said that the idea builds on, only ids from the
  list given. Empty when nothing he said fits the trend.
- "said": one short plain line saying what he said that it builds on, as a reminder he will
  recognise ("you ranked AI agents on six qualities"). When "from_calls" is empty, say that
  the idea comes from his pillars and recent topics instead.
Every fact the video would state about him or his work (a number, a client, a tool he uses,
a result, a ranking) goes in "confirm", one short item each."""
)


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(at: Any) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(at))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _tidy(text: Any, limit: int) -> str:
    return " ".join(str(text or "").replace("\u2014", "-").replace("\u2013", "-").split())[:limit]


def is_owner(ws: uuid.UUID) -> bool:
    return ws in owner_workspace_ids()


def schema(fmt: Format) -> dict[str, Any]:
    base = trend_idea.schema(fmt)
    return {
        **base,
        "required": [*base["required"], "from_calls", "said"],
        "properties": {
            **base["properties"],
            "from_calls": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
            "said": {"type": "string"},
        },
    }


# ------------------------------------------------------------------ what he said on calls


async def call_words(sm: Any, ws: uuid.UUID, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """His own words from the last two months, newest first: ideas he said to TCE on a
    talk, and what he said on recorded calls. Owner only; flagged moments never."""
    from tce.models.editorial import EvidenceMoment, EvidenceSource

    if sm is None or not is_owner(ws):
        return []
    since = (now or _now()).astimezone(UTC).replace(tzinfo=None) - timedelta(days=CALL_DAYS)
    try:
        async with open_session(sm) as db:
            rows = (
                await db.execute(
                    select(EvidenceMoment, EvidenceSource.source_kind, EvidenceSource.occurred_at)
                    .join(EvidenceSource, EvidenceSource.id == EvidenceMoment.source_id)
                    .where(
                        EvidenceMoment.workspace_id == ws,
                        EvidenceMoment.status == "active",
                        EvidenceSource.source_kind.in_(("spoken_idea", "fathom_meeting")),
                        EvidenceSource.occurred_at >= since,
                    )
                    .order_by(EvidenceSource.occurred_at.desc())
                    .limit(200)
                )
            ).all()
    except Exception as exc:  # noqa: BLE001 - the idea can still come from pillars and topics
        logger.info("hooks.trend_suggest_calls_unread", error=type(exc).__name__)
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for moment, kind, occurred in rows:
        if moment.sensitivity_flags:
            continue
        if kind == "fathom_meeting" and "ziv" not in str(moment.speaker or "").lower():
            continue  # on a recorded call, only what HE said
        said = _tidy(moment.lesson_summary, 240)
        if not said or said in seen:
            continue
        seen.add(said)
        out.append(
            {
                "id": str(moment.id).replace("-", "")[:8],
                "moment_id": str(moment.id),
                "on": occurred.date().isoformat() if occurred else "",
                "where": "a talk with TCE" if kind == "spoken_idea" else "a recorded call",
                "said": said,
                "words": _tidy(moment.excerpt_private, 240),
            }
        )
        if len(out) >= CALL_WORDS_MAX:
            break
    return out


def build_prompt(fmt: Format, pillars: list[str], topics: list[str], context: dict | None,
                 sources: list | None, words: list[dict[str, Any]]) -> str:
    base = trend_idea.build_prompt(fmt, pillars, topics, context, sources)
    base = base.replace("THE TREND HE SAID YES TO:", "THE TREND TCE SUGGESTS TO HIM:", 1)
    listed = [{k: w[k] for k in ("id", "on", "where", "said", "words")} for w in words]
    return base + "\n\nTHINGS HE SAID ON CALLS (newest first; use only these ids in from_calls):\n" + (
        json.dumps(listed, indent=1, ensure_ascii=False) if listed else "(none in the last two months)"
    )


# ------------------------------------------------------------------ the store


def _entries(data: dict[str, Any]) -> dict[str, Any]:
    found = data.get(STORE_KEY)
    return found if isinstance(found, dict) else {}


def _decision(data: dict[str, Any], format_id: str) -> str | None:
    wants = data.get("format_wants")
    entry = (wants if isinstance(wants, dict) else {}).get(format_id)
    return entry.get("choice") if isinstance(entry, dict) else None


def needs_writing(entry: Any, now: datetime | None = None) -> bool:
    if not isinstance(entry, dict) or not entry.get("state"):
        return True
    now = now or _now()
    at = _parse(entry.get("at"))
    if at is None:
        return True
    age = now - at
    state = entry["state"]
    if state == "ready":
        return age >= timedelta(days=FRESH_DAYS)
    if state == "failed":
        return age >= timedelta(hours=RETRY_HOURS)
    if state == "writing":
        return age >= timedelta(minutes=WRITING_STALE_MINUTES)
    return True


def undecided(ws: uuid.UUID) -> list[Format]:
    """The trends he has neither said yes nor no to, in the studio's order."""
    data = library.read_store(ws)
    return [f for f in FORMATS if _decision(data, f.id) is None]


async def _begin(ws: uuid.UUID, format_id: str) -> str | None:
    async with library._LOCK:
        data = library.read_store(ws)
        if _decision(data, format_id) is not None:
            return None
        entries = _entries(data)
        if not needs_writing(entries.get(format_id)):
            return None
        generation = str(uuid.uuid4())
        entries[format_id] = {"state": "writing", "generation": generation, "at": library._now(),
                              **({"idea": entries[format_id]["idea"]}
                                 if isinstance(entries.get(format_id), dict) and entries[format_id].get("idea") else {})}
        data[STORE_KEY] = entries
        library.write_store(ws, data)
        return generation


async def _save(ws: uuid.UUID, format_id: str, generation: str, entry: dict[str, Any]) -> bool:
    """Keep it only while the trend is still undecided and this write is the newest."""
    async with library._LOCK:
        data = library.read_store(ws)
        entries = _entries(data)
        if _decision(data, format_id) is not None or (entries.get(format_id) or {}).get("generation") != generation:
            return False
        entries[format_id] = {**entry, "generation": generation, "at": library._now()}
        data[STORE_KEY] = entries
        library.write_store(ws, data)
        return True


async def write_one(sm: Any, ws: uuid.UUID, format_id: str) -> dict[str, Any]:
    """Write (or rewrite) TCE's suggestion for one undecided trend."""
    fmt = BY_ID.get(format_id)
    if fmt is None:
        return {"state": "failed", "detail": "That trend is not in the studio."}
    generation = await _begin(ws, format_id)
    if generation is None:
        return {"state": "skipped"}
    previous = (_entries(library.read_store(ws)).get(format_id) or {}).get("idea")

    async def say(state: str, detail: str, **extra: Any) -> dict[str, Any]:
        entry = {"state": state, "detail": detail, **extra}
        if state != "ready" and previous:
            entry["idea"] = previous  # a failed refresh keeps last week's idea to offer
        await _save(ws, format_id, generation, entry)
        return entry

    try:
        topics = await trend_idea.recent_topics(sm, ws)
        context = await studio_research.creator_context(sm, ws, fmt.name, topics)
        words = await call_words(sm, ws)
        sources = [s for s in studio_research.signals(ws) if not s["expired"] and s["fits"]][:3]
        sources = [{k: s.get(k) for k in ("id", "title", "url", "observed_on", "kind", "observation", "origin")}
                   for s in sources]
    except Exception as exc:  # noqa: BLE001
        logger.warning("hooks.trend_suggest_context_failed", error=type(exc).__name__)
        return await say("failed", "The research context could not be read.")
    request = LLMRequest(
        job_type=JOB_TYPE,
        agent_name=AGENT,
        messages=[{"role": "user", "content": build_prompt(fmt, context["pillars"], topics, context, sources, words)}],
        system=SYSTEM,
        output_schema=schema(fmt),
        max_tokens=1400,
        prompt_version=PROMPT_VERSION,
        workspace_id=ws,
        idempotency_key=f"trend-suggestion:{ws}:{format_id}:{generation}",
    )
    try:
        result = await _llm.complete(request)
    except Exception as exc:  # busy or parked: tried again later
        logger.info("hooks.trend_suggest_unavailable", format=format_id, error=type(exc).__name__)
        return await say("failed", f"TCE could not write the idea yet ({type(exc).__name__}).")
    answer = result.structured if isinstance(result.structured, dict) else None
    if answer is None:
        try:
            answer = json.loads(result.text)
        except (TypeError, ValueError):
            answer = None
    idea = trend_idea.clean(fmt, answer)
    if idea is None or any(not s.get("say") for s in idea["steps"]):
        return await say("failed", "The idea came back incomplete.")
    by_id = {w["id"]: w for w in words}
    used = [by_id[i] for i in dict.fromkeys(str(x).strip() for x in (answer.get("from_calls") or [])) if i in by_id]
    idea["from_calls"] = [{k: w[k] for k in ("id", "moment_id", "on", "where", "said")} for w in used]
    idea["said"] = _tidy(answer.get("said"), 240) if used else "From your pillars and recent topics, not a call."
    idea["language"] = context.get("language", "en")
    return await say("ready", "TCE's idea for this trend, for you to say yes to, change or drop.", idea=idea)


async def adopt(ws: uuid.UUID, format_id: str) -> bool:
    """On his yes, TCE's ready suggestion becomes the idea on his yes (the one the call
    read him), so it is not written again differently. False when there is none."""
    async with library._LOCK:
        data = library.read_store(ws)
        wants = data.get("format_wants") if isinstance(data.get("format_wants"), dict) else {}
        entry = wants.get(format_id)
        if not isinstance(entry, dict) or entry.get("choice") != "want":
            return False
        if (entry.get("idea") or {}).get("state") == "ready":
            return False
        idea = (_entries(data).get(format_id) or {}).get("idea")
        if not isinstance(idea, dict) or not idea.get("idea"):
            return False
        entry.pop("production", None)
        entry["idea"] = {**idea, "state": "ready", "source_ids": [], "from_suggestion": True,
                         "detail": "TCE's idea for this trend, for you to say yes to, change or drop.",
                         "at": datetime.now(UTC).isoformat(timespec="microseconds")}
        data["format_wants"] = wants
        library.write_store(ws, data)
        return True


_RUNNING: set[uuid.UUID] = set()


async def keep_ready(sm: Any, ws: uuid.UUID) -> list[str]:
    """Write every missing, failed or week-old suggestion, one after another. Returns the
    trend ids it wrote. One pass per workspace at a time; owner only."""
    if not is_owner(ws) or ws in _RUNNING:
        return []
    _RUNNING.add(ws)
    wrote: list[str] = []
    try:
        for fmt in undecided(ws)[:MAX_READY]:
            entry = _entries(library.read_store(ws)).get(fmt.id)
            if not needs_writing(entry):
                continue
            got = await write_one(sm, ws, fmt.id)
            if got.get("state") != "skipped":
                wrote.append(fmt.id)
    finally:
        _RUNNING.discard(ws)
    return wrote


async def poll(sm: Any) -> None:  # pragma: no cover - a loop
    """Keep the owner's trend ideas ready without anyone asking (the call reads them)."""
    await asyncio.sleep(POLL_FIRST_SECONDS)
    while True:
        for ws in sorted(owner_workspace_ids(), key=str):
            try:
                await keep_ready(sm, ws)
            except Exception as exc:  # noqa: BLE001 - the next pass tries again
                logger.warning("hooks.trend_suggest_pass_failed", error=type(exc).__name__)
        await asyncio.sleep(POLL_EVERY_SECONDS)


# ------------------------------------------------------------------ the reads


def suggestions(ws: uuid.UUID) -> list[dict[str, Any]]:
    """The ready ideas for undecided trends, in the studio's order."""
    data = library.read_store(ws)
    entries = _entries(data)
    out = []
    for fmt in FORMATS:
        if _decision(data, fmt.id) is not None:
            continue
        idea = (entries.get(fmt.id) or {}).get("idea")
        if isinstance(idea, dict) and idea.get("idea"):
            out.append({"trend_id": fmt.id, "trend": fmt.name, "at": (entries.get(fmt.id) or {}).get("at"),
                        "idea": idea})
    return out


def overview(ws: uuid.UUID) -> dict[str, Any]:
    """Every trend TCE supports, one short line each, with his choice and where its idea
    stands. Small enough for the call to read whole."""
    data = library.read_store(ws)
    entries = _entries(data)
    wants = data.get("format_wants") if isinstance(data.get("format_wants"), dict) else {}
    rows = []
    for fmt in FORMATS:
        choice = _decision(data, fmt.id)
        if choice == "want":
            state = ((wants.get(fmt.id) or {}).get("idea") or {}).get("state") or "none"
        elif choice == "pass":
            state = "none"
        else:
            entry = entries.get(fmt.id) or {}
            state = "ready" if (entry.get("idea") or {}).get("idea") else (entry.get("state") or "none")
        rows.append({"trend_id": fmt.id, "trend": fmt.name, "what": _tidy(fmt.what, WHAT_MAX),
                     "decision": choice, "idea_state": state})
    return {"supported": len(rows), "trends": rows,
            "ideas_ready": sum(1 for r in rows if r["idea_state"] == "ready")}
