"""Original take labels on the Continue recording queue."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tce.editorial import continuation, news_rules
from tce.hooks import catalog, edit_open, formats, library


@pytest.fixture
def take(tmp_path, monkeypatch):
    ws, cid, pid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    upload = SimpleNamespace(
        workspace_id=ws,
        candidate_id=cid,
        packet_id=pid,
        id=uuid.uuid4(),
        continuation={"state": "waiting"},
        storage_path=str(tmp_path / "first.mp4"),
        edit_plan={},
        duration_s=20,
        created_at=datetime.now(UTC),
    )
    return upload


async def _queue(upload):
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalars=lambda: [upload])
    db.get.side_effect = [
        SimpleNamespace(
            id=upload.candidate_id,
            workspace_id=upload.workspace_id,
            title="Test",
            lesson="Why",
            gates={"_video_format": "medium"},
        ),
        SimpleNamespace(
            id=upload.packet_id,
            workspace_id=upload.workspace_id,
            version=1,
            bullets=[],
            public_safety={},
            script_phrases=["The result."],
            selected_hook_id=None,
            beats=[],
            interviewer_prompt=None,
            hook_options=[],
        ),
    ]
    return (await continuation.waiting_list(db, upload.workspace_id))[0]


@pytest.mark.asyncio
async def test_queue_keeps_the_original_take_choices_out_of_the_coaching_steps(take, monkeypatch):
    monkeypatch.setattr(news_rules, "owner_policy", lambda ws: ws == take.workspace_id)
    cid = str(take.candidate_id)
    take.edit_plan["studio_opening"] = edit_open.version(
        "proof-pop", cid, take.packet_id, {"proof_picture": "private-attachment"}
    )
    monkeypatch.setattr(
        library,
        "read_store",
        lambda _: {
            "weeks": {},
            "video_openings": {cid: "whip-in"},
            "format_packets": {
                str(take.packet_id): {"candidate_id": cid, "format_id": "what-it-costs"}
            },
            "format_weeks": {"2026-12-07": [{"candidate_id": cid, "format_id": "never-again"}]},
        },
    )
    row = await _queue(take)
    assert row["assigned_visual_hook_name"] == catalog.BY_ID["proof-pop"].name
    assert row["assigned_trend_name"] == formats.BY_ID["what-it-costs"].name
    assert row["video_length"] == "medium"
    assert row["hook_options"] == [] and "visual_hooks" not in row and "trend_formats" not in row
    assert "private-attachment" not in str(row)


@pytest.mark.asyncio
async def test_continue_legacy_takes_without_an_assignment_have_no_label(take):
    row = await _queue(take)
    assert row["video_length"] == "regular"
    assert row["assigned_visual_hook_name"] is None
    assert row["assigned_trend_name"] is None


@pytest.mark.asyncio
async def test_read_capture_sidecar_and_keep_explicit_opt_out(take, monkeypatch):
    cid = str(take.candidate_id)
    monkeypatch.setattr(
        library, "read_store", lambda _: {"weeks": {}, "video_openings": {cid: "whip-in"}}
    )
    edit_open.capture(take.storage_path, edit_open.version("proof-pop", cid, take.packet_id, {}))
    assert (await _queue(take))["assigned_visual_hook_name"] == catalog.BY_ID["proof-pop"].name
    take.edit_plan["studio_opening"] = edit_open.version(None, cid, take.packet_id, {})
    assert (await _queue(take))["assigned_visual_hook_name"] is None


@pytest.mark.asyncio
async def test_existing_edit_receipts_win_over_later_picks(take, monkeypatch):
    cid = str(take.candidate_id)
    take.edit_plan["creatorz"] = {
        "studio_receipt": {"id": "proof-pop", "state": "applied"},
        "format_receipt": {"id": "never-again", "state": "applied"},
    }
    monkeypatch.setattr(
        library,
        "read_store",
        lambda _: {
            "weeks": {},
            "video_openings": {cid: "whip-in"},
            "format_weeks": {"2026-12-07": [{"candidate_id": cid, "format_id": "what-it-costs"}]},
        },
    )
    row = await _queue(take)
    assert row["assigned_visual_hook_name"] == catalog.BY_ID["proof-pop"].name
    assert row["assigned_trend_name"] == formats.BY_ID["never-again"].name
