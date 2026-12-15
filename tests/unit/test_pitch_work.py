"""Owner's request to improve a pitch runs without the browser waiting for it."""
import uuid

import pytest
from sqlalchemy import select

from tce.api.routers import llm_jobs
from tce.editorial import inbox
from tce.llm import queue
from tce.models.llm_job import LLMJob
from tests.unit.test_editorial_workspace_router import add_candidate, client, headers  # noqa: F401
from tests.unit.test_llm_queue import good_receipt
from tests.unit.test_owner_four_choices import owner_ws  # noqa: F401

REVISED = {
    "title": "What happens to a sales lead after the handoff?",
    "lesson": (
        "A buyer asks for a callback. The sales rep opens the message, gets another call "
        "and forgets to reply. Show a sample inbox with a name beside each lead and a blank "
        "next action. Before you close it, give each callback an owner and a time. At the end "
        "of the day, check which buyers are still waiting for a reply."
    ),
    "public_angle": "Show two sample leads side by side and point to the one with no callback time.",
}


@pytest.mark.parametrize("mode", ["normal", "recovery", "changed", "invalid"])
async def test_decide_to_fresh_pitch(client, editorial_sessionmaker, owner_ws, monkeypatch, mode):  # noqa: F811
    sm, ws = editorial_sessionmaker, owner_ws
    monkeypatch.setattr("tce.editorial.voice_agent.make_searcher", lambda: None, raising=False)
    await add_candidate(sm, ws, "An earlier idea", rank=1)
    cid = await add_candidate(sm, ws, "Leads get missed", rank=5)
    path = f"/api/v1/editorial/topics/{cid}/decide"
    r = await client.post(path, headers=headers(ws), json={"decision": "improve", "note": "Use a callback example"})
    assert r.status_code == 200, r.text
    async with sm() as db:
        task = await db.scalar(select(LLMJob).where(LLMJob.job_type == "pitch_rewrite"))
        assert task is not None, "research finished without requesting a better pitch"
        assert task.run_id == cid and task.workspace_id == ws
        assert "Use a callback example" in str(task.request_json)
        assert queue.job_lane(task.job_type) == "interactive"
        pending = await inbox.list_topics(db, ws, filter_key="improve")
        assert pending["topics"][0]["research"]["status"] == "writing"
        assert not pending["research_counts"]["ready"]
        assert pending["research_counts"]["running"] == 1
    if mode == "changed":
        await client.post(path, headers=headers(ws), json={"decision": "discuss"})
    else:
        again = await client.post(path, headers=headers(ws), json={"decision": "improve"})
        assert again.json()["research_id"] is None
    async with sm() as db:
        task = (await db.scalars(select(LLMJob))).one()
        task.status, task.attempt_id = "leased", uuid.uuid4()
        await db.commit()
        data = REVISED if mode != "invalid" else dict(REVISED, lesson="The lesson behind Leads get missed.")
        if mode == "recovery":
            task.status, task.result_json = "succeeded", data
        else:
            await llm_jobs.complete(
                task.id, llm_jobs.CompleteBody(attempt_id=task.attempt_id, result_text="", result_json=data,
                                               receipt=good_receipt()), db,
            )
        await db.commit()
    from tce.editorial import pitch_work
    if mode != "recovery":
        async with sm() as db:
            assert (await inbox.get_decision(db, ws, cid)).decision == {
                "normal": None, "changed": "discuss", "invalid": "improve"
            }[mode]
    if mode == "invalid":
        async with sm() as db:
            repair = (await db.scalars(select(LLMJob).where(LLMJob.status == "queued"))).one()
            assert "fresh alternative" in repair.request_json["system"]
            repair.status, repair.result_json = "succeeded", data
            await db.commit()
    await pitch_work.recover(sm, ws)
    await pitch_work.recover(sm, ws)
    async with sm() as db:
        topic = await inbox.get_candidate(db, ws, cid)
        if mode == "changed":
            assert (await inbox.get_decision(db, ws, cid)).decision == "discuss"
            assert topic.title == "Leads get missed"
        elif mode == "invalid":
            assert topic.title == "Leads get missed"
            waiting = await inbox.list_topics(db, ws, filter_key="improve")
            assert waiting["research_counts"]["attention"] == 1
        else:
            assert topic.lesson == REVISED["lesson"]
            assert len(topic.gates["_pitch_revisions"]) == 1
            result = await inbox.list_topics(db, ws, filter_key="best", limit=1)
            assert result["topics"][0]["candidate_id"] == str(cid)
            assert result["topics"][0]["pitch_revision"]["title"] == "Leads get missed"
            assert result["research_counts"] == {"ready": 1, "running": 0, "attention": 0}
            assert (await inbox.list_topics(db, ws, filter_key="improve"))["total"] == 0
    if mode == "invalid":
        again = await client.post(path, headers=headers(ws), json={"decision": "improve"})
        assert again.json()["research_id"] != r.json()["research_id"]
        async with sm() as db:
            assert len((await db.scalars(select(LLMJob))).all()) == 3


