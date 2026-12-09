"""New ideas from a call: a spoken idea and a research run, both through the gates.

Synthetic fixtures only. Nothing here constructs a TopicCandidate outside the
selector; test_no_ungated_topic_source.py checks that for the whole tree.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select

import tce.llm
from tce.api.routers import editorial as editorial_router
from tce.api.routers import editorial_voice
from tce.editorial import idea_lane
from tce.editorial import status as job_status
from tce.editorial.common import current_week_start
from tce.llm import LLMResult
from tce.models.editorial import REJECTION_GATES, EvidenceMoment, EvidenceSource, TopicCandidate
from tce.models.news import NewsAnchor, NewsItem
from tce.settings import settings

KEY = "synthetic-test-key"


def gates(fail: str | None = None) -> dict:
    out = {g: {"pass": True, "reason": f"synthetic reason for {g}"} for g in REJECTION_GATES}
    if fail:
        out[fail] = {"pass": False, "reason": "not something a coach would act on"}
    return out


@pytest.fixture
def spoken_llm(monkeypatch, editorial_sessionmaker):
    """The selector's model, answering with a candidate that cites the spoken moment."""
    state: dict = {"calls": 0, "fail_gate": None}

    async def fake_complete(req, *, wait_timeout_s=None):
        state["calls"] += 1
        async with editorial_sessionmaker() as s:
            ids = (
                await s.execute(
                    select(EvidenceMoment.id)
                    .join(EvidenceSource, EvidenceSource.id == EvidenceMoment.source_id)
                    .where(EvidenceSource.source_kind == idea_lane.SPOKEN_KIND)
                )
            ).scalars().all()
        cand = {
            "moment_ids": [str(i) for i in ids],
            "title": "Price the outcome, not the hours",
            "lesson": "Coaches who quote hours cap their own income.",
            "audience": "coaches",
            "reasons_to_care": ["raises the price ceiling"],
            "public_angle": "What a client is really buying.",
            "public_safety_notes": "",
            "gates": gates(state["fail_gate"]),
            "freshness_role": "evergreen",
            "scores": {"owner_relevance": 4, "useful_lesson": 4, "support_strength": 3},
        }
        return LLMResult(
            job_id=uuid.uuid4(), text="",
            structured={"candidates": [cand], "rejections": []}, model="claude-opus-5",
        )

    monkeypatch.setattr(tce.llm, "complete", fake_complete)
    return state


