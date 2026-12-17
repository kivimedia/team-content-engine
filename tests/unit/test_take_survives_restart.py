"""A take still being edited when TCE restarts is picked up again (T-29665). Synthetic data.

16-Dec: a release restarted TCE while a just-recorded take was being transcribed. The
shutdown cancelled the automatic edit, and its clean-up cleared the mark that tells the
restart to carry on, so nothing resumed it: the take went to interrupted with no words
and the recording page offered the same idea again as if it was never recorded.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime

import pytest

from tce.api.routers import production as prod
from tce.models.editorial import RecordingUpload, TopicCandidate


@pytest.fixture
def wired(monkeypatch, editorial_sessionmaker):
    monkeypatch.setattr(prod, "session_factory", lambda: editorial_sessionmaker)
    monkeypatch.setattr(prod.settings, "production_auto_edit", True)
    return editorial_sessionmaker


async def seed(sm) -> tuple[uuid.UUID, uuid.UUID]:
    ws = uuid.uuid4()
    async with sm() as s:
        cand = TopicCandidate(
            workspace_id=ws, week_start=datetime(2026, 12, 14), moment_ids=["m"],
            title="Build what the client asked for first", lesson="l", audience="a",
            public_angle="p", gates={}, status="recorded",
        )
        s.add(cand)
        await s.flush()
        up = RecordingUpload(
            workspace_id=ws, candidate_id=cand.id, original_filename="canonical.mp4",
            storage_path="/tmp/canonical.mp4", sha256=uuid.uuid4().hex * 2, status="uploaded",
            transcript=None, duration_s=140.0,
        )
        s.add(up)
        await s.commit()
        return ws, up.id


async def _cut_mid_transcription(wired, monkeypatch) -> tuple[uuid.UUID, uuid.UUID]:
    started = asyncio.Event()

    async def hangs(upload_id, ws, attempt):
        started.set()
        await asyncio.Event().wait()  # the transcription a restart cuts off

    monkeypatch.setattr(prod, "_run_transcription", hangs)
    ws, uid = await seed(wired)
    task = asyncio.create_task(prod.auto_edit(uid, ws))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()  # what a shutdown does to the edit still running
    with pytest.raises(asyncio.CancelledError):
        await task
    return ws, uid


async def test_a_restart_mid_transcription_keeps_the_mark_that_resumes_the_edit(wired, monkeypatch):
    ws, uid = await _cut_mid_transcription(wired, monkeypatch)
    async with wired() as s:
        row = await prod._load(s, uid, ws)
    assert prod.AUTO_MARK in (row.job_ids or []), "the restart would find nothing to resume"
    assert uid not in prod._auto_editing


async def test_the_restart_resumes_the_cut_take_and_it_gets_its_words(wired, monkeypatch):
    ws, uid = await _cut_mid_transcription(wired, monkeypatch)
    resumed: list[uuid.UUID] = []

    async def edit_again(upload_id, ws_):
        resumed.append(upload_id)

    monkeypatch.setattr(prod, "auto_edit", edit_again)
    spawned: list = []
    monkeypatch.setattr(prod, "_spawn", lambda coro: spawned.append(asyncio.ensure_future(coro)))
    await prod.resume_auto_work()
    await asyncio.gather(*spawned)
    assert uid in resumed


async def test_an_edit_that_fails_still_lets_go_of_the_video(wired, monkeypatch):
    async def breaks(upload_id, ws, attempt):
        raise RuntimeError("disk said no")

    monkeypatch.setattr(prod, "_run_transcription", breaks)
    ws, uid = await seed(wired)
    await prod.auto_edit(uid, ws)
    async with wired() as s:
        row = await prod._load(s, uid, ws)
    assert prod.AUTO_MARK not in (row.job_ids or [])