SCRIPT = {
    "openings": ["Read receipts prove nothing about callbacks.", "An assigned lead can still be waiting.", "Suppose nobody returns the call."],
    "interviewer_prompt": "What do you check before you close out a sales enquiry?",
    "sections": [
        {"bullet": "Open a sample inbox", "lines": [
            "Read receipts prove nothing about callbacks.", "I've got a sample inbox here.",
            "Look at the message from the person who asked about a weekend booking."]},
        {"bullet": "Spot the missing reply", "lines": [
            "It shows the request was read.", "There's even a name next to it.",
            "But where's the answer to the buyer?"]},
        {"bullet": "Follow the handoff", "lines": [
            "Imagine somebody opens it, then their phone rings.",
            "The rest of the team sees the name and moves on.", "The buyer is still waiting."]},
        {"bullet": "Give it an owner", "lines": [
            "Here's what I'd do.", "As soon as you take a request, put your name beside it.",
            "Add the time you promised to call."]},
        {"bullet": "Check the conversation", "lines": [
            "Then run the check from the buyer's side.", "Open the thread.",
            "Can you see an outgoing reply, or a record of the callback?"]},
        {"bullet": "Check before closing", "lines": [
            "Try that on your own inbox before you go home.",
            "Find one request that looks handled and follow it all the way to an answer.",
            "That's how you spot a missed callback while there's still time to make it."]},
    ]
}


async def _done(sm, job, data):
    async with sm() as db:
        task = await db.get(LLMJob, job)
        task.status, task.attempt_id = "leased", uuid.uuid4()
        await db.commit()
        await llm_jobs.complete(task.id, llm_jobs.CompleteBody(
            attempt_id=task.attempt_id, result_json=data, result_text="", receipt=good_receipt()
        ), db)
        await db.commit()


