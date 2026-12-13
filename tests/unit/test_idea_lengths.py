"""T-28931. Length is an independent choice across all owner idea entry points."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from tce.api.routers import editorial, editorial_voice
from sqlalchemy import select

from tce.editorial import idea_lane, more_ideas, news_rules, selector
from tce.editorial.common import parse_selection_header
from tce.models.editorial import EvidenceSource, TopicCandidate
from tests.unit.test_editorial_router import client as dashboard_client  # noqa: F401
from tests.unit.test_editorial_router import headers as dashboard_headers
from tests.unit.test_editorial_selector import WEEK as SELECTION_WEEK
from tests.unit.test_editorial_selector import add_moment, fake_llm, raw_candidate  # noqa: F401
from tests.unit.test_idea_lane import client, headers, spoken_llm, wait_done  # noqa: F401
from tests.unit.test_editorial_more_ideas import WEEK, add


def test_new_ideas_and_selection_keep_the_requested_lengths():
    idea = editorial_voice.SpokenIdeaRequest(
        said="Record the calendar trick", idea="Block the times you cannot take bookings", video_format="short",
    )
    assert idea.video_format == "short"
    formats = ["short", "medium"]
    research = editorial_voice.IdeaResearchRequest(type="build", days=120, video_formats=formats)
    assert (research.video_formats, research.type, research.days) == (formats, "build", 120)
    assert editorial.SelectRequest(week_start=WEEK.date(), video_formats=formats).video_formats == formats


async def test_only_matching_reserve_ideas_count_and_become_topics(editorial_sessionmaker, monkeypatch):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)
    await add(sm, ws, "Turn on payment reminders", lesson="Tap the bell to flag overdue invoices.")
    await add(sm, ws, "How to compare calendar settings", lesson="Compare two dates to see why a booking fails.")
    await add(sm, ws, "A story about rebranding", lesson="It took years to move from solo to agency.")
    async with sm() as db:
        formats = ["short", "medium"]
        assert len(await more_ideas.available(db, ws, video_formats=formats)) == 2
        result = await more_ideas.offer_more(db, ws, video_formats=formats)
        assert {r["video_format"] for r in result["candidates"]} == set(formats)
        assert result["remaining"] == 0
        assert [row.title for row in await more_ideas.available(db, ws)] == ["A story about rebranding"]


async def test_find_short_or_medium_only_and_preserve_other_topics(
    editorial_sessionmaker, monkeypatch, fake_llm,
):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)
    async with sm() as db:
        m = [await add_moment(db, ws) for _ in range(3)]
    old = await add(sm, ws, "Already in review", lesson="Keep the owner's edits.", status="proposed",
                    origin="selector", week=SELECTION_WEEK)
    fake_llm["response"]["candidates"] = [
        raw_candidate([m[0].id], video_format="short"),
        raw_candidate([m[1].id], title="Compare two price proposals", video_format="medium",
                      lesson="Explain the higher quote using a worked example."),
        raw_candidate([m[2].id], title="The founding story", video_format="regular"),
    ]
    result = await selector.select_candidates(sm, ws, SELECTION_WEEK, video_formats=["short", "medium"])
    assert result.status == "complete" and result.superseded == 0
    assert {c["video_format"] for c in result.candidates} == {"short", "medium"}
    assert result.rejected[0]["code"] == "wrong_video_length"
    request = fake_llm["calls"][0]
    schema = request.output_schema["properties"]["candidates"]["items"]
    assert schema["properties"]["video_format"]["enum"] == ["short", "medium"]
    assert "video_format" in schema["required"]
    assert "10-20 seconds" in request.system and "30-60 seconds" in request.system
    assert "2-3 minutes" not in request.system
    assert parse_selection_header(request.messages[0]["content"])["video_formats"] == ["short", "medium"]
    assert "video_format" not in selector.OWNER_OUTPUT_SCHEMA["properties"]["candidates"]["items"]["properties"]
    async with sm() as db:
        assert (await db.get(TopicCandidate, old.id)).status == "proposed"
        for candidate in result.candidates:
            row = await db.get(TopicCandidate, uuid.UUID(candidate["id"]))
            assert row.gates["_video_format"] == candidate["video_format"]
    fake_llm["response"]["candidates"] = []
    await selector.select_candidates(sm, ws, SELECTION_WEEK)
    async with sm() as db:
        for candidate in result.candidates:
            assert (await db.get(TopicCandidate, uuid.UUID(candidate["id"]))).status == "proposed"


async def test_spoken_idea_keeps_chosen_length_before_script_starts(
    client, editorial_sessionmaker, spoken_llm, monkeypatch,
):
    ws = uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)
    started = []

    async def script(sm, workspace, cid, *, by):
        async with sm() as db:
            started.append((await db.get(TopicCandidate, cid)).gates["_video_format"])
        return True

    monkeypatch.setattr(idea_lane, "_start_script", script)
    response = await client.post("/api/v1/editorial/spoken-idea", headers=headers(ws), json={
        "said": "Show how I quote coaching projects.", "idea": "Price the outcome.",
        "video_format": "medium", "write_script": True,
    })
    assert response.status_code == 202, response.text
    run = await wait_done(client, ws, response.json()["run_id"])
    assert run["result"]["video_format"] == "medium"
    assert started == ["medium"]
    async with editorial_sessionmaker() as db:
        source = await db.scalar(select(EvidenceSource).where(EvidenceSource.workspace_id == ws))
        assert source.meta["video_format"] == "medium"


async def test_rehearsal_and_bad_length_do_not_start_work(client, monkeypatch):
    ws = uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)
    url = "/api/v1/editorial/idea-research"
    body = {"type": "coaching", "video_formats": ["short", "medium"], "rehearsal": True}
    res = await client.post(url, headers=headers(ws), json=body)
    assert res.status_code == 202 and res.json()["video_formats"] == body["video_formats"]
    run = await wait_done(client, ws, res.json()["run_id"])
    assert "short or medium" in run["said"] and run["result"]["rehearsal"]
    assert (await client.post(url, headers=headers(uuid.uuid4()), json=body)).status_code == 404
    bad = {**body, "video_formats": ["short", "unknown"]}
    assert (await client.post(url, headers=headers(ws), json=bad)).status_code == 422


async def test_reserve_count_and_promotion_have_identical_filters(
    dashboard_client, editorial_sessionmaker, monkeypatch,
):
    ws = uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)
    await add(editorial_sessionmaker, ws, "Hide the extra button")
    await add(editorial_sessionmaker, ws, "The story behind the first contract")
    url = "/api/v1/editorial/more-ideas"
    scope = dashboard_headers(ws)
    status = await dashboard_client.get(url + "?video_formats=short,medium", headers=scope)
    assert status.json()["available"] == 1
    response = await dashboard_client.post(url, headers=scope, json={"video_formats": ["short", "medium"]})
    assert response.status_code == 200
    assert response.json()["candidates"][0]["video_format"] == "short"
    assert response.json()["remaining"] == 0
    status = await dashboard_client.get(url + "?video_formats=regular", headers=scope)
    assert status.json()["available"] == 1


async def test_source_search_combines_length_and_call_filter(
    client, editorial_sessionmaker, monkeypatch, fake_llm,
):
    ws = uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)

    async def silent(*args):
        return None

    monkeypatch.setattr(idea_lane, "_tell_his_phone", silent)
    async with editorial_sessionmaker() as db:
        call = await add_moment(db, ws, occurred_at=datetime.now(UTC).replace(tzinfo=None))
        build = await add_moment(db, ws, occurred_at=datetime.now(UTC).replace(tzinfo=None), source_kind="github_commit_group")
    fake_llm["response"]["candidates"] = [raw_candidate([call.id], video_format="medium")]
    response = await client.post("/api/v1/editorial/idea-research", headers=headers(ws), json={
        "type": "coaching", "days": 7, "count": 2, "video_formats": ["short", "medium"],
    })
    assert response.status_code == 202
    run = await wait_done(client, ws, response.json()["run_id"])
    assert run["result"]["ideas"][0]["video_format"] == "medium"
    assert "medium" in run["said"]
    request = fake_llm["calls"][0]
    header = parse_selection_header(request.messages[0]["content"])
    assert header["video_formats"] == ["short", "medium"] and header["scoped"]
    assert header["moment_ids"] == [str(call.id)] and str(build.id) not in header["moment_ids"]


async def test_weekly_recovery_after_interrupted_spoken_idea_preserves_length(
    editorial_sessionmaker, monkeypatch, fake_llm,
):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    monkeypatch.setattr(news_rules, "owner_policy", lambda w: w == ws)
    async with sm() as db:
        _, moment = await idea_lane.record_spoken_idea(
            db, ws, run_id=uuid.uuid4(), said="Show what coaching clients buy.",
            idea="Price the outcome.", video_format="regular", now=SELECTION_WEEK.replace(hour=12),
        )
        await db.commit()
    fake_llm["response"]["candidates"] = [raw_candidate([moment.id])]
    result = await selector.select_candidates(sm, ws, SELECTION_WEEK)
    assert result.candidates[0]["video_format"] == "regular"
    assert "creator_video_length" in fake_llm["calls"][0].messages[0]["content"]
