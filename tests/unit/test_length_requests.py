"""The same creator vocabulary reaches ideas, scripts and automatic revisions."""

import uuid

import pytest
from fastapi import HTTPException
from starlette.background import BackgroundTasks

from tce.api.routers import editorial as api
from tce.api.routers import editorial_workspace as workspace
from tce.editorial import conversation, packets, status, video_formats, voice_agent
from tce.models.editorial import TopicCandidate
from tce.settings import settings
from tests.unit.test_editorial_lineup import add_candidate, gates
from tests.unit.test_editorial_packets import fake_llm, make_candidate  # noqa: F401



def test_multiple_lengths_preserve_order_and_exclude_regular():
    assert video_formats.normalize_formats("short, medium,short") == ["short", "medium"]
    assert video_formats.normalize_formats(["Super short", "1m", "regular length"]) == [
        "short", "medium", "regular",
    ]
    assert video_formats.normalize_formats(None) == []
    assert video_formats.normalize_formats("any") == []
    for value in ("long", "short,", "short,any", 1, ["short", None]):
        with pytest.raises(ValueError):
            video_formats.normalize_formats(value)
    with pytest.raises(ValueError):
        video_formats.normalize_format("any")


async def test_save_filter_and_voice_undo_without_week(editorial_sessionmaker, monkeypatch):
    sm = editorial_sessionmaker
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    async with sm() as db:
        ids = []
        for idx, title in enumerate(("The story behind it", "Simple change", "Step by step")):
            topic = await add_candidate(db, ws, title, gates=gates())
            topic.rank = idx + 1
            ids.append(str(topic.id))
        await db.commit()

    async def save(i, kind, before="auto", scope=ws):
        return await workspace.set_topic_length(
            ids[i], workspace.TopicLengthRequest(
                video_format=kind, expect_video_format=before, by="voice"
            ), ws=scope, sm=sm,
        )

    assert (await save(0, "regular"))["video_format"] == "regular"
    assert (await save(1, "Super short"))["video_length"] == "short"
    assert (await save(2, "1m"))["video_length"] == "medium"
    with pytest.raises(HTTPException) as stale:
        await save(2, "regular", "short")
    assert stale.value.status_code == 409
    with pytest.raises(HTTPException) as other:
        await save(0, "regular", scope=uuid.uuid4())
    assert other.value.status_code == 404
    page = await workspace.get_topics(filter="all", limit=1, offset=0,
                                      video_formats="short,medium", ws=ws, sm=sm)
    assert page["total"] == 2 and page["has_more"]
    assert page["topics"][0]["candidate_id"] == ids[1]
    room = await workspace.get_topic_room(ids[2], ws=ws, sm=sm)
    assert room["video_format"] == "medium" and not room["video_length_suggested"]
    async with sm() as db:
        topic = await voice_agent.topic_by_id(db, ws, ids[2])
        heard = await voice_agent.topic_detail(db, ws, topic)
        assert heard["video_format"] == heard["video_length"] == room["video_format"]
        text, *_ = await conversation._topic_context(db, ws, topic.id)
        assert "medium (chosen)" in text
    assert (await save(2, "auto", "medium"))["video_length_suggested"]


async def test_confirmed_resize_and_undo_are_atomic(
    editorial_sessionmaker, monkeypatch, fake_llm,  # noqa: F811
):
    sm = editorial_sessionmaker
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    async with sm() as db:
        c = await make_candidate(db, ws)
        cid = c.id
    first = await packets.build_packet(sm, ws, cid)
    assert first.status == "ready"
    original = list(first.packet["script_phrases"])

    async def ask(kind, replace):
        tasks = BackgroundTasks()
        result = await api.start_packet(
            str(cid), tasks, api.StartPacketRequest(video_format=kind, by="voice", replace=replace),
            ws=ws, sm=sm,
        )
        await tasks()
        return result

    with pytest.raises(HTTPException) as existing:
        await ask("short", False)
    assert existing.value.detail["code"] == "has_script"
    with pytest.raises(HTTPException) as relabel:
        await workspace.set_topic_length(
            str(cid), workspace.TopicLengthRequest(video_format="medium"), ws=ws, sm=sm
        )
    assert relabel.value.status_code == 409
    await ask("regular", True)
    assert "REGULAR VIDEO" in fake_llm["calls"][-1].messages[0]["content"]
    async with sm() as db:
        assert video_formats.assignment(await db.get(TopicCandidate, cid)) is None
        assert (await voice_agent.current_packet(db, ws, cid)).version == 1
    fake_llm["output"]["script_phrases"][3] += " Show how you solve it with one example." * 4
    result = await ask("medium", True)
    prompt = next(
        req.messages[0]["content"] for req in reversed(fake_llm["calls"])
        if req.job_type == "recording_packet"
    )
    assert "MEDIUM VIDEO" in prompt and original[0] in prompt
    async with sm() as db:
        current = await voice_agent.current_packet(db, ws, cid)
        assert current.version == 2, status.get(ws, "packet", str(cid))
        assert video_formats.assignment(await db.get(TopicCandidate, cid)) == "medium"
        workshop = await workspace.get_workshop(str(current.id), ws=ws, sm=sm)
        assert workshop["video_length"] == "medium" and 30 <= workshop["estimated_seconds"] <= 60
        text, *_ = await conversation._packet_context(db, ws, current.id)
        assert "MEDIUM VIDEO (30-60 seconds)" in text
        await voice_agent.undo_change_set(db, ws, uuid.UUID(result["rewrite_id"]), by="voice")
        restored = await voice_agent.current_packet(db, ws, cid)
        assert restored.script_phrases == original
        assert video_formats.assignment(await db.get(TopicCandidate, cid)) is None
