"""Hourly owner review goes through the same jobs as a manual improvement."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from tce.editorial import inbox, pitch_work
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import IdeaResearch, TopicDecision
from tce.models.llm_job import LLMJob
from tests.unit.test_editorial_workspace_router import add_candidate
from tests.unit.test_owner_four_choices import owner_ws  # noqa: F401
from tests.unit.test_pitch_work import REVISED, SCRIPT, _done

NOW = datetime(2026, 12, 13, 9, tzinfo=UTC)


async def test_hourly_review_without_click(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    cid = await add_candidate(sm, ws, "Leads get missed")
    await add_candidate(sm, ws, rank=2, **REVISED)
    preview = await auto_review.run_hourly(sm, ws, now=NOW, preview=True)
    assert preview["inspected"] == 2 and preview["eligible"] == 1
    assert preview["selected"] == [str(cid)] and not preview["started"]
    json.dumps(preview)
    async with sm() as db:
        for model in (LLMJob, TopicDecision, IdeaResearch):
            assert not (await db.scalars(select(model))).all()
    result = await auto_review.run_hourly(sm, ws, now=NOW)
    assert result["started"] == [str(cid)]
    async with sm() as db:
        job = (await db.scalars(select(LLMJob))).one()
        assert job.job_type == "pitch_rewrite" and job.run_id == cid
        research = (await db.scalars(select(IdeaResearch))).one()
        assert research.state == "done" and research.web_status == "skipped"
        assert (await inbox.get_decision(db, ws, cid)).decided_by == "tce"
    await _done(sm, job.id, REVISED)
    async with sm() as db:
        row = await inbox.get_candidate(db, ws, cid)
        assert row.title == REVISED["title"]
        assert (await inbox.get_decision(db, ws, cid)).decision is None
    again = await auto_review.run_hourly(sm, ws, now=NOW + timedelta(hours=1))
    assert not again["started"]


async def test_owner_queue_fences(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    for decision in ("discuss", "this_week", "later", "away"):
        cid = await add_candidate(sm, ws, "Owner chose " + decision)
        async with sm() as db:
            await inbox.decide(db, ws, cid, decision=decision, decided_by="owner")
            await db.commit()
    await add_candidate(sm, ws, "Manual wording", editor_notes="Keep my original")
    await add_candidate(sm, ws, "With a script in progress", status="selected")
    await add_candidate(sm, ws, "Already filmed", status="recorded")
    await add_candidate(sm, ws, "Time has passed", expires_at=NOW.replace(tzinfo=None))
    revised = await add_candidate(sm, ws, "Already improved")
    async with sm() as db:
        c = await db.get(TopicCandidate, revised)
        c.gates = {**c.gates, "_pitch_revisions": [{"request_id": "in-session"}]}
        await db.commit()
    other = uuid.uuid4()
    await add_candidate(sm, other, "Outside the owner workspace")
    assert not (await auto_review.run_hourly(sm, other, now=NOW))["inspected"]
    assert not (await auto_review.run_hourly(sm, ws, now=NOW))["selected"]
    async with sm() as db:
        assert not (await db.scalars(select(LLMJob))).all()


async def test_existing_script_improves_with_pitch(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    cid = await add_candidate(sm, ws, "Leads get missed")
    async with sm() as db:
        c = await db.get(TopicCandidate, cid)
        packet = RecordingPacket(
            workspace_id=ws,
            candidate_id=cid,
            version=1,
            status="ready",
            bullets=["A stale point"] * 6,
            script_phrases=["An earlier script."] * 20,
            selected_hook_id="h1",
            facebook_post="A post for the audience.",
            linkedin_post="A post for the team.",
            citations_private=c.citations_private,
            hook_options=[{"id": "h1", "text": "An earlier script.", "moment_ids": c.moment_ids}],
            public_safety={"checked": True, "status": "clean"},
        )
        db.add(packet)
        await db.commit()
    assert (await auto_review.run_hourly(sm, ws, now=NOW))["started"] == [str(cid)]
    assert not (await auto_review.run_hourly(sm, ws, now=NOW))["started"]
    async with sm() as db:
        job = (await db.scalars(select(LLMJob))).one()
    await _done(sm, job.id, REVISED)
    async with sm() as db:
        pending = await db.scalar(select(LLMJob).where(LLMJob.job_type == "pitch_script_rewrite"))
        assert pending and (await db.get(TopicCandidate, cid)).title == "Leads get missed"
    await _done(sm, pending.id, SCRIPT)
    async with sm() as db:
        current = await pitch_work.current_script(db, ws, cid)
        assert current.version == 2 and current.script_phrases[0] == SCRIPT["openings"][0]
        assert (await db.get(TopicCandidate, cid)).title == REVISED["title"]
        assert (await inbox.list_topics(db, ws, filter_key="best"))["topics"][0]["pitch_revision"][
            "script_updated"
        ]


async def test_automatic_retries_are_bounded(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    cid = await add_candidate(sm, ws, "A thin pitch")
    for hour in (0, 1):
        run = await auto_review.run_hourly(sm, ws, now=NOW + timedelta(hours=hour))
        assert run["started"] == [str(cid)]
        async with sm() as db:
            task = (await db.scalars(select(LLMJob).where(LLMJob.status == "queued"))).one()
            task.status = "failed"
            await db.commit()
        await pitch_work.recover(sm, ws)
        early = await auto_review.run_hourly(sm, ws, now=NOW + timedelta(hours=hour, minutes=15))
        assert not early["selected"]
    assert not (await auto_review.run_hourly(sm, ws, now=NOW + timedelta(days=1)))["started"]
    async with sm() as db:
        assert len((await db.scalars(select(LLMJob))).all()) == 2


async def test_batch_is_bounded_and_atomic_on_queue_failure(
    editorial_sessionmaker,
    owner_ws,
    monkeypatch,  # noqa: F811
):
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    ids = [await add_candidate(sm, ws, f"Thin pitch {n}", rank=n) for n in range(4)]
    enqueue = pitch_work.queue.enqueue

    async def refused_once(db, request):
        if request.run_id == ids[0]:
            raise RuntimeError("Writing not available")
        return await enqueue(db, request)

    monkeypatch.setattr(pitch_work.queue, "enqueue", refused_once)
    run = await auto_review.run_hourly(sm, ws, limit=2, now=NOW)
    assert run["inspected"] == 4 and run["eligible"] == 4
    assert run["failed"] == [str(ids[0])] and run["started"] == [str(ids[1]), str(ids[2])]
    async with sm() as db:
        assert not await inbox.get_decision(db, ws, ids[0])
        assert len((await db.scalars(select(IdeaResearch))).all()) == 2
        assert len((await db.scalars(select(LLMJob))).all()) == 2


async def test_active_recording_is_never_rewritten(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review
    from tce.models.recording_session import RecordingSession

    sm, ws = editorial_sessionmaker, owner_ws
    cid = await add_candidate(sm, ws, "Leads get missed")
    async with sm() as db:
        packet = RecordingPacket(
            workspace_id=ws,
            candidate_id=cid,
            version=1,
            status="ready",
            bullets=["A point"] * 6,
            script_phrases=["Spoken now."] * 20,
            selected_hook_id="h1",
            facebook_post="A post.",
            linkedin_post="Another post.",
            citations_private=[],
            hook_options=[],
            public_safety={"checked": True, "status": "clean"},
        )
        db.add(packet)
        await db.flush()
        db.add(
            RecordingSession(
                workspace_id=ws,
                candidate_id=cid,
                packet_id=packet.id,
                packet_version=1,
                status="recording",
            )
        )
        await db.commit()
    assert not (await auto_review.run_hourly(sm, ws, now=NOW))["selected"]
    async with sm() as db:
        assert not await inbox.get_decision(db, ws, cid)


async def test_long_summary_without_a_visual_is_still_weak(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    old = dict(
        title="Tell the buyer how to choose between offers",
        lesson="A buyer is comparing three offers. Use the available space to explain which one fits.",
        public_angle=(
            "An owner is planning to add a fourth package and asks for guidance. "
            "Ziv explains that buyers need help choosing from the options they already have."
        ),
    )
    cid = await add_candidate(sm, ws, **old, editor_notes="From your recent calls")
    await add_candidate(sm, ws, **old, editor_notes="Keep the current wording for my workshop")
    await add_candidate(sm, ws, **REVISED)
    result = await auto_review.run_hourly(sm, ws, now=NOW, preview=True)
    assert result["selected"] == [str(cid)]
    assert result["reasons"] == {"narration": 1}


def test_visual_evidence_and_repetition_are_distinguished():
    from types import SimpleNamespace

    from tce.editorial.auto_review import _weakness

    idea = SimpleNamespace(**REVISED)
    idea.public_angle = "Ziv explains what happens when a buyer calls. Show a sample calendar."
    assert _weakness(idea) is None
    idea.lesson = "A buyer needs a decision before a competitor makes a better offer."
    idea.public_angle = (
        "A buyer needs a decision before a competitor makes a better offer. Think about it."
    )
    assert _weakness(idea) == "missing_example"
    idea.public_angle = (
        "A buyer needs a decision before a competitor makes a better offer. Compare two receipts."
    )
    assert _weakness(idea) is None
    idea.title = "Multiple questions about business discounts and changing terms " * 3
    assert _weakness(idea) == "long_title"


async def test_unready_scripts_do_not_starve_exported_one(editorial_sessionmaker, owner_ws):  # noqa: F811
    from tce.editorial import auto_review

    sm, ws = editorial_sessionmaker, owner_ws
    for i, state in enumerate(("draft", "ready", "exported")):
        cid = await add_candidate(sm, ws, f"Pitch {i}", rank=i)
        async with sm() as db:
            packet = RecordingPacket(
                workspace_id=ws,
                candidate_id=cid,
                version=1,
                status=state,
                bullets=["A point"] * 6,
                script_phrases=["Spoken now."] * 20,
                public_safety={"checked": i != 1, "status": "clean" if i != 1 else "issues"},
            )
            db.add(packet)
            await db.commit()
    preview = await auto_review.run_hourly(sm, ws, limit=1, now=NOW, preview=True)
    assert preview["selected"] == [str(cid)]
    run = await auto_review.run_hourly(sm, ws, limit=1, now=NOW)
    assert run["started"] == [str(cid)]
