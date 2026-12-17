"""Load a creator's approved content pillars into her TCE workspace.

For a lane profile whose lanes are pillars (`family_home_fr`, `family_home_he`). The ideas
were approved by the creator word for word, so they are NOT sent through the selector, which
would rewrite them: each one becomes evidence of its pillar (`pillar_one`, `pillar_two`,
`pillar_three`) and a topic with her own text, waiting in Topics. The prompts are questions
for the day she asks for more ideas; they become topics only through the selector.

The content lives in a private JSON file, never in this repository:

    {"workspace", "profile", "language", "author", "approved", "story_word", "strategy",
     "videos_per_week", "why": {"1": ..., "2": ..., "3": ...},
     "ideas": [{"key", "pillar", "length", "title", "lesson", "question", "note"?}],
     "prompts": [{"key", "pillar", "question"}]}

Dry run by default. Idempotent: a second --apply writes nothing, and a topic she already
decided on, scripted or filmed is never rewritten.

Usage (on the VPS, from the app directory):
    PYTHONPATH=src python3 scripts/seed_pillar_ideas.py /path/to/ideas.json
    PYTHONPATH=src python3 scripts/seed_pillar_ideas.py /path/to/ideas.json --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROMPT_VERSION = "pillar_ideas.v1"


def read(path: str) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    check(data)
    return data


def check(data: dict[str, Any]) -> None:
    """Refuse a file that does not fit its profile, before anything is written."""
    from tce.editorial.lane_profile import PILLAR_KINDS, PROFILES

    uuid.UUID(data["workspace"])
    profile = PROFILES.get(data["profile"])
    if profile is None or profile.length_names is None:
        raise SystemExit(f"{data['profile']} is not a pillar profile")
    if not data["strategy"].startswith("<!-- tce-strategy: replace -->"):
        raise SystemExit("the strategy must replace the owner strategy file")
    for row in [*data["ideas"], *data["prompts"]]:
        if row["pillar"] not in range(1, len(PILLAR_KINDS) + 1):
            raise SystemExit(f"{row['key']}: pillar must be 1, 2 or 3")
    for idea in data["ideas"]:
        if idea["length"] not in profile.length_names:
            raise SystemExit(f"{idea['key']}: unknown length {idea['length']}")
    from tce.editorial.lane_profile import never_said

    # Her public words only: an idea's note to herself may name what she must not say.
    for row in [*data["ideas"], *data["prompts"]]:
        public = " ".join(str(row.get(k) or "") for k in ("title", "lesson", "question"))
        name = never_said(profile, public)
        if name:
            raise SystemExit(f"{row['key']}: names '{name}', which must never be published")
    keys = [row["key"] for row in [*data["ideas"], *data["prompts"]]]
    if len(keys) != len(set(keys)):
        raise SystemExit("the same key twice")
    for item in lane_items(data):
        item.validate()


def lane_items(data: dict[str, Any]) -> list:
    from tce.editorial.lane_profile import PILLAR_KINDS
    from tce.editorial.lane_seeds import LaneItem

    items = [
        LaneItem(
            kind=PILLAR_KINDS[idea["pillar"] - 1],
            key=idea["key"],
            title=idea["title"],
            lesson=f"{idea['lesson']}\n{data['story_word']}{idea['question']}",
            language=data["language"],
            meta={"approved": data["approved"], "length": idea["length"]},
        )
        for idea in data["ideas"]
    ]
    return items + [
        LaneItem(
            kind=PILLAR_KINDS[prompt["pillar"] - 1],
            key=prompt["key"],
            title=prompt["question"][:120],
            lesson=prompt["question"],
            language=data["language"],
            meta={"seed": True, "she_fills_in": True},
        )
        for prompt in data["prompts"]
    ]


def candidate_id(ws: uuid.UUID, key: str) -> uuid.UUID:
    return uuid.uuid5(ws, "pillar-idea:" + key)


def topic_fields(data: dict[str, Any], idea: dict[str, Any], rank: int) -> dict[str, Any]:
    """Her text, word for word. The question that brings back her story is the reason line."""
    from tce.editorial.lane_profile import PROFILES

    gates: dict[str, Any] = {
        gate: {"pass": True, "reason": data["approved"]}
        for gate in PROFILES[data["profile"]].gate_names
    }
    gates["_video_format"] = idea["length"]
    return {
        "title": idea["title"],
        "lesson": idea["lesson"],
        "public_angle": data["why"][str(idea["pillar"])],
        "reasons_to_care": [data["story_word"] + idea["question"]],
        "public_safety_notes": idea.get("note"),
        "gates": gates,
        "rank": rank,
    }


def order(ideas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One idea of each pillar in turn, so the top of the list shows all three."""
    by: dict[int, list[dict[str, Any]]] = {}
    for idea in ideas:
        by.setdefault(idea["pillar"], []).append(idea)
    for rows in by.values():
        rows.sort(key=lambda i: 0 if i.get("first_week") else 1)
    out: list[dict[str, Any]] = []
    for n in range(max(len(rows) for rows in by.values())):
        out += [rows[n] for _p, rows in sorted(by.items()) if n < len(rows)]
    return out


