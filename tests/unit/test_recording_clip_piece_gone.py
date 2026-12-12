"""A clip whose first piece is not on the server answers a lasting refusal (T-28628).

11-Dec-2026: two clips of one take set had every piece row on the server, but the
first piece's file was not there. Each finish read the missing file and crashed
(500), so his phone took it for a passing failure and asked again on every TCE page
open, 320 times that day. The phone stops for good on a 422 (recording-resume.js,
workspace-sw.js), so the server now says, as a 422, which piece is missing. A piece
the phone sends again is written back, so a phone that still holds it can recover.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest

from tce.production import sessions
from tests.unit.test_recording_sessions import packet_fixture


async def _clip_with_pieces(db, tmp_path, count):
    ws = uuid.uuid4()
    candidate, packet = await packet_fixture(db, ws)
    recording = await sessions.create_session(db, ws, candidate.id, packet.id)
    clip = await sessions.create_clip(db, ws, recording.id, "local-a1", "video/webm", "webm")
    bodies = [f"piece-{n}".encode() for n in range(count)]
    for n, body in enumerate(bodies):
        await sessions.store_chunk(db, ws, clip.id, n, body, hashlib.sha256(body).hexdigest(), tmp_path)
    folder = tmp_path / str(ws) / str(recording.id) / str(clip.id)
    return ws, clip, bodies, folder


async def _valid(_path):
    return {"has_audio": True, "has_video": True, "duration_s": 2.0}


async def test_a_missing_first_piece_is_a_lasting_refusal_naming_it(editorial_session, tmp_path):
    ws, clip, _bodies, folder = await _clip_with_pieces(editorial_session, tmp_path, 3)
    (folder / "000000.part").unlink()

    for _ in range(2):  # asked again, the same answer: nothing changes between asks
        with pytest.raises(sessions.RecordingSessionError, match="piece 1 of 3") as caught:
            await sessions.finalize_clip(
                editorial_session, ws, clip.id, tmp_path, active_duration_s=2.0, prober=_valid
            )
        assert "not on the server" in str(caught.value)
    assert clip.status == "recording"
    assert not (folder / "clip.webm").exists()


async def test_several_missing_pieces_are_all_named(editorial_session, tmp_path):
    ws, clip, _bodies, folder = await _clip_with_pieces(editorial_session, tmp_path, 4)
    (folder / "000000.part").unlink()
    (folder / "000002.part").unlink()

    with pytest.raises(sessions.RecordingSessionError, match="pieces 1 and 3 of 4"):
        await sessions.finalize_clip(
            editorial_session, ws, clip.id, tmp_path, active_duration_s=2.0, prober=_valid
        )


async def test_a_piece_sent_again_is_written_back_and_the_clip_closes(editorial_session, tmp_path):
    ws, clip, bodies, folder = await _clip_with_pieces(editorial_session, tmp_path, 2)
    (folder / "000000.part").unlink()

    again = await sessions.store_chunk(
        editorial_session, ws, clip.id, 0, bodies[0], hashlib.sha256(bodies[0]).hexdigest(), tmp_path
    )
    assert (folder / "000000.part").read_bytes() == bodies[0]
    assert again.sequence == 0

    ready = await sessions.finalize_clip(
        editorial_session, ws, clip.id, tmp_path, active_duration_s=2.0, prober=_valid
    )
    assert ready.status == "ready"
    assert (folder / "clip.webm").read_bytes() == b"".join(bodies)
