"""Would this new idea make a video he already filmed again?

5-Dec (T-27672), Ziv: "Tce is asking me to do a video i already did". He filmed
"When a lead goes quiet, send one question they can answer in a second" on 18 Oct.
On 30 Nov a later call gave the selector "Your next leads may already be in your
inbox: people who asked for a quote and never booked": the same advice in new
words. The word check (dedupe.py) scored the pair title 0.0, lesson 0.16 and the
ranker, told about 120 ideas at once, let it through, so it became his next
"Start recording".

Words cannot see a rewording, so the selector asks one focused question before
it saves: here is every video he has filmed, here are this run's ideas, which
idea would make one of those videos again. The filmed list is read with the one
test for "filmed" (lineup.filmed_candidate_ids), never from the topic's status:
33 of his filmed topics still read "proposed" on 5 Dec.

Conservative on purpose, like the word check: a verdict that names no filmed
video it was given is not a verdict, and a missing verdict keeps the idea. A
false repeat silently loses an idea he would have recorded.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial import lineup
from tce.editorial.common import ORIGIN_AGENT_TALK
from tce.llm import LLMRequest
from tce.models.editorial import RecordingUpload, TopicCandidate

JOB_TYPE = "editorial_filmed_check"
AGENT_NAME = "editorial_filmed_check"
PROMPT_VERSION = "editorial_filmed_check.v2"
HEADER = "FILMED VIDEO CHECK"
FILMED_MARKER = "FILMED VIDEOS (JSON):\n"
IDEAS_MARKER = "NEW IDEAS (JSON):\n"
# Newest first. About 40 on 5 Dec, three or so a week after that.
FILMED_LIMIT = 300
LESSON_CHARS = 400

SYSTEM_PROMPT = """\
You are the editor who remembers every video the creator has already filmed. You \
are shown those videos and a few new ideas, and you say which new ideas would make \
one of those videos again. A repeat is never offered to him for recording.

Return only JSON matching the schema."""

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "advice": {"type": "string"},
                    "repeats": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["key", "advice", "repeats", "reason"],
            },
        }
    },
    "required": ["verdicts"],
}

_RULES = """\
Judge as he would: would recording this idea feel like saying a video he already \
made again?

First name each new idea's main advice: the one thing a viewer is told to do. It \
repeats a filmed video when a filmed video already told viewers to do that same \
thing. Everything wrapped around the advice does not make it new: new words, a new \
example, a new audience, a new story, a reason to act now, or a place or a moment \
to apply it. When the new idea's main advice is a filmed video's main advice with \
a setting added, it is a repeat.
- One video: "Before you blame the marketing, find the stage where people drop off" \
and "Before you fix the marketing, check conversion at each step separately".
- One video: "Ask for the review in your thank-you message, with the link in it" \
and "Before you pay for reviews, go back to last year's happy clients and send them \
a short thank-you with the review link in it". The second adds who to send it to; \
what they are told to do is the same.

The same subject with different advice is a new video.
- Two videos: "Answer every new inquiry within the hour" and "Before you fix the \
sales script, check who never got a reply". Both are about leads; one is about \
speed, the other about finding the ones nobody answered.

