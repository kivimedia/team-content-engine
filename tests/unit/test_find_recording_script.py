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
