"""A take recorded by two recorders at once. Synthetic data.

10-Dec (T-28457): his 9-Dec walk never reached editing. A second press on Record came
while the first was still opening the camera and asking for a clip, so two recorders
ran on the same take and both wrote into one clip, counting pieces together: even
pieces were one recording, odd pieces the other. The joined file could not be read
("ffprobe could not read the assembled recording") and his phone was told no every
seven seconds, the bar standing still.

- the studio starts one recorder however fast Record is pressed twice;
- a clip that already holds two recordings is built from the whole one (its own
  header, the most pieces); the other one's pieces stay on disk;
- a normal clip is joined exactly as before, and a piece that could belong to
  either recording is never guessed.
"""

from __future__ import annotations

import hashlib
import struct
import uuid

import pytest

from tce.production import sessions
from tests.unit.test_recording_sessions import packet_fixture
from tests.unit.test_recording_studio_mobile import studio  # noqa: F401 - fixture
from tests.unit.test_recording_studio_walk_safety import LANDSCAPE_CAMERA, _studio_page


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _header(tag: bytes) -> bytes:
    return _box(b"ftyp", b"isom\x00\x00\x02\x00isomiso6") + _box(b"moov", tag * 8)


def _fragment(number: int, tag: bytes) -> bytes:
    mfhd = _box(b"mfhd", b"\x00\x00\x00\x00" + struct.pack(">I", number))
    return _box(b"moof", mfhd + _box(b"traf", tag * 4)) + _box(b"mdat", tag * 32)


async def _clip_with(db, ws, tmp_path, pieces: list[bytes]):
    _candidate, packet = await packet_fixture(db, ws)
    recording = await sessions.create_session(db, ws, _candidate.id, packet.id)
    clip = await sessions.create_clip(db, ws, recording.id, f"local-{uuid.uuid4()}", "video/mp4", "mp4")
    for sequence, body in enumerate(pieces):
        await sessions.store_chunk(db, ws, clip.id, sequence, body, hashlib.sha256(body).hexdigest(), tmp_path)
    return clip


def _reader(seen: list[bytes]):
    async def probe(path):
        seen.append(open(path, "rb").read())
        return {"has_audio": True, "has_video": True, "duration_s": 181.0}

    return probe


async def test_a_clip_two_recorders_wrote_into_is_built_from_the_whole_one(editorial_session, tmp_path):
    ws = uuid.uuid4()
    # The order his 107 pieces came in: A's first fragments, then B's header, then turns.
    a1, b_head, a2, b1, a3, b2, b3 = (
        _fragment(1, b"A") + _fragment(2, b"A"),
        _header(b"B"),
        _fragment(3, b"A"),
        _fragment(1, b"B") + _fragment(2, b"B"),
        _fragment(4, b"A"),
        _fragment(3, b"B"),
        _fragment(4, b"B"),
    )
    clip = await _clip_with(editorial_session, ws, tmp_path, [a1, b_head, a2, b1, a3, b2, b3])
    seen: list[bytes] = []

    ready = await sessions.finalize_clip(
        editorial_session, ws, clip.id, tmp_path, active_duration_s=181.0, prober=_reader(seen)
    )

    assert seen == [b_head + b1 + b2 + b3], "the clip was not built from recording B alone"
    assert ready.status == "ready"
    assert ready.timing_meta["two_recorders"] == {"recordings": 2, "kept_pieces": 4, "set_aside_pieces": 3}
    # Recording A is still on disk, piece for piece.
    stored = sorted((tmp_path / str(ws)).rglob("*.part"))
    assert len(stored) == 7


async def test_a_normal_clip_is_joined_exactly_as_before(editorial_session, tmp_path):
    ws = uuid.uuid4()
    pieces = [_header(b"C"), _fragment(1, b"C") + _fragment(2, b"C"), _fragment(3, b"C"), _fragment(4, b"C")]
    clip = await _clip_with(editorial_session, ws, tmp_path, pieces)
    seen: list[bytes] = []

    ready = await sessions.finalize_clip(
        editorial_session, ws, clip.id, tmp_path, active_duration_s=9.0, prober=_reader(seen)
    )

    assert seen == [b"".join(pieces)]
    assert "two_recorders" not in ready.timing_meta


async def test_a_piece_that_could_belong_to_either_recording_is_not_guessed(editorial_session, tmp_path):
    ws = uuid.uuid4()
    # After the third piece both recordings end at fragment 1, so a fragment 2 fits both.
    pieces = [_fragment(1, b"A"), _header(b"B"), _fragment(1, b"B"), _fragment(2, b"X")]
    clip = await _clip_with(editorial_session, ws, tmp_path, pieces)
    seen: list[bytes] = []

    await sessions.finalize_clip(
        editorial_session, ws, clip.id, tmp_path, active_duration_s=3.0, prober=_reader(seen)
    )

    assert seen == [b"".join(pieces)]


pytest.importorskip("playwright.sync_api")

# Counts every recorder made and every clip asked for, and holds the clip request for
# 1.5 s: the slow signal of a walk, the window the second press fell into.
COUNT_AND_HOLD = """
window.__recorders = 0;
const RealRecorder = window.MediaRecorder;
window.MediaRecorder = class extends RealRecorder {
  constructor(...args) { super(...args); window.__recorders += 1; }
};
window.__clipAsks = 0;
const realFetch = window.fetch.bind(window);
window.fetch = async (url, options) => {
  if (/recording-sessions\\/[^/]+\\/clips$/.test(String(url)) && (options?.method || 'GET') === 'POST') {
    window.__clipAsks += 1;
    await new Promise((r) => setTimeout(r, 1500));
  }
  return realFetch(url, options);
};
"""


def test_two_quick_presses_on_record_start_one_recorder(studio):  # noqa: F811
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, context, page = _studio_page(pw, studio["base"], LANDSCAPE_CAMERA, COUNT_AND_HOLD)
        page.wait_for_function("() => !document.getElementById('recordButton').disabled", timeout=60000)
        # Record, and Record again 300 ms later, while the first is still waiting for its clip.
        page.evaluate(
            "() => { const b = document.getElementById('recordButton'); b.click();"
            " setTimeout(() => b.click(), 300); }"
        )
        page.wait_for_function(
            "() => document.getElementById('studioView').classList.contains('is-recording')", timeout=30000
        )
        page.wait_for_timeout(4000)
        made = page.evaluate("() => ({recorders: window.__recorders, clips: window.__clipAsks})")
        context.close()
        browser.close()

    assert made == {"recorders": 1, "clips": 1}, f"a second press started a second recording: {made}"
