"""The selected visual opening stays attached to the take it was filmed for."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

from tce.hooks import catalog, edit_open, library


def test_replacement_and_filmed_take_survive_library_read(tmp_path, monkeypatch):
    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    ws, cid, other, packet = uuid4(), str(uuid4()), str(uuid4()), str(uuid4())
    week = "2026-11-30"
    lineup = {
        "primary": [
            {"candidate_id": cid, "title": "A", "filmed": False},
            {"candidate_id": other, "title": "B", "filmed": False},
        ]
    }
    asyncio.run(library.pick(ws, week, "whip-in", lineup, cid))
    asyncio.run(library.pick(ws, week, "big-number", lineup, cid))
    assert [h["id"] for h in library.for_video(ws, week, cid)] == ["big-number"]
    frozen = edit_open.binding(ws, cid, packet)
    upload = SimpleNamespace(
        candidate_id=cid, packet_id=packet, edit_plan={"studio_opening": frozen}
    )
    lineup["primary"][0]["filmed"] = True
    asyncio.run(library.library(ws, week, lineup, str))
    assert edit_open.for_upload(ws, upload).id == "big-number"
    assert edit_open.hook_on(ws, other) is None
    asyncio.run(
        library.pick(ws, "2026-12-07", "whip-in", {"primary": [{"candidate_id": cid}]}, cid)
    )
    assert edit_open.for_upload(ws, upload).id == "big-number"


async def test_a_real_clip_seals_its_version_and_a_new_take_can_choose_again(
    editorial_session, tmp_path, monkeypatch
):
    from tce.production import sessions
    from tests.unit.test_recording_sessions import packet_fixture

    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    ws = uuid4()
    candidate, packet = await packet_fixture(editorial_session, ws)
    cid = str(candidate.id)
    lineup = {"primary": [{"candidate_id": cid, "title": "An actual take"}]}
    await library.pick(ws, "2026-11-30", "whip-in", lineup, cid)
    one = await sessions.create_session(editorial_session, ws, candidate.id, packet.id)
    await sessions.create_clip(editorial_session, ws, one.id, "take-one", "video/webm", "webm")
    assert one.device_meta["studio_opening"]["hook_id"] == "whip-in"
    await library.pick(
        ws, "2026-12-07", "comment-answer", lineup, cid, {"comment": "Why this setup?"}
    )
    await sessions.create_clip(editorial_session, ws, one.id, "take-one-more", "video/webm", "webm")
    assert one.device_meta["studio_opening"]["hook_id"] == "whip-in"
    two = await sessions.create_session(editorial_session, ws, candidate.id, packet.id)
    await sessions.create_clip(editorial_session, ws, two.id, "take-two", "video/webm", "webm")
    assert two.device_meta["studio_opening"]["hook_id"] == "comment-answer"
    assert (
        one.device_meta["studio_opening"]["opening_version"]
        != two.device_meta["studio_opening"]["opening_version"]
    )


async def test_confirmed_studio_spoken_fit_is_scoped_and_keeps_the_packet_used_for_a_take(
    editorial_session, tmp_path, monkeypatch
):
    from tce.hooks import script_fit, studio_research, studio_spoken
    from tce.models.editorial import RecordingPacket
    from tce.production import sessions
    from tests.unit.test_recording_sessions import packet_fixture

    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    ws = uuid4()
    candidate, packet = await packet_fixture(editorial_session, ws)
    candidate.gates = {"_studio_draft": {"origin": "creator"}}
    packet.prompt_version = "creator-studio.v1"
    packet.script_phrases = ["I use a lantern.", "I turn the dial."]
    packet.bullets = list(packet.script_phrases)
    await editorial_session.commit()
    cid = str(candidate.id)
    lineup = {"primary": [{"candidate_id": cid, "title": candidate.title}]}
    values = {"spoken_hook": "direct-answer", "comment": "How do you light it?"}
    await library.pick(ws, "2026-11-30", "comment-answer", lineup, cid, values)

    async def context(*args):
        return {"voice": "Own sample", "pillars": ["Lighting"]}

    async def reply(request):
        assert "How do you light it?" in request.messages[0]["content"]
        assert "Own sample" in request.messages[0]["content"]
        assert "Direct answer" in request.messages[0]["content"]
        assert "Ziv" not in request.system
        return SimpleNamespace(
            structured={"lines": ["Turn the lantern dial.", "I use the lantern."]}, job_id=None
        )

    monkeypatch.setattr(studio_research, "creator_context", context)
    monkeypatch.setattr(studio_spoken.llm, "complete", reply)
    result = await script_fit.fit_script(editorial_session, ws, "2026-11-30", cid, "comment-answer")
    assert result["state"] == "fitted", result
    from uuid import UUID

    fitted = await editorial_session.get(RecordingPacket, UUID(result["packet_id"]))
    assert fitted.script_phrases[0] == result["opening"] and fitted.version == 2
    assert packet.script_phrases[0] == "I use a lantern." and packet.status == "superseded"
    taking = await sessions.create_session(editorial_session, ws, candidate.id, fitted.id)
    await sessions.create_clip(editorial_session, ws, taking.id, "sealed", "video/webm", "webm")
    blocked = await script_fit.fit_script(
        editorial_session, ws, "2026-11-30", cid, "comment-answer"
    )
    assert blocked["state"] == "kept" and "take set" in blocked["detail"]
    assert fitted.status == "ready"


async def test_switching_existing_clip_retains_legacy_export_and_idempotent_revision(
    editorial_session, tmp_path
):
    from fastapi import HTTPException
    import pytest
    from tce.api.routers import hooks, production
    from tce.models.editorial import RecordingUpload
    from tests.unit.test_recording_sessions import packet_fixture

    ws = uuid4()
    candidate, packet = await packet_fixture(editorial_session, ws)
    original, prior = tmp_path / "camera.mp4", tmp_path / "camera-edited.mp4"
    original.write_bytes(b"camera")
    prior.write_bytes(b"original edit")
    production._write_render_sidecar(prior, {"render_ref": "first"})
    row = RecordingUpload(
        workspace_id=ws,
        candidate_id=candidate.id,
        packet_id=packet.id,
        original_filename=original.name,
        storage_path=str(original),
        sha256="a" * 64,
        edited_path=str(prior),
        edit_plan={"keep": [[0, 2]]},
        render_ref="first",
        status="edited",
    )
    editorial_session.add(row)
    await editorial_session.commit()
    body = hooks.UploadOpeningRequest(hook_id="comment-answer", inputs={"comment": "Why this?"})
    chosen = await hooks.set_upload_opening(row.id, body, ws, editorial_session)
    assert chosen["hook_id"] == "comment-answer"
    assert row.edit_plan["studio_revisions"]["first"]["state"] == "unattributed"
    assert row.edit_plan["studio_revisions"]["first"]["file"] == prior.name
    assert prior.read_bytes() == b"original edit"
    assert await hooks.set_upload_opening(row.id, body, ws, editorial_session) == chosen
    row.status = "rendering"
    await editorial_session.commit()
    with pytest.raises(HTTPException) as busy:
        await hooks.set_upload_opening(
            row.id, hooks.UploadOpeningRequest(hook_id="whip-in"), ws, editorial_session
        )
    assert busy.value.status_code == 409


def test_number_cue_uses_actual_spoken_words():
    shots = [
        {
            "pick": 1,
            "text": "Eighty percent of customers return.",
            "out_in": 0,
            "out_out": 2,
            "owords": [
                {"text": "Eighty", "s": 0.2, "e": 0.5},
                {"text": "percent", "s": 0.5, "e": 0.8},
            ],
        }
    ]
    plan = edit_open.recipe(catalog.BY_ID["big-number"], shots)
    assert plan["number"] == "80%" and plan["cue_s"] == 0.2