For every new idea key, return exactly one verdict: advice is its main advice in a \
few words; repeats is the key of the filmed video it would make again, or "" when \
it is a new video; reason is one sentence naming the shared advice, or what is \
new."""


@dataclass
class FilmedVideo:
    key: str
    id: uuid.UUID
    title: str
    lesson: str


@dataclass
class Verdicts:
    repeats: dict[str, FilmedVideo] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    unknown_keys: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)


async def filmed_videos(session: AsyncSession, ws: uuid.UUID) -> list[FilmedVideo]:
    """Every idea of his he has filmed, newest first. A call he filmed with an
    agent is a video's name ("Talk with Jack, 4 Oct"), not an idea, and an idea
    with no lesson gives the check nothing to compare, so both stay out."""
    with_takes = set(
        (
            await session.execute(
                select(RecordingUpload.candidate_id).where(
                    RecordingUpload.workspace_id == ws,
                    RecordingUpload.candidate_id.isnot(None),
                )
            )
        ).scalars()
    )
    marked = set(
        (
            await session.execute(
                select(TopicCandidate.id).where(
                    TopicCandidate.workspace_id == ws, TopicCandidate.status == "published"
                )
            )
        ).scalars()
    )
    ids = await lineup.filmed_candidate_ids(session, ws, sorted(with_takes | marked, key=str))
    if not ids:
        return []
    rows = (
        (
            await session.execute(
                select(TopicCandidate)
                .where(
                    TopicCandidate.workspace_id == ws,
                    TopicCandidate.id.in_(ids),
                    TopicCandidate.origin != ORIGIN_AGENT_TALK,
                )
                .order_by(TopicCandidate.created_at.desc(), TopicCandidate.id)
                .limit(FILMED_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    out = []
    for row in rows:
        title, lesson = (row.title or "").strip(), (row.lesson or "").strip()
        if title and lesson:
            out.append(FilmedVideo(f"V{len(out) + 1}", row.id, title, lesson))
    return out


def idea_key(index: int) -> str:
    return f"N{index}"


def build_request(
    ws: uuid.UUID,
    run_id: uuid.UUID,
    filmed: list[FilmedVideo],
    ideas: list[dict[str, Any]],
) -> LLMRequest:
    filmed_json = [
        {"key": v.key, "title": v.title, "lesson": v.lesson[:LESSON_CHARS]} for v in filmed
    ]
    ideas_json = [
        {
            "key": idea_key(i),
            "title": str(c.get("title") or ""),
            "lesson": str(c.get("lesson") or "")[:LESSON_CHARS],
        }
        for i, c in enumerate(ideas, start=1)
    ]
    prompt = "\n\n".join(
        [
            HEADER,
            _RULES,
            FILMED_MARKER + json.dumps(filmed_json, indent=1, ensure_ascii=False),
            IDEAS_MARKER + json.dumps(ideas_json, indent=1, ensure_ascii=False),
        ]
    )
    # One job per run and input: a resumed run finds its answer, and a run that
    # starts again after a bad answer asks again instead of reading it back.
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
    return LLMRequest(
        job_type=JOB_TYPE,
        agent_name=AGENT_NAME,
        messages=[{"role": "user", "content": prompt}],
        system=SYSTEM_PROMPT,
        output_schema=OUTPUT_SCHEMA,
        max_tokens=4096,
        prompt_version=PROMPT_VERSION,
        workspace_id=ws,
        run_id=run_id,
        idempotency_key=f"{JOB_TYPE}:{ws}:{run_id}:{digest}",
    )


def valid_output(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("verdicts"), list)
        and all(isinstance(v, dict) and isinstance(v.get("key"), str) for v in data["verdicts"])
    )


def read_verdicts(data: dict[str, Any], filmed: list[FilmedVideo], n_ideas: int) -> Verdicts:
    by_key = {v.key: v for v in filmed}
    asked = {idea_key(i) for i in range(1, n_ideas + 1)}
    out = Verdicts()
    answered: set[str] = set()
    for item in data["verdicts"]:
        key = item["key"].strip()
        if key not in asked or key in answered:
            continue
        answered.add(key)
        repeats = str(item.get("repeats") or "").strip()
        if not repeats:
            continue
        video = by_key.get(repeats)
        if video is None:
            out.unknown_keys.append(repeats)
            continue
        out.repeats[key] = video
        out.reasons[key] = str(item.get("reason") or "").strip()[:300]
    out.unanswered = sorted(asked - answered, key=lambda k: int(k[1:]))
    return out


def reason_for(video: FilmedVideo) -> str:
    """What he reads on the held-back idea, and what a spoken idea says back."""
    return f"It would repeat a video already filmed: {video.title}"
