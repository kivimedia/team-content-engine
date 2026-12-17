"""Choosing a topic for the week starts its script (Ziv, 15-Dec-2026, T-29309).

"As soon as I approve some idea, scripting should start automatically." Good / Put
in this week starts the script the Write script button would, at the length already
planned for the topic; a topic with a script, or one on its way, gets no second one;
a client workspace still asks itself; the tick starts chosen topics that never had
one asked for, a few at a time, and never retries one that failed.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from tce.api.routers import editorial as editorial_router
from tce.editorial import auto_script
from tce.editorial import status as job_status
from tce.editorial.packets import PacketOutcome
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.settings import settings

from tests.unit.test_editorial_workspace_router import add_candidate, client, headers  # noqa: F401


@pytest.fixture
def owner_ws(monkeypatch):
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    monkeypatch.setattr(settings, "editorial_auto_script", True)
    # Never await another test's tasks on this test's loop.
    monkeypatch.setattr(auto_script, "_BACKGROUND", set())
    monkeypatch.setattr(auto_script, "_AUTO", set())
    job_status.clear()
    yield ws
    job_status.clear()


@pytest.fixture
def built(monkeypatch, editorial_sessionmaker):
    """Stands in for the subscription job: records each script asked for and the
    length the topic carried when its writing started."""
    calls: list[dict] = []

    async def fake_build(sm, ws, cid, **kw):
        async with sm() as s:
            cand = await s.get(TopicCandidate, cid)
            length = (cand.gates or {}).get("_video_format")
        calls.append({"cid": cid, "resume": kw.get("resume_job_id"), "length": length})
        return PacketOutcome(status="failed", detail="stand-in")

    monkeypatch.setattr(editorial_router, "build_packet", fake_build)
    return calls


async def _settle():
    if auto_script._BACKGROUND:
        await asyncio.gather(*list(auto_script._BACKGROUND))


async def _decide(client, ws, cid, decision="this_week"):  # noqa: F811
    r = await client.post(
        f"/api/v1/editorial/topics/{cid}/decide", json={"decision": decision}, headers=headers(ws)
    )
    assert r.status_code == 200, r.text
    return r.json()


async def test_good_starts_the_script_at_its_planned_length(
    client, editorial_sessionmaker, owner_ws, built  # noqa: F811
):
    cid = await add_candidate(editorial_sessionmaker, owner_ws, "Price the outcome")
    async with editorial_sessionmaker() as s:
        cand = await s.get(TopicCandidate, cid)
        cand.gates = {**cand.gates, "_video_format": "short"}
        await s.commit()

    body = await _decide(client, owner_ws, cid)
    assert body["script_started"] is True
    assert body["decision"] == "this_week" and body["added_to_week"] is True
    await _settle()
    assert built == [{"cid": cid, "resume": None, "length": "short"}]
    entry = job_status.get(owner_ws, "packet", str(cid))
    assert entry["started_by"] == "chosen:ziv"


async def test_choosing_again_while_it_is_written_starts_nothing_new(
    client, editorial_sessionmaker, owner_ws, built, monkeypatch  # noqa: F811
):
    cid = await add_candidate(editorial_sessionmaker, owner_ws, "One script only")
    gate = asyncio.Event()

    async def slow_build(sm, ws, c, **kw):
        built.append({"cid": c})
        await gate.wait()
        return PacketOutcome(status="failed", detail="stand-in")

    monkeypatch.setattr(editorial_router, "build_packet", slow_build)
    first = await _decide(client, owner_ws, cid)
    await asyncio.sleep(0)
    second = await _decide(client, owner_ws, cid)
    assert first["script_started"] is True
    assert second["script_started"] is False
    gate.set()
    await _settle()
    assert len(built) == 1


async def test_a_topic_with_a_script_is_left_alone(
    client, editorial_sessionmaker, owner_ws, built  # noqa: F811
):
    cid = await add_candidate(editorial_sessionmaker, owner_ws, "Already scripted")
    async with editorial_sessionmaker() as s:
        s.add(RecordingPacket(
            workspace_id=owner_ws, candidate_id=cid, version=1, bullets=["A"],
            script_phrases=["A line."], status="ready", citations_private=[], public_safety={},
        ))
        await s.commit()
    body = await _decide(client, owner_ws, cid)
    assert body["script_started"] is False
    await _settle()
    assert built == []


async def test_other_decisions_and_client_workspaces_start_nothing(
    client, editorial_sessionmaker, owner_ws, built  # noqa: F811
):
    think = await add_candidate(editorial_sessionmaker, owner_ws, "Think it over")
    assert (await _decide(client, owner_ws, think, "discuss"))["script_started"] is False

    other = uuid.uuid4()
    cid = await add_candidate(editorial_sessionmaker, other, "A client's topic")
    assert (await _decide(client, other, cid))["script_started"] is False
    await _settle()
    assert built == []


async def test_switched_off_it_waits_for_the_button(
    client, editorial_sessionmaker, owner_ws, built, monkeypatch  # noqa: F811
):
    monkeypatch.setattr(settings, "editorial_auto_script", False)
    cid = await add_candidate(editorial_sessionmaker, owner_ws, "Off switch")
    assert (await _decide(client, owner_ws, cid))["script_started"] is False
    await _settle()
    assert built == []


async def test_the_tick_scripts_chosen_topics_never_asked_a_few_at_a_time(
    client, editorial_sessionmaker, owner_ws, built, monkeypatch  # noqa: F811
):
    # Chosen with the rule switched off, as everything chosen before 15-Dec was.
    monkeypatch.setattr(settings, "editorial_auto_script", False)
    ids = [
        await add_candidate(editorial_sessionmaker, owner_ws, f"Chosen {n}", rank=n)
        for n in range(1, 4)
    ]
    for cid in ids:
        await _decide(client, owner_ws, cid)
    monkeypatch.setattr(settings, "editorial_auto_script", True)

    # A failed earlier script is his to ask again; the tick never retries it.
    real_latest = job_status.latest_packet_job

    async def latest(db, ws, cid):
        if cid == ids[0]:
            return {"state": "failed", "resumable": False, "job_ids": [str(uuid.uuid4())]}
        return await real_latest(db, ws, cid)

    monkeypatch.setattr(job_status, "latest_packet_job", latest)

    assert await auto_script.sweep(editorial_sessionmaker, owner_ws, worker_online=False) == []
    started = await auto_script.sweep(editorial_sessionmaker, owner_ws, worker_online=True)
    assert started == [str(ids[1]), str(ids[2])]
    await _settle()
    assert sorted(str(c["cid"]) for c in built) == sorted(started)
