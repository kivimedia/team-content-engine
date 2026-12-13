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