@pytest.mark.parametrize("mode", ["standard", "interrupted", "declined", "replaced", "retry", "repair", "opening_only", "question"])
async def test_existing_script_follows_revised_pitch(
    client, editorial_sessionmaker, owner_ws, monkeypatch, mode  # noqa: F811
):
    from tce.editorial import pitch_work
    from tce.models.editorial import RecordingPacket

    sm, ws = editorial_sessionmaker, owner_ws
    monkeypatch.setattr("tce.editorial.voice_agent.make_searcher", lambda: None)
    cid = await add_candidate(sm, ws, "Leads get missed")
    async with sm() as db:
        candidate = await inbox.get_candidate(db, ws, cid)
        old = RecordingPacket(
            candidate_id=cid, workspace_id=ws, version=1, status="ready", bullets=["A stale point"] * 6,
            script_phrases=["An earlier script."] * 20, selected_hook_id="h1",
            hook_options=[{"id": "h1", "text": "An earlier script.", "moment_ids": candidate.moment_ids}],
            facebook_post="A post for the audience.", linkedin_post="A post for the team.",
            citations_private=candidate.citations_private, public_safety={"checked": True, "status": "clean"}
        )
        if mode == "opening_only":
            lines = [line for section in SCRIPT["sections"] for line in section["lines"]]
            old.script_phrases = ["An earlier script.", *lines[1:]]
        db.add(old)
        await db.commit()
    path = f"/api/v1/editorial/topics/{cid}/decide"
    outcome = await client.post(path, headers=headers(ws), json={"decision": "improve", "note": "Use callbacks"})
    assert outcome.status_code == 200
    async with sm() as db:
        pitch = (await db.scalars(select(LLMJob))).one()
    await _done(sm, pitch.id, REVISED)
    async with sm() as db:
        task = await db.scalar(select(LLMJob).where(LLMJob.job_type == "pitch_script_rewrite"))
        assert task is not None, "Improvement ended without rewriting the existing script"
        assert queue.job_lane(task.job_type) == "interactive"
        assert "callback" in str(task.request_json).lower() and "Use callbacks" in str(task.request_json)
        assert task.run_id == cid and task.workspace_id == ws
        assert (await inbox.get_candidate(db, ws, cid)).title == "Leads get missed"
        pending = await inbox.list_topics(db, ws, filter_key="improve")
        assert pending["topics"][0]["research"]["status"] == "script"
        assert pending["research_counts"]["running"] == 1
    again = await client.post(path, headers=headers(ws), json={"decision": "improve"})
    assert again.json()["research_id"] is None
    if mode == "declined":
        await client.post(path, headers=headers(ws), json={"decision": "discuss"})
    if mode == "replaced":
        async with sm() as db:
            current = await db.get(RecordingPacket, old.id)
            current.script_phrases = ["An intervening edit."] * 20
            await db.commit()
    if mode in ("retry", "repair", "opening_only", "question"):
        invalid = SCRIPT if mode == "opening_only" else dict(SCRIPT, openings=[SCRIPT["openings"][0]] * 3)
        if mode == "question":
            invalid = dict(SCRIPT, openings=[SCRIPT["openings"][0], "Who called this buyer back?",
                                             "Would you close this lead?"])
        await _done(sm, task.id, invalid)
        await pitch_work.recover(sm, ws)
        async with sm() as db:
            task = (await db.scalars(select(LLMJob).where(LLMJob.status == "queued"))).one()
            assert task.job_type == "pitch_script_rewrite"
        if mode == "retry":
            await _done(sm, task.id, dict(SCRIPT, openings=[SCRIPT["openings"][0]] * 3))
            async with sm() as db:
                pending = await inbox.list_topics(db, ws, filter_key="improve")
                assert pending["topics"][0]["research"]["status"] == "script_failed"
                assert (await db.get(RecordingPacket, old.id)).status == "ready"
                assert (await inbox.get_candidate(db, ws, cid)).title == "Leads get missed"
            await client.post(path, headers=headers(ws), json={"decision": "improve"})
            async with sm() as db:
                task = (await db.scalars(select(LLMJob).where(LLMJob.status == "queued"))).one()
                assert task.job_type == "pitch_script_rewrite"
    if mode == "interrupted":
        async with sm() as db:
            job = await db.get(LLMJob, task.id)
            job.status, job.result_json = "succeeded", SCRIPT
            await db.commit()
    else:
        ready = SCRIPT
        if mode == "opening_only":
            section = SCRIPT["sections"][-1]
            closing = "Open the last three requests and check who actually called each customer back."
            section = dict(section, lines=[*section["lines"][:-1], closing])
            ready = dict(SCRIPT, sections=[*SCRIPT["sections"][:-1], section])
        await _done(sm, task.id, ready)
    for _ in range(2):
        await pitch_work.recover(sm, ws)
    async with sm() as db:
        packets = (await db.scalars(select(RecordingPacket).order_by(RecordingPacket.version))).all()
        candidate = await inbox.get_candidate(db, ws, cid)
        if mode in ("replaced", "declined"):
            assert len(packets) == 1 and packets[0].status == "ready"
            assert candidate.title == "Leads get missed"
            return
        assert len(packets) == 2 and packets[0].status == "superseded"
        assert packets[1].script_phrases[0] == SCRIPT["openings"][0]
        assert [o["opening_style"] for o in packets[1].hook_options] == ["Authority", "Curiosity", "Story"]
        assert packets[1].status == "ready"
        assert candidate.lesson == REVISED["lesson"]
        result = await inbox.list_topics(db, ws, filter_key="best")
        revision = result["topics"][0]["pitch_revision"]
        assert revision["script_updated"] and revision["packet_id"] == str(packets[1].id)
        assert result["research_counts"]["ready"] == 1
