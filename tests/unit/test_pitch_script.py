"""A revised pitch gets a new, undoable recording packet, never an in-place overwrite."""

import uuid
from copy import deepcopy

import pytest
from sqlalchemy import select

from tce.editorial import changes, hook_scripts, lineup, pitch_script, voice_agent
from tce.models.editorial import RecordingPacket
from tce.models.editorial_workspace import EditorialChangeSet
from tce.models.recording_session import RecordingSession
from tce.settings import settings
from tests.unit.test_editorial_lineup import add_candidate, gates


def result(kind="regular"):
    lines = [
        "Your proposal starts with the wrong line.",
        "Open with the event they described.",
        "Show one detail from their brief.",
        "Connect the detail to your approach.",
        "Then explain the package you recommend.",
        "The buyer can picture their own event.",
    ]
    if kind == "regular":
        lines[1:] = [line + " Here is a worked example from the invitation." * 7 for line in lines[1:]]
    if kind == "medium":
        lines = [
            lines[0],
            *[line + " Test the sentence against the actual invitation." for line in lines[1:]],
        ]
    return {
        "sections": [
            {"bullet": f"Point {index}", "lines": [line]} for index, line in enumerate(lines)
        ],
        "openings": [
            lines[0],
            "The package can wait one more sentence.",
            "Start the proposal with the event itself.",
        ],
        "interviewer_prompt": "Where do you start your proposal?",
    }


async def setup_script(db, monkeypatch, kind="regular"):
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    c = await add_candidate(db, ws, "A better proposal", gates={**gates(), "_video_format": kind})
    packet = RecordingPacket(
        workspace_id=ws,
        candidate_id=c.id,
        version=3,
        status="exported",
        bullets=["Original"],
        script_phrases=["Before"],
        facebook_post="An existing post.",
        linkedin_post="Another existing post.",
        interviewer_prompt="What did you do?",
        hook_options=[{"id": "h2", "text": "Before", "moment_ids": c.moment_ids}],
        selected_hook_id="h2",
        citations_private=deepcopy(c.citations_private),
        public_safety={"status": "clean", "checked": True, "script_check": {"old": True}},
        google_doc_id="original-document",
        news_block={"confirmed_facts": [{"claim": "Fact"}]},
        format="news_demo",
    )
    db.add(packet)
    await db.flush()
    return ws, c, packet


async def save(db, ws, c, packet, payload):
    return await pitch_script.save_revision(
        db, ws, c, packet_id=packet.id, version=packet.version, result=payload
    )


