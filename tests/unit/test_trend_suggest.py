"""T-29568: the call knows every trend TCE supports, and TCE keeps trend ideas ready.

Ziv, 16-Dec-2026: the workshop read came back about 80,000 characters and the call
could name only one trend. Every trend now comes from a small read, TCE keeps one idea
ready for each trend he has not decided on, built from what he said on calls with the
facts to confirm, and his yes keeps the idea he heard. The writer is stubbed.
Synthetic values."""

from __future__ import annotations

import asyncio
import json
import types
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.hooks import format_library, formats, library, trend_idea, trend_suggest
from tce.models.editorial import EvidenceMoment, EvidenceSource
from tce.settings import settings

WS = uuid.UUID("00000000-0000-4000-8000-000000029568")
CLIENT = uuid.UUID("00000000-0000-4000-8000-000000029569")
GBB = formats.GOOD_BETTER_BEST
SPOKEN = "11111111-2222-4333-8444-555555555555"
FATHOM = "66666666-2222-4333-8444-555555555555"
OTHER = "77777777-2222-4333-8444-555555555555"


def idea_for(fmt, from_calls=("11111111",)):
    return {
        "pillar": "Build", "topic": "Six qualities of a good AI agent", "existing_topic": True,
        "why": "His ranking has a clear good, better and best.",
        "idea": "Rank three AI agents on the six qualities, good to best.",
        "steps": [{"step": s.id, "line": f"Film {s.label}", "say": f"Line for {s.label}", "asks": "", "icon": ""}
                  for s in fmt.steps],
        "confirm": ["The six qualities, in your order", "Which agent you rank best"],
        "from_calls": list(from_calls) + ["deadbeef"],  # an id it was never given is dropped
        "said": "You ranked AI agents on six qualities.",
    }


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    trend_suggest._RUNNING.clear()
    return tmp_path


def run(coro):
    return asyncio.run(coro)


def stub_writer(monkeypatch, seen, words=None, answer=idea_for):
    async def complete(request):
        seen.append(request)
        fmt = formats.BY_ID[request.idempotency_key.split(":")[2]]
        return types.SimpleNamespace(structured=answer(fmt), text="")

    async def topics(_sm, _ws):
        return ["Six qualities of a good AI agent"]

    async def context(_sm, ws, _title, _topics):
        return {"pillars": ["Build", "Coaching"], "language": "en", "voice": "", "voice_meta": {},
                "recordings": [], "comparisons": [], "audience": "Coaches"}

    async def calls(_sm, _ws, **_kw):
        return words if words is not None else [
            {"id": "11111111", "moment_id": SPOKEN, "on": "2026-12-16", "where": "a talk with TCE",
             "said": "Ranks AI agents on six qualities", "words": "I rank agents on six things"}]

    monkeypatch.setattr(trend_suggest._llm, "complete", complete)
    monkeypatch.setattr(trend_suggest.trend_idea, "recent_topics", topics)
    monkeypatch.setattr(trend_suggest.studio_research, "creator_context", context)
    monkeypatch.setattr(trend_suggest.studio_research, "signals", lambda ws: [])
    monkeypatch.setattr(trend_suggest, "call_words", calls)


# ------------------------------------------------------------------ the compact read


def test_the_overview_names_every_trend_and_is_small(store):
    run(format_library.decide(WS, GBB.id, "want"))
    run(format_library.decide(WS, formats.NEVER_AGAIN.id, "pass"))
    view = trend_suggest.overview(WS)
    assert view["supported"] == len(formats.FORMATS) == len(view["trends"]) >= 12
    assert [t["trend"] for t in view["trends"]] == [f.name for f in formats.FORMATS]
    by_id = {t["trend_id"]: t for t in view["trends"]}
    assert by_id[GBB.id]["decision"] == "want" and by_id[formats.NEVER_AGAIN.id]["decision"] == "pass"
    assert by_id[formats.WHAT_IT_COSTS.id]["decision"] is None
    assert len(json.dumps(view)) < 6000  # the workshop was about 80,000 characters


def test_the_writer_builds_from_his_call_words_and_lists_facts_to_confirm():
    assert "Never quote calls" not in trend_suggest.SYSTEM
    assert "THINGS HE SAID ON CALLS" in trend_suggest.SYSTEM and '"confirm"' in trend_suggest.SYSTEM
    assert "Never invent facts" in trend_suggest.SYSTEM
    schema = trend_suggest.schema(GBB)
    assert {"from_calls", "said", "confirm"} <= set(schema["required"])
    words = [{"id": "11111111", "on": "2026-12-16", "where": "a talk with TCE", "said": "Six qualities", "words": "six"}]
    prompt = trend_suggest.build_prompt(GBB, ["Build"], ["A topic"], {}, [], words)
    assert "THE TREND TCE SUGGESTS TO HIM:" in prompt and "THE TREND HE SAID YES TO" not in prompt
    assert '"id": "11111111"' in prompt and "Six qualities" in prompt
    assert "(none in the last two months)" in trend_suggest.build_prompt(GBB, [], [], {}, [], [])


