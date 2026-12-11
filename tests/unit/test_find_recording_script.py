"""scripts/find_recording.py (9-Dec): reports without writing, and --apply puts a failed
agent talk back on its joined file without deleting anything."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import datetime
from pathlib import Path

from tests.unit.test_jennifer_flow import (  # noqa: F401  (fixtures)
    auth, client, prod, seed, spoken, wired,
)
from tce.models.recording_session import AgentTalk
from tce.production import agent_talks
from tce.settings import settings

_spec = importlib.util.spec_from_file_location(
    "find_recording", Path(__file__).resolve().parents[2] / "scripts" / "find_recording.py"
)
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)


async def test_report_then_apply_repoints_to_the_joined_file(wired, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fr, "async_session", wired["sm"])
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    ws, uid = await seed(wired["sm"], tmp_path / "gone.mp4", spoken("Hello there. Few clicks came in."))
    talk_id = uuid.uuid4()
    folder = agent_talks.talk_folder(tmp_path, ws, talk_id)
    folder.mkdir(parents=True)
    (folder / "talk.mp4").write_bytes(b"joined")
    async with wired["sm"]() as s:
        s.add(AgentTalk(id=talk_id, workspace_id=ws, agent="jack", call_id="c", started_at=datetime(2026, 11, 24, 15),
                        mime_type="video/mp4", file_extension="mp4", status="finished", join_meta={}, upload_id=uid))
        row = await prod._load(s, uid, ws)
        row.status, row.status_detail = "failed", "Automatic edit stopped: boom. The recording is safe."
        await s.commit()

    await fr.report("selling is the first", "jack", "2026-11-24")
    out = capsys.readouterr().out
    assert str(uid) in out and "MISSING" in out and "talk.mp4" in out
    async with wired["sm"]() as s:
        assert (await prod._load(s, uid, ws)).status == "failed"  # the report wrote nothing

    await fr.apply(uid)
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
    assert row.status == "uploaded" and row.storage_path == str(folder / "talk.mp4")
    assert (folder / "talk.mp4").read_bytes() == b"joined"


async def test_apply_puts_the_edited_video_back_when_one_was_made(wired, tmp_path, monkeypatch, capsys):
    """12-Dec: "Talk with Jack, 24 Nov" had an edit. --apply brings that edit back as it
    was (edited, Watch the edit), instead of leaving it to be edited all over again."""
    monkeypatch.setattr(fr, "async_session", wired["sm"])
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    original = tmp_path / "talk-jack.mp4"
    original.write_bytes(b"original")
    edit = tmp_path / "talk-jack-edited.mp4"
    edit.write_bytes(b"edited")
    edit.with_suffix(".srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n")
    (tmp_path / ".talk-jack-edited.rendering.mp4").write_bytes(b"half")  # a dead render: never picked
    ws, uid = await seed(wired["sm"], original, spoken("Hello there. Few clicks came in."))
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
        row.status, row.status_detail, row.edited_path = "failed", "Interrupted: the render stopped.", None
        row.archived_at = datetime(2026, 12, 1)
        await s.commit()

    await fr.report("selling is the first", None, None)
    assert "edit left: " + str(edit) in capsys.readouterr().out

    await fr.apply(uid)
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
    assert row.status == "edited" and row.edited_path == str(edit) and row.status_detail is None
    assert row.captions_path == str(edit.with_suffix(".srt")) and row.archived_at is None
    assert row.storage_path == str(original) and original.read_bytes() == b"original"


async def test_apply_keeps_the_videos_own_edit_when_it_is_still_there(wired, tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "async_session", wired["sm"])
    original = tmp_path / "take.mp4"
    original.write_bytes(b"original")
    own = tmp_path / "take-abc-edited.mp4"
    own.write_bytes(b"his edit")
    ws, uid = await seed(wired["sm"], original, spoken("Hello there. Few clicks came in."))
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
        row.status, row.edited_path, row.render_ref = "failed", str(own), "r1"
        await s.commit()
    newer = tmp_path / "take-zzz-edited.mp4"
    newer.write_bytes(b"another")
    await fr.apply(uid)
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
    assert row.status == "edited" and row.edited_path == str(own) and row.render_ref == "r1"


async def test_apply_puts_back_a_found_edit_when_the_original_and_the_talk_are_gone(wired, tmp_path, monkeypatch):
    """The Jack case (10-Dec): talk.mp4 gone, the talk's folder empty. A copy of the edit
    put back where it belongs still brings the video back as edited."""
    monkeypatch.setattr(fr, "async_session", wired["sm"])
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    ws, uid = await seed(wired["sm"], tmp_path / "gone.mp4", spoken("Hello there. Few clicks came in."))
    talk_id = uuid.uuid4()
    folder = agent_talks.talk_folder(tmp_path, ws, talk_id)
    folder.mkdir(parents=True)  # exists, empty: no joined file, no pieces
    found = folder / "talk-edited.mp4"
    found.write_bytes(b"the edit, found on another drive")
    async with wired["sm"]() as s:
        s.add(AgentTalk(id=talk_id, workspace_id=ws, agent="jack", call_id="c", started_at=datetime(2026, 11, 24, 15),
                        mime_type="video/mp4", file_extension="mp4", status="finished", join_meta={}, upload_id=uid))
        row = await prod._load(s, uid, ws)
        row.status, row.edited_path = "failed", str(folder / "talk-edited.mp4.old")
        await s.commit()
    await fr.apply(uid)
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
    assert row.status == "edited" and row.edited_path == str(found)