@pytest.mark.parametrize("kind", ["regular", "short", "medium"])
async def test_revision_is_ready_with_three_switchable_openings_history_and_undo(
    editorial_session, monkeypatch, kind
):
    db = editorial_session
    ws, c, old = await setup_script(db, monkeypatch, kind)
    payload = result(kind)
    if kind == "regular":
        payload["sections"][1]["lines"].append("Mention their event date.")
    new = await save(db, ws, c, old, payload)
    assert db.in_transaction() and new.id != old.id and old.status == "superseded"
    assert old.script_phrases == ["Before"] and old.google_doc_id == "original-document"
    assert new.version == 4 and new.status == "ready" and new.public_safety["status"] == "clean"
    assert new.google_doc_id is None and "script_check" not in new.public_safety
    assert new.news_block == old.news_block and new.format == old.format
    assert new.facebook_post == old.facebook_post and new.linkedin_post == old.linkedin_post
    assert new.citations_private == old.citations_private and new.selected_hook_id == "h2"
    assert new.interviewer_prompt == payload["interviewer_prompt"]
    from tce.hooks import spoken_results
    assert [o["opening_style"] for o in new.hook_options] == ["Story", "Curiosity", "Authority"]
    assert await spoken_results.source(db, ws, new.id, c.id) == (new, kind)
    assert await spoken_results.source(db, ws, old.id, c.id) is None
    assert await spoken_results.source(db, uuid.uuid4(), new.id, c.id) is None
    assert new.script_phrases == [
        line for section in payload["sections"] for line in section["lines"]
    ]
    assert new.bullets == [section["bullet"] for section in payload["sections"]]
    assert new.beats[0]["start_phrase_id"] == "p001"
    assert new.beats[1]["end_phrase_id"] == ("p003" if kind == "regular" else "p002")
    assert await lineup.ready_script(db, ws, c.id) is new
    assert len(new.hook_options) == 3 and not hook_scripts.missing_hooks(
        new.hook_options, "h2", new
    )
    assert {h["text"] for h in new.hook_options} == set(payload["openings"])
    for hook in new.hook_options:
        assert hook["moment_ids"] == c.moment_ids
        assert hook["payoff_phrase_id"] == new.beats[-1]["end_phrase_id"]
        target = hook_scripts.ready_script(new.hook_options, "h2", new, hook["id"])
        assert target["script_phrases"] == [hook["text"], *new.script_phrases[1:]]
    [audit] = (await db.scalars(select(EditorialChangeSet))).all()
    assert audit.state == "applied" and audit.target_id == new.id
    [op] = await changes.load_operations(db, ws, audit.id)
    assert op.before["value"]["script_phrases"] == ["Before"]
    assert op.after["value"]["script_phrases"] == new.script_phrases
    with pytest.raises(ValueError):
        await save(db, ws, c, old, payload)
    await voice_agent.undo_change_set(db, ws, audit.id, by="ziv")
    restored = await voice_agent.current_packet(db, ws, c.id)
    assert restored.version == 5 and restored.script_phrases == ["Before"]


@pytest.mark.parametrize(
    "reason",
    [
        "version",
        "client",
        "recording",
        "wrong_packet",
        "newer",
        "duplicate",
        "empty_line",
        "opening_mismatch",
        "unsafe_alternative",
        "short_overrun",
        "ask",
        "no_evidence",
        "withdrawn",
    ],
)
async def test_refusals_leave_the_saved_recording_packet_current(
    editorial_session, monkeypatch, reason
):
    db = editorial_session
    ws, c, old = await setup_script(db, monkeypatch, "short")
    payload = result("short")
    if reason == "client":
        monkeypatch.setattr(settings, "owner_workspace_ids", "")
    elif reason == "recording":
        db.add(
            RecordingSession(
                workspace_id=ws,
                candidate_id=c.id,
                packet_id=old.id,
                packet_version=old.version,
                status="recording",
            )
        )
    elif reason == "newer":
        db.add(
            RecordingPacket(
                workspace_id=ws,
                candidate_id=c.id,
                version=4,
                status="ready",
                bullets=["New"],
                script_phrases=["New"],
            )
        )
    elif reason == "duplicate":
        payload["openings"][1] = payload["openings"][0]
    elif reason == "empty_line":
        payload["sections"][2]["lines"] = [""]
    elif reason == "opening_mismatch":
        payload["openings"][0] = "Another idea."
    elif reason == "unsafe_alternative":
        payload["openings"][1] = "Please email Jane at private@example.org for answers."
    elif reason == "short_overrun":
        payload["openings"][2] = "one " * 60
    elif reason == "ask":
        payload["sections"][-1]["lines"] = ["Comment GUIDE below and I will send it."]
    elif reason == "no_evidence":
        c.moment_ids = []
    elif reason == "withdrawn":
        c.status = "withdrawn"
    await db.flush()
    with pytest.raises(ValueError):
        await pitch_script.save_revision(
            db,
            ws,
            c,
            packet_id=uuid.uuid4() if reason == "wrong_packet" else old.id,
            version=2 if reason == "version" else 3,
            result=payload,
        )
    assert old.status == "exported" and old.script_phrases == ["Before"]
    assert not (await db.scalars(select(EditorialChangeSet))).all()