# ------------------------------------------------------------------ keeping ideas ready


def test_keep_ready_writes_one_idea_per_undecided_trend_from_his_calls(store, monkeypatch):
    seen = []
    stub_writer(monkeypatch, seen)
    run(format_library.decide(WS, GBB.id, "want"))
    run(format_library.decide(WS, formats.NEVER_AGAIN.id, "pass"))
    wrote = run(trend_suggest.keep_ready(None, WS))
    undecided = [f.id for f in formats.FORMATS if f.id not in (GBB.id, formats.NEVER_AGAIN.id)]
    assert wrote == undecided[: trend_suggest.MAX_READY]
    assert {r.job_type for r in seen} == {"trend_suggestion"}
    from tce.llm import queue
    assert queue.job_lane("trend_suggestion") == "batch"  # a person on a call always goes first
    ready = trend_suggest.suggestions(WS)
    assert [s["trend_id"] for s in ready] == wrote
    first = ready[0]["idea"]
    assert [c["id"] for c in first["from_calls"]] == ["11111111"] and first["said"].startswith("You ranked")
    assert first["confirm"] and first["steps"][0]["say"]
    assert trend_suggest.overview(WS)["ideas_ready"] == len(wrote)
    # a second pass a minute later writes nothing: every idea is fresh
    assert run(trend_suggest.keep_ready(None, WS)) == [] and len(seen) == len(wrote)


def test_a_week_old_or_failed_idea_is_written_again_and_a_failure_keeps_the_old_one(store, monkeypatch):
    now = datetime.now(UTC)
    assert trend_suggest.needs_writing(None)
    assert not trend_suggest.needs_writing({"state": "ready", "at": now.isoformat()}, now)
    assert trend_suggest.needs_writing({"state": "ready", "at": (now - timedelta(days=8)).isoformat()}, now)
    assert not trend_suggest.needs_writing({"state": "failed", "at": (now - timedelta(hours=1)).isoformat()}, now)
    assert trend_suggest.needs_writing({"state": "failed", "at": (now - timedelta(hours=7)).isoformat()}, now)
    assert trend_suggest.needs_writing({"state": "writing", "at": (now - timedelta(hours=1)).isoformat()}, now)
    seen = []
    stub_writer(monkeypatch, seen)
    assert run(trend_suggest.write_one(None, WS, GBB.id))["state"] == "ready"
    data = library.read_store(WS)
    data["trend_suggestions"][GBB.id]["at"] = (now - timedelta(days=8)).isoformat()
    library.write_store(WS, data)

    async def broken(request):
        raise RuntimeError("busy")

    monkeypatch.setattr(trend_suggest._llm, "complete", broken)
    got = run(trend_suggest.write_one(None, WS, GBB.id))
    assert got["state"] == "failed" and got["idea"]["topic"] == "Six qualities of a good AI agent"
    assert [s["trend_id"] for s in trend_suggest.suggestions(WS)] == [GBB.id]  # last week's idea still offered


def test_no_call_words_fit_says_so_and_a_yes_meanwhile_wins(store, monkeypatch):
    seen = []
    stub_writer(monkeypatch, seen, words=[], answer=lambda fmt: idea_for(fmt, from_calls=()))
    got = run(trend_suggest.write_one(None, WS, GBB.id))
    assert got["idea"]["from_calls"] == [] and "not a call" in got["idea"]["said"]
    generation = run(trend_suggest._begin(WS, formats.WHAT_IT_COSTS.id))
    run(format_library.decide(WS, formats.WHAT_IT_COSTS.id, "pass"))
    assert run(trend_suggest._save(WS, formats.WHAT_IT_COSTS.id, generation, {"state": "ready"})) is False
    assert formats.WHAT_IT_COSTS.id not in [s["trend_id"] for s in trend_suggest.suggestions(WS)]


def test_only_the_owners_workspace_is_read_and_written(store, monkeypatch):
    seen = []
    stub_writer(monkeypatch, seen)
    assert run(trend_suggest.keep_ready(None, CLIENT)) == [] and seen == []