@pytest.fixture
async def client(editorial_sessionmaker, monkeypatch):
    monkeypatch.setattr(settings, "private_access_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", "")
    job_status.clear()
    app = FastAPI()
    app.include_router(editorial_voice.router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: (
        editorial_sessionmaker
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    job_status.clear()


def headers(ws) -> dict:
    return {"Authorization": f"Bearer {KEY}", "X-Workspace-Id": str(ws)}


async def wait_done(client, ws, run_id) -> dict:
    for _ in range(100):
        r = await client.get(f"/api/v1/editorial/idea-runs/{run_id}", headers=headers(ws))
        assert r.status_code == 200, r.text
        if r.json()["state"] != "running":
            return r.json()
        await asyncio.sleep(0.02)
    raise AssertionError("idea run never finished")


async def add_proposed(sm, ws, title="Already on the week") -> TopicCandidate:
    week = current_week_start()
    async with sm() as s:
        c = TopicCandidate(
            workspace_id=ws, week_start=datetime(week.year, week.month, week.day),
            moment_ids=[str(uuid.uuid4())], title=title, lesson="l", audience="coaches",
            public_angle="a", gates={}, status="proposed", rank=1,
        )
        s.add(c)
        await s.commit()
        return c


async def test_spoken_idea_passes_the_gates_and_keeps_the_week(
    client, editorial_sessionmaker, spoken_llm, monkeypatch
):
    ws = uuid.uuid4()
    other = await add_proposed(editorial_sessionmaker, ws)
    started: list = []

    async def fake_run_packet(sm, w, cid, resume_job_id=None, **kw):
        started.append(cid)
        job_status.update(w, "packet", str(cid), state="done")

    monkeypatch.setattr(editorial_router, "_run_packet", fake_run_packet)

    r = await client.post(
        "/api/v1/editorial/spoken-idea",
        json={
            "said": "I want a video about why coaches should stop selling hours",
            "idea": "Coaches should price the outcome, not the hours",
            "write_script": True,
        },
        headers=headers(ws),
    )
    assert r.status_code == 202, r.text
    run = await wait_done(client, ws, r.json()["run_id"])
    assert run["state"] == "done", run
    assert run["result"]["saved"] is True
    assert run["said"].startswith('is saved as "Price the outcome, not the hours"')
    assert "script is being written" in run["said"]
    await asyncio.sleep(0.05)
    assert [str(c) for c in started] == [run["result"]["candidate_id"]]

    async with editorial_sessionmaker() as s:
        rows = (
            await s.execute(select(TopicCandidate).where(TopicCandidate.workspace_id == ws))
        ).scalars().all()
        src = (
            await s.execute(
                select(EvidenceSource).where(EvidenceSource.source_kind == idea_lane.SPOKEN_KIND)
            )
        ).scalar_one()
    proposed = {r.title: r for r in rows if r.status == "proposed"}
    assert set(proposed) == {"Already on the week", "Price the outcome, not the hours"}
    assert proposed["Already on the week"].id == other.id
    assert "said on a call" in proposed["Price the outcome, not the hours"].editor_notes
    assert src.payload_private["said"].startswith("I want a video about why coaches")


async def test_spoken_idea_that_fails_a_gate_is_not_saved(
    client, editorial_sessionmaker, spoken_llm
):
    ws = uuid.uuid4()
    gate = REJECTION_GATES[0]
    spoken_llm["fail_gate"] = gate
    r = await client.post(
        "/api/v1/editorial/spoken-idea",
        json={"said": "a video about the new VC funding round", "idea": "Funding news",
              "write_script": True},
        headers=headers(ws),
    )
    run = await wait_done(client, ws, r.json()["run_id"])
    assert run["result"]["saved"] is False
    assert run["said"].startswith("was not saved. It did not pass the")
    async with editorial_sessionmaker() as s:
        rows = (
            await s.execute(select(TopicCandidate).where(TopicCandidate.workspace_id == ws))
        ).scalars().all()
    assert [r.status for r in rows] == ["rejected"]


async def test_unknown_run_is_404(client):
    r = await client.get(
        f"/api/v1/editorial/idea-runs/{uuid.uuid4()}", headers=headers(uuid.uuid4())
    )
    assert r.status_code == 404


class FakeSearch:
    def __init__(self, hits, api_key="k"):
        self.api_key = api_key
        self.hits = hits
        self.queries: list[str] = []

    async def search(self, query, count=10, freshness=None, *, raise_errors=False):
        self.queries.append(query)
        return self.hits


async def test_research_skips_news_sites_and_spends_no_model_call_without_an_anchor(
    editorial_sessionmaker, monkeypatch
):
    ws = uuid.uuid4()
    calls: list = []

    async def no_llm(req, *, wait_timeout_s=None):
        calls.append(req)
        raise AssertionError("no model call expected")

    fetched: list[str] = []

    async def fetch_text(url):
        fetched.append(url)
        return {"title": "A vendor page", "body_text": "Nothing that matches any anchor at all."}

    search = FakeSearch([
        {"url": "https://techcrunch.com/2026/09/some-funding-story"},
        {"url": "https://vendor.example/announcing-a-thing"},
    ])
    run_id = uuid.uuid4()
    job_status.start(ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting")
    await idea_lane.run_idea_research(
        editorial_sessionmaker, ws, run_id, topic="pricing for coaches",
        search=search, fetch_text=fetch_text, complete=no_llm,
    )
    run = job_status.get(ws, idea_lane.KIND_RESEARCH, str(run_id))
    assert run["state"] == "done", run
    assert search.queries == ["pricing for coaches"]
    assert fetched == ["https://vendor.example/announcing-a-thing"]
    assert run["result"]["counts"]["news_sites_skipped"] == 1
    assert run["result"]["counts"]["no_match"] == 1
    assert "No new idea" in run["said"]
    assert calls == []
    async with editorial_sessionmaker() as s:
        assert (
            await s.execute(select(TopicCandidate).where(TopicCandidate.workspace_id == ws))
        ).scalars().all() == []
        items = (
            (await s.execute(select(NewsItem).where(NewsItem.workspace_id == ws))).scalars().all()
        )
    assert [i.prefilter_reason for i in items] == ["no_anchor"]


async def test_research_without_a_search_key_says_so(editorial_sessionmaker):
    ws = uuid.uuid4()
    run_id = uuid.uuid4()
    job_status.start(ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting")
    await idea_lane.run_idea_research(
        editorial_sessionmaker, ws, run_id, topic="anything", search=FakeSearch([], api_key=""),
    )
    run = job_status.get(ws, idea_lane.KIND_RESEARCH, str(run_id))
    assert run["state"] == "done"
    assert run["said"].startswith("could not search: web search is not set up")
    assert run["result"]["web_status"] == "no_key"


async def _his_recent_call(s, ws, lesson, excerpt="x"):
    src = EvidenceSource(
        workspace_id=ws, source_kind="fathom_meeting", external_id=str(uuid.uuid4()),
        title="call", occurred_at=idea_lane._now(), version_hash="a" * 64,
        fetch_status="ok", payload_private={}, meta={},
    )
    s.add(src)
    await s.flush()
    s.add(EvidenceMoment(
        workspace_id=ws, source_id=src.id, source_version_hash="a" * 64,
        excerpt_private=excerpt, lesson_summary=lesson,
        claim_type="paraphrased", sensitivity_flags=[], status="active",
    ))


def _vendor(ws, term, weight=1.0):
    return NewsAnchor(
        workspace_id=ws, kind="vendor", term=term, normalized_term=term.casefold(),
        origin_kind="manual", weight=weight, active=True,
    )


# 15-Oct (T-fa0f): three surprise-me hunts searched his raw lesson sentences
# ("Ziv turned down a finished piece that had passed every automated check...")
# and all nine pages they found were rejected as vendor how-to blogs.
async def test_surprise_me_searches_news_about_his_vendors_not_his_lessons(editorial_sessionmaker):
    ws = uuid.uuid4()
    lesson = "Ziv turned down a finished piece that had passed every automated check"
    async with editorial_sessionmaker() as s:
        await _his_recent_call(s, ws, lesson, excerpt="we moved the leads into 17hats last week")
        s.add_all([_vendor(ws, "stripe", 2.0), _vendor(ws, "17hats"), _vendor(ws, "twilio"),
                   _vendor(ws, "zoho")])
        await s.commit()
        queries = await idea_lane.seed_queries(s, ws)
    assert len(queries) == idea_lane.SEED_QUERIES
    # The vendor his own call mentioned leads; the rest are his other vendors.
    assert queries[0] == "17hats new feature"
    assert len(set(queries)) == len(queries)
    assert all(q.endswith(" new feature") for q in queries)
    # Nothing of the call itself goes out as search text.
    for q in queries:
        assert "Ziv" not in q and "finished piece" not in q and "leads" not in q


async def test_surprise_me_rotates_his_other_vendors_by_day(editorial_sessionmaker):
    ws = uuid.uuid4()
    async with editorial_sessionmaker() as s:
        await _his_recent_call(s, ws, "Follow up within a day of the demo call")
        s.add_all([_vendor(ws, t) for t in ("dubsado", "freshdesk", "retell", "stripe", "twilio")])
        await s.commit()
        day = idea_lane._now()
        one = await idea_lane.seed_queries(s, ws, now=day)
        two = await idea_lane.seed_queries(s, ws, now=day + timedelta(days=1))
    assert one != two
    assert len(one) == len(two) == idea_lane.SEED_QUERIES


async def test_surprise_me_with_no_recent_work_falls_back_to_the_lane(editorial_sessionmaker):
    ws = uuid.uuid4()
    async with editorial_sessionmaker() as s:
        s.add(_vendor(ws, "stripe"))
        await s.commit()
        assert await idea_lane.seed_queries(s, ws) == []


# ---------------------------------------------------------------------------
# 27-Sep: "use talk to tce to ask it to research new topics, decide how many,
# choose a specific type of videos and be updated when its done"


async def _source(s, ws, kind, ext):
    src = EvidenceSource(
        workspace_id=ws, source_kind=kind, external_id=ext, title=f"{kind} {ext}",
        occurred_at=idea_lane._now(), version_hash="b" * 64, fetch_status="ok",
        payload_private={}, meta={},
    )
    s.add(src)
    await s.flush()
    return src


async def _commit_at(s, ws, ext, days_ago, *, extracted=True):
    src = EvidenceSource(
        workspace_id=ws, source_kind="github_commit_group", external_id=ext, title=f"commits {ext}",
        occurred_at=idea_lane._now() - timedelta(days=days_ago), version_hash="b" * 64,
        fetch_status="ok", payload_private={}, meta={},
    )
    s.add(src)
    await s.flush()
    if extracted:
        s.add(EvidenceMoment(
            workspace_id=ws, source_id=src.id, source_version_hash=src.version_hash,
            excerpt_private="Synthetic commit evidence.", lesson_summary="Synthetic lesson",
            claim_type="paraphrased", sensitivity_flags=[], status="active",
        ))
    return src


async def _build_run(sm, ws, monkeypatch, days):
    from types import SimpleNamespace

    from tce.editorial import selector

    seen: dict = {}

    async def fake_select(sm_, w, week, **kw):
        seen.update(kw)
        return SimpleNamespace(status="complete", detail="", rejected=[], candidates=[])

    monkeypatch.setattr(selector, "select_candidates", fake_select)
    run_id = uuid.uuid4()
    job_status.start(ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting")
    await idea_lane.run_idea_research(sm, ws, run_id, topic=None, count=5, kind="build", days=days)
    return seen, job_status.get(ws, idea_lane.KIND_RESEARCH, str(run_id))


async def test_build_ideas_read_the_whole_window_he_asked_for_not_the_newest_day(
    editorial_sessionmaker, monkeypatch
):
    """T-27536, 4-Dec: "last three months of commits" came back as 60 days, and the
    read took only the newest 60 commit groups (about one day of his commits)."""
    ws = uuid.uuid4()
    by_id = {}
    async with editorial_sessionmaker() as s:
        # 200 groups across 100 days: busier than the cap, like his real ~70 a day.
        for n in range(200):
            src = await _commit_at(s, ws, f"g{n}", n * 0.5)
            by_id[src.id] = n * 0.5
        # Recorded today but committed 120 days ago: outside a 90-day window.
        old = await _commit_at(s, ws, "old", 120)
        await s.commit()
    seen, run = await _build_run(editorial_sessionmaker, ws, monkeypatch, 90)
    assert run["state"] == "done", run
    ids = seen["source_ids"]
    assert len(ids) == idea_lane.MAX_SOURCES_READ
    assert old.id not in ids, "the window is when he committed"
    ages = sorted(by_id[i] for i in ids)
    assert ages[0] <= 3, "still reads his newest work"
    assert ages[-1] >= 80, f"reaches back across the 90 days, oldest read was {ages[-1]} days"
    # Every third of the window is read, not just the newest.
    assert all(any(lo <= a < lo + 30 for a in ages) for lo in (0, 30, 60))
    assert "last 90 days" in run["said"], run["said"]
    assert "60 days" not in run["said"]
    assert "of your 180" in run["said"], "says how many were there and how many it read"


async def test_build_ideas_window_reaches_the_300_day_portfolio(
    editorial_sessionmaker, monkeypatch
):
    """Ziv, 5-Dec: "I need it to be 180 days." Past that it says so, never quietly."""
    ws = uuid.uuid4()
    async with editorial_sessionmaker() as s:
        await _commit_at(s, ws, "a", 1)
        await _commit_at(s, ws, "b", 170)
        await _commit_at(s, ws, "older product", 250)
        await s.commit()
    seen, run = await _build_run(editorial_sessionmaker, ws, monkeypatch, 180)
    assert len(seen["source_ids"]) == 2 and "last 180 days" in run["said"], run["said"]
    seen, run = await _build_run(editorial_sessionmaker, ws, monkeypatch, 365)
    assert len(seen["source_ids"]) == 3
    assert "last 300 days" in run["said"] and "furthest" in run["said"], run["said"]
    assert idea_lane.MAX_DAYS == 180


async def test_coaching_topics_come_from_his_recent_calls_in_the_number_he_chose(
    editorial_sessionmaker, monkeypatch
):
    from types import SimpleNamespace

    from tce.editorial import selector
    from tce.models.editorial_workspace import NotificationEvent

    ws = uuid.uuid4()
    async with editorial_sessionmaker() as s:
        call = await _source(s, ws, "fathom_meeting", "c1")
        await _source(s, ws, "github_commit_group", "g1")
        await s.commit()
    seen: dict = {}

    async def fake_select(sm, w, week, **kw):
        seen.update(kw)
        return SimpleNamespace(status="complete", detail="", rejected=[], candidates=[
            {"id": str(uuid.uuid4()), "title": f"Idea {n}"} for n in range(1, 3)
        ])

    monkeypatch.setattr(selector, "select_candidates", fake_select)
    run_id = uuid.uuid4()
    job_status.start(ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting")
    await idea_lane.run_idea_research(editorial_sessionmaker, ws, run_id, topic=None, count=5,
                                      kind="coaching", days=14)
    run = job_status.get(ws, idea_lane.KIND_RESEARCH, str(run_id))
    assert run["state"] == "done", run
    assert seen["max_candidates"] == 5 and seen["adds_only"] is True
    assert seen["source_ids"] == [call.id], "coaching reads his calls, not his commits"
    assert '"Idea 1"' in run["said"] and '"Idea 2"' in run["said"]
    assert "last 14 days" in run["said"], "his window, said back to him"
    # Closed the app? The topics are on his list, and his phone is told.
    async with editorial_sessionmaker() as s:
        events = (await s.execute(select(NotificationEvent).where(NotificationEvent.workspace_id == ws))).scalars().all()
    assert [(e.kind, e.path) for e in events] == [("new_topics", "/topics")]
    assert "2 new coaching topics" in events[0].title


async def test_a_bigger_number_reads_more_pages(editorial_sessionmaker):
    ws = uuid.uuid4()
    fetched: list[str] = []

    async def fetch_text(url):
        fetched.append(url)
        return {"title": "t", "body_text": "nothing that matches"}

    search = FakeSearch([{"url": f"https://vendor{n}.example/a"} for n in range(40)])
    run_id = uuid.uuid4()
    job_status.start(ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting")
    await idea_lane.run_idea_research(editorial_sessionmaker, ws, run_id, topic="pricing",
                                      count=8, kind="news", search=search, fetch_text=fetch_text)
    assert len(fetched) == idea_lane.pages_for(8) > idea_lane.pages_for(3)


# ---------------------------------------------------------------------------
# 27-Oct (T-fa0f): the nightly voice test call says an idea and asks for a hunt
# the way he does. The real paths keep evidence, ask the model, save topics,
# start scripts and buzz his phone, and a hunt finishes after the call hung up,
# so a test call could never tidy up. A rehearsal reads and keeps nothing.


def _no_buzz(monkeypatch) -> list:
    from tce.editorial import notify

    buzzed: list = []

    async def record_event(*a, **kw):
        buzzed.append(kw or a)
        raise AssertionError("a rehearsal never reaches his phone")

    monkeypatch.setattr(notify, "record_event", record_event)
    return buzzed


async def _nothing_kept(sm, ws) -> None:
    async with sm() as s:
        for model in (EvidenceSource, EvidenceMoment, TopicCandidate, NewsItem):
            rows = (await s.execute(select(model).where(model.workspace_id == ws))).scalars().all()
            assert rows == [], f"a rehearsal kept a {model.__name__}"


async def test_a_rehearsed_spoken_idea_is_heard_and_nothing_is_kept_or_checked(
    client, editorial_sessionmaker, spoken_llm, monkeypatch
):
    ws = uuid.uuid4()
    buzzed = _no_buzz(monkeypatch)
    started: list = []

    async def fake_run_packet(sm, w, cid, resume_job_id=None, **kw):
        started.append(cid)

    monkeypatch.setattr(editorial_router, "_run_packet", fake_run_packet)
    r = await client.post(
        "/api/v1/editorial/spoken-idea",
        json={"said": "I want a video about pricing the outcome", "idea": "Price the outcome",
              "write_script": True, "rehearsal": True},
        headers=headers(ws),
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["rehearsal"] is True and body["state"] == "done"
    run = await wait_done(client, ws, body["run_id"])
    assert run["state"] == "done"
    assert run["result"] == {"saved": False, "rehearsal": True}
    assert run["said"].startswith('was heard as "Price the outcome". This was a rehearsal')
    await asyncio.sleep(0.05)
    assert spoken_llm["calls"] == 0, "a rehearsal asks no model"
    assert started == [] and buzzed == []
    await _nothing_kept(editorial_sessionmaker, ws)


async def test_a_rehearsed_hunt_reads_where_it_would_start_and_searches_nothing(
    client, editorial_sessionmaker, monkeypatch
):
    from tce.services import web_search

    ws = uuid.uuid4()
    buzzed = _no_buzz(monkeypatch)
    async with editorial_sessionmaker() as s:
        await _his_recent_call(s, ws, "Follow up within a day", excerpt="we moved it into 17hats")
        s.add_all([_vendor(ws, "17hats"), _vendor(ws, "stripe"), _vendor(ws, "twilio")])
        await s.commit()
        expected = await idea_lane.seed_queries(s, ws)

    def no_search(*a, **kw):
        raise AssertionError("a rehearsal never searches the web")

    async def no_llm(*a, **kw):
        raise AssertionError("a rehearsal asks no model")

    monkeypatch.setattr(web_search, "WebSearchService", no_search)
    monkeypatch.setattr(tce.llm, "complete", no_llm)
    r = await client.post(
        "/api/v1/editorial/idea-research", json={"count": 3, "rehearsal": True},
        headers=headers(ws),
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["rehearsal"] is True and body["state"] == "done"
    assert body["would"]["queries"] == expected and expected[0] == "17hats new feature"
    run = await wait_done(client, ws, body["run_id"])
    assert run["state"] == "done"
    assert run["result"]["rehearsal"] is True and run["result"]["ideas"] == []
    assert run["said"].startswith('would search the web for "17hats new feature"')
    assert run["said"].endswith(idea_lane.REHEARSAL_SAID)
    assert "nothing was kept, searched or sent to your phone" in run["said"]
    assert buzzed == []
    async with editorial_sessionmaker() as s:
        for model in (TopicCandidate, NewsItem):
            rows = (await s.execute(select(model).where(model.workspace_id == ws))).scalars().all()
            assert rows == [], f"a rehearsal kept a {model.__name__}"


async def test_a_rehearsed_coaching_hunt_counts_his_calls_and_picks_nothing(
    client, editorial_sessionmaker, monkeypatch
):
    from tce.editorial import selector

    ws = uuid.uuid4()
    buzzed = _no_buzz(monkeypatch)
    async with editorial_sessionmaker() as s:
        await _source(s, ws, "fathom_meeting", "c1")
        await _source(s, ws, "fathom_meeting", "c2")
        await _source(s, ws, "github_commit_group", "g1")
        await s.commit()

    async def no_select(*a, **kw):
        raise AssertionError("a rehearsal never runs the four checks")

    monkeypatch.setattr(selector, "select_candidates", no_select)
    r = await client.post(
        "/api/v1/editorial/idea-research",
        json={"count": 2, "type": "coaching", "days": 14, "rehearsal": True},
        headers=headers(ws),
    )
    assert r.status_code == 202, r.text
    assert r.json()["would"] == {"sources": 2}
    run = await wait_done(client, ws, r.json()["run_id"])
    assert run["said"].startswith("would read 2 of your calls from the last 14 days.")
    assert buzzed == []
    async with editorial_sessionmaker() as s:
        assert (
            await s.execute(select(TopicCandidate).where(TopicCandidate.workspace_id == ws))
        ).scalars().all() == []


async def test_the_test_call_can_ask_whether_rehearsal_is_honoured(client):
    r = await client.get("/api/v1/editorial/rehearsal", headers=headers(uuid.uuid4()))
    assert r.status_code == 200, r.text
    assert r.json()["rehearsal"] is True
    assert set(r.json()["tools"]) == {"tce_new_idea", "tce_find_ideas"}
    assert (await client.get("/api/v1/editorial/rehearsal")).status_code in (401, 403)


def test_the_live_call_seat_never_rehearses():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for name in ("tce.json", "tce-brief.md"):
        assert "REHEARSAL" not in (root / "deploy" / "voice-seat" / name).read_text().upper()


async def test_a_rehearsed_empty_idea_is_refused_like_a_real_one(client, editorial_sessionmaker):
    ws = uuid.uuid4()
    for rehearsal in (True, False):
        r = await client.post(
            "/api/v1/editorial/spoken-idea",
            json={"said": "    ", "idea": "Price the outcome", "rehearsal": rehearsal},
            headers=headers(ws),
        )
        assert r.status_code == 422, (rehearsal, r.text)
        assert "an idea needs his words" in r.text
    await _nothing_kept(editorial_sessionmaker, ws)
