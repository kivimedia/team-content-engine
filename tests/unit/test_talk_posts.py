"""Posts for a filmed talk with an agent (30-Nov): "Talk with TCE", "Talk with Jack".
The posts were written as if every word were his, under a title that is only the agent
and the day. They now say what the talk is about: what the agent is, what he uses it
for, and how it helps, from the conversation marked by who said each line."""

from __future__ import annotations

import uuid
from datetime import datetime

from tce.api.routers import production as prod
from tce.llm.provider import LLMResult
from tce.models.editorial import RecordingUpload, TopicCandidate, VideoPublication
from tce.production import publishing

WORDS = [
    {"text": t, "start_s": i * 0.5, "end_s": i * 0.5 + 0.4, "precision": "word"}
    for i, t in enumerate(
        "can you sort my ideas for the week sure I picked seven ideas and ranked them".split()
    )
]
SPEAKERS = {i: ("host" if i < 8 else "agent") for i in range(len(WORDS))}


def test_the_talk_reads_as_lines_by_who_said_them():
    got = publishing.spoken_dialogue(WORDS, [[0.0, 99.0]], None, SPEAKERS, "TCE")
    assert got == (
        "Ziv: can you sort my ideas for the week\n"
        "TCE: sure I picked seven ideas and ranked them"
    )


def test_only_the_words_left_in_the_edit_are_read():
    kept = [{"index": i} for i in (0, 1, 2, 8, 9)]
    got = publishing.spoken_dialogue(WORDS, [], kept, SPEAKERS, "Jack")
    assert got == "Ziv: can you sort\nJack: sure I"


def test_voices_that_could_not_be_told_apart_are_the_plain_words():
    got = publishing.spoken_dialogue(WORDS, [[0.0, 99.0]], None, None, "TCE")
    assert got == publishing.spoken_text(WORDS, [[0.0, 99.0]])


def test_the_brief_asks_what_the_agent_is_what_it_did_and_how_it_helps():
    brief = publishing.talk_brief("Jennifer")
    for needle in ("what Jennifer is", "uses it for in this talk", "how it helps",
                   "never invent", "Never present Jennifer's words as Ziv's own",
                   "is not the topic"):
        assert needle in brief
    prompt = publishing.copy_prompt("Talk with Jennifer, 24 Nov", "Ziv: hi", "RULES", {}, talk=brief)
    assert "What this video is:" in prompt and "Ziv: hi" in prompt
    assert "Video topic" not in prompt  # the title is only the agent and the day


def test_a_walk_keeps_the_prompt_it_had():
    prompt = publishing.copy_prompt("Price the change", "most coaches", "RULES", {})
    assert "Video topic: Price the change" in prompt and "What this video is" not in prompt


async def _seed(sm, *, source="agent_talk", agent="TCE"):
    ws = uuid.uuid4()
    async with sm() as s:
        cand = TopicCandidate(
            workspace_id=ws, week_start=datetime(2026, 11, 23), moment_ids=["m"],
            title="Talk with TCE, 24 Nov", lesson="l", audience="a", public_angle="p",
            gates={}, status="recorded",
        )
        s.add(cand)
        await s.flush()
        up = RecordingUpload(
            workspace_id=ws, candidate_id=cand.id, original_filename="t.mp4",
            storage_path="/tmp/t.mp4", sha256=uuid.uuid4().hex * 2, status="edited",
            edited_path="/tmp/t-edited.mp4", transcript=WORDS, edit_plan={"keep": [[0.0, 99.0]]},
            source=source, agent_name=agent,
            call_transcript=[
                {"who": "ziv", "text": "can you sort my ideas for the week", "t": 0},
                {"who": "agent", "text": "sure I picked seven ideas and ranked them", "t": 4},
            ],
        )
        s.add(up)
        await s.commit()
        return ws, up.id


def _asking(monkeypatch, sm):
    asked: list[str] = []

    async def fake_ask(kind, prompt, system, schema, ws, key, **_kw):
        asked.append(prompt)
        return LLMResult(job_id=uuid.uuid4(), text="", model="claude-opus-5-5", structured={
            "instagram": {"caption": "IG"}, "facebook": {"message": "FB"},
            "youtube": {"title": "T", "description": "D #shorts", "tags": ["shorts"]},
            "linkedin": {"message": "LI", "hashtags": ["AI"]},
        })

    async def no_persona(_ws):
        return None

    monkeypatch.setattr(prod, "session_factory", lambda: sm)
    monkeypatch.setattr(prod, "_ask", fake_ask)
    monkeypatch.setattr(prod, "_persona", no_persona)
    return asked


async def test_a_talks_posts_are_written_from_the_conversation(editorial_sessionmaker, monkeypatch):
    asked = _asking(monkeypatch, editorial_sessionmaker)
    ws, upload_id = await _seed(editorial_sessionmaker)
    await prod.draft_posts(upload_id, ws)
    assert len(asked) == 1
    assert "filmed a voice call with TCE" in asked[0]
    assert "TCE: sure I picked seven ideas" in asked[0]
    assert "Ziv: can you sort my ideas" in asked[0]
    async with editorial_sessionmaker() as s:
        from sqlalchemy import select

        pubs = (await s.execute(select(VideoPublication).where(
            VideoPublication.upload_id == upload_id))).scalars().all()
    assert len(pubs) == 4


async def test_a_change_to_a_talks_posts_keeps_the_conversation(editorial_sessionmaker, monkeypatch):
    asked = _asking(monkeypatch, editorial_sessionmaker)
    ws, upload_id = await _seed(editorial_sessionmaker)
    await prod.draft_posts(upload_id, ws)
    await prod.revise_posts(upload_id, ws, "shorter")
    assert "shorter" in asked[-1] and "filmed a voice call with TCE" in asked[-1]


async def test_a_walk_is_written_as_before(editorial_sessionmaker, monkeypatch):
    asked = _asking(monkeypatch, editorial_sessionmaker)
    ws, upload_id = await _seed(editorial_sessionmaker, source=None, agent=None)
    await prod.draft_posts(upload_id, ws)
    assert "What he says in the edited video" in asked[0] and "voice call" not in asked[0]