async def write(session: Any, data: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Strategy, evidence, topics and videos a week. The caller commits."""
    from sqlalchemy import select

    from tce.editorial import lineup
    from tce.editorial.common import ORIGIN_SELECTOR, current_week_start, week_bounds
    from tce.editorial.lane_seeds import seed_lane_items
    from tce.editorial.selector import PoolMoment, _citation
    from tce.models.editorial import EvidenceMoment, EvidenceSource, RecordingPacket, TopicCandidate
    from tce.models.editorial_workspace import TopicDecision
    from tce.models.workspace_context import WorkspaceStrategy

    ws = uuid.UUID(data["workspace"])
    now = now or datetime.now(UTC).replace(tzinfo=None)
    row = (
        await session.execute(select(WorkspaceStrategy).where(WorkspaceStrategy.workspace_id == ws))
    ).scalar_one_or_none()
    if row is None:
        session.add(WorkspaceStrategy(workspace_id=ws, markdown=data["strategy"], label="Content pillars"))
    else:
        row.markdown = data["strategy"]
    counts = await seed_lane_items(session, ws, lane_items(data), author=data["author"], now=now)

    rows = (
        await session.execute(
            select(EvidenceMoment, EvidenceSource)
            .join(EvidenceSource, EvidenceSource.id == EvidenceMoment.source_id)
            .where(EvidenceMoment.workspace_id == ws, EvidenceMoment.status == "active")
        )
    ).all()
    moments = {source.external_id: PoolMoment(moment, source, True) for moment, source in rows}
    start, _ = week_bounds(current_week_start())
    topics = {"written": 0, "updated": 0, "kept": 0}
    for rank, idea in enumerate(order(data["ideas"]), start=1):
        fields = topic_fields(data, idea, rank)
        pm = moments[idea["key"]]
        cid = candidate_id(ws, idea["key"])
        topic = await session.get(TopicCandidate, cid)
        if topic is None:
            session.add(TopicCandidate(
                id=cid, workspace_id=ws, week_start=start, moment_ids=[pm.id],
                citations_private=[_citation(pm)], audience="both", rank_score=1.0,
                freshness_role="evergreen", status="proposed", prompt_version=PROMPT_VERSION,
                origin=ORIGIN_SELECTOR, created_at=now, updated_at=now, **fields,
            ))
            topics["written"] += 1
            continue
        touched = (
            topic.status != "proposed"
            or (await session.execute(
                select(TopicDecision.id).where(TopicDecision.candidate_id == cid)
            )).first() is not None
            or (await session.execute(
                select(RecordingPacket.id).where(RecordingPacket.candidate_id == cid)
            )).first() is not None
        )
        if touched or all(getattr(topic, k) == v for k, v in fields.items()):
            topics["kept"] += 1
            continue
        for name, value in fields.items():
            setattr(topic, name, value)
        topic.moment_ids, topic.citations_private = [pm.id], [_citation(pm)]
        topics["updated"] += 1
    await session.flush()
    await lineup.set_videos_per_week(session, ws, data["videos_per_week"])
    return {"evidence": counts, "topics": topics}


def print_plan(data: dict[str, Any]) -> None:
    from tce.editorial.lane_profile import PROFILES

    profile = PROFILES[data["profile"]]
    print(f"workspace {data['workspace']} ({profile.name}, {data['language']})")
    for n, lane in enumerate(profile.lanes[:3], start=1):
        ideas = [i for i in data["ideas"] if i["pillar"] == n]
        prompts = [p for p in data["prompts"] if p["pillar"] == n]
        print(f"\n[{lane.key}] {lane.label}: {len(ideas)} approved ideas, {len(prompts)} prompts")
        for idea in ideas:
            print(f"  {idea['length']:8} {idea['title']}")
    print(f"\nvideos a week: {data['videos_per_week']}")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file")
    parser.add_argument("--apply", action="store_true", help="write (default is a dry run)")
    args = parser.parse_args()
    data = read(args.file)
    print_plan(data)
    if not args.apply:
        print("\ndry run: nothing written (pass --apply to write)")
        return 0
    from tce.db.session import async_session

    async with async_session() as session:
        done = await write(session, data)
        await session.commit()
    print(f"\nwritten: {done}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