async def test_call_words_are_his_own_unflagged_and_recent(store, editorial_sessionmaker):
    now = datetime(2026, 12, 16, 12, 0)

    def source(sid, kind, days):
        return EvidenceSource(id=uuid.UUID(sid), workspace_id=WS, source_kind=kind, external_id=sid,
                              occurred_at=now - timedelta(days=days), version_hash="h", payload_private={})

    def moment(sid, speaker, summary, flags=()):
        return EvidenceMoment(id=uuid.uuid4(), workspace_id=WS, source_id=uuid.UUID(sid), source_version_hash="h",
                              excerpt_private=summary + " (words)", lesson_summary=summary, claim_type="quoted",
                              speaker=speaker, sensitivity_flags=list(flags), status="active")

    async with editorial_sessionmaker() as s:
        s.add_all([source(SPOKEN, "spoken_idea", 1), source(FATHOM, "fathom_meeting", 3),
                   source(OTHER, "fathom_meeting", 90)])
        await s.flush()
        s.add_all([moment(SPOKEN, "Ziv", "Ranks AI agents on six qualities"),
                   moment(FATHOM, "Ziv Raviv", "Clients rebook when the price is a plan"),
                   moment(FATHOM, "A client", "A client's own story"),
                   moment(FATHOM, "Ziv Raviv", "Private detail", flags=["client_private"]),
                   moment(OTHER, "Ziv Raviv", "Too old to use")])
        await s.commit()
    words = await trend_suggest.call_words(editorial_sessionmaker, WS, now=now.replace(tzinfo=UTC))
    assert [w["said"] for w in words] == ["Ranks AI agents on six qualities", "Clients rebook when the price is a plan"]
    assert [w["where"] for w in words] == ["a talk with TCE", "a recorded call"]
    assert await trend_suggest.call_words(editorial_sessionmaker, CLIENT, now=now.replace(tzinfo=UTC)) == []


# ------------------------------------------------------------------ the API


def _client(monkeypatch, tasks):
    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks as hooks_router
    from tce.api.routers.editorial import get_editorial_sessionmaker

    async def lineup(_sm, _ws):
        return {"primary": [], "reserve": []}

    async def think(*args):
        tasks.append(("think",) + args)

    async def keep(*args):
        tasks.append(("keep_ready",) + args)

    monkeypatch.setattr(hooks_router, "_lineup", lineup)
    monkeypatch.setattr(hooks_router.trend_idea, "think", think)
    monkeypatch.setattr(hooks_router.trend_suggest, "keep_ready", keep)
    monkeypatch.setattr(hooks_router, "scoped_editor_workspace", lambda key: None)
    app = FastAPI()
    app.include_router(hooks_router.router, prefix="/api/v1")
    app.dependency_overrides[require_private_workspace] = lambda: WS
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: None
    return TestClient(app)


def test_api_trends_lists_all_with_ideas_and_keeps_them_ready(store, monkeypatch):
    seen = []
    stub_writer(monkeypatch, seen)
    run(trend_suggest.write_one(None, WS, formats.WHAT_IT_COSTS.id))
    tasks = []
    client = _client(monkeypatch, tasks)
    body = client.get("/api/v1/hooks/trend-list").json()
    assert body["supported"] == len(formats.FORMATS) and body["ideas_ready"] == 1
    assert [s["trend_id"] for s in body["suggestions"]] == [formats.WHAT_IT_COSTS.id]
    assert [t[0] for t in tasks] == ["keep_ready"]
    ideas = client.get("/api/v1/hooks/trend-ideas").json()
    assert ideas["supported"] == [f.name for f in formats.FORMATS] and ideas["suggestions_ready"] == 1


def test_his_yes_keeps_the_idea_he_heard(store, monkeypatch):
    seen = []
    stub_writer(monkeypatch, seen)
    run(trend_suggest.write_one(None, WS, GBB.id))
    tasks = []
    client = _client(monkeypatch, tasks)
    assert client.post(f"/api/v1/hooks/formats/{GBB.id}/decide", json={"choice": "want"}).status_code == 200
    assert [t[0] for t in tasks] == []  # nothing written again
    ready = trend_idea.ready_ideas(WS)
    assert ready[0]["idea_state"] == "ready" and ready[0]["idea"]["topic"] == "Six qualities of a good AI agent"
    assert ready[0]["idea"]["from_suggestion"] is True and ready[0]["idea"]["at"]
    assert trend_suggest.suggestions(WS) == []  # decided: no longer offered as a suggestion
    # with no idea ready, a yes still has TCE work one out, as before
    client.post(f"/api/v1/hooks/formats/{formats.WHAT_IT_COSTS.id}/decide", json={"choice": "want"})
    assert [t[0] for t in tasks] == ["think"]
