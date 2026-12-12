"""A failed video's card says why it stopped, says "safe" only when the original is on
the disk, and offers Edit this now so a failed first edit can be tried again (9-Dec,
"Talk with Jack, 24 Nov")."""

from __future__ import annotations

from types import SimpleNamespace

from tests.unit.test_jennifer_flow import (  # noqa: F401  (fixtures)
    auth, client, prod, seed, spoken, wired,
)
from tce.editorial import library


def _row(path, **kw):
    base = dict(
        storage_path=str(path), status="failed", status_detail=None, edited_path=None,
        archived_at=None, job_ids=[], source="agent_talk", workspace_id=None,
        transcript=None, edit_plan={},
    )
    return SimpleNamespace(**{**base, **kw})


def test_safe_only_when_the_original_is_there(tmp_path):
    there = tmp_path / "talk.mp4"
    there.write_bytes(b"x")
    ok = library.failed_sentence(_row(there, status_detail="Automatic edit stopped: boom. The recording is safe."))
    assert ok.startswith(library.FAILED_SAFE)
    assert "What happened: Automatic edit stopped: boom." in ok
    assert ok.count("safe") == 1

    gone = library.failed_sentence(_row(tmp_path / "missing.mp4", status_detail="Automatic edit stopped: boom. The recording is safe."))
    assert gone.startswith(library.FAILED_MISSING)
    assert "is safe" not in gone


def test_no_reason_is_the_checked_sentence_alone(tmp_path):
    assert library.failed_sentence(_row(tmp_path / "nope.mp4")) == library.FAILED_MISSING


def test_a_failed_first_edit_offers_edit_this_now(tmp_path):
    there = tmp_path / "talk.mp4"
    there.write_bytes(b"x")
    assert library.offers_edit_now(_row(there))
    # Not while an edit holds it, not once it has an edit, not when the file is gone.
    assert not library.offers_edit_now(_row(there, job_ids=[library.AUTO_EDIT_MARK]))
    assert not library.offers_edit_now(_row(there, edited_path=str(tmp_path / "e.mp4")))
    assert not library.offers_edit_now(_row(tmp_path / "missing.mp4"))


async def test_the_library_card_shows_the_reason(wired, tmp_path):
    src = tmp_path / "a.wav"
    src.write_bytes(b"RIFF")
    ws, uid = await seed(wired["sm"], src, spoken("Hello there. Few clicks came in."))
    async with wired["sm"]() as s:
        row = await prod._load(s, uid, ws)
        row.status = "failed"
        row.status_detail = "Automatic edit stopped: the render ran out of memory. The recording is safe."
        await s.commit()
    async with wired["sm"]() as s:
        item = next(i for i in (await library.list_library(s, ws))["items"] if i["upload_id"] == str(uid))
    assert item["state_sentence"].startswith(library.FAILED_SAFE)
    assert "ran out of memory" in item["state_sentence"]
