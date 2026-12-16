"""The studio pilot must never serve the owner's personal proof clips to a client."""

import uuid

from starlette.requests import Request

from tce.api import private_access
from tce.api.routers import hooks
from tce.settings import settings


def test_pilot_can_enter_without_opening_studios_for_another_workspace(monkeypatch):
    pilot, other = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(settings, "studio_pilot_workspaces", str(pilot))
    for path in ("/make", "/trends", "/hooks", "/api/v1/hooks", "/api/v1/hooks/whip-in/preview"):
        assert private_access.scoped_path_allowed(path, pilot)
        assert not private_access.scoped_path_allowed(path, other)
    assert not private_access.scoped_path_allowed("/book", pilot)


def test_scoped_pilot_preview_uses_a_neutral_demo(monkeypatch):
    import asyncio

    pilot = uuid.uuid4()
    monkeypatch.setattr(settings, "studio_pilot_workspaces", str(pilot))
    monkeypatch.setattr(hooks, "scoped_editor_workspace", lambda key: pilot if key == "demo" else None)
    clip = asyncio.run(hooks.get_preview("whip-in", Request({"type": "http", "headers": []}), ws=pilot, x_tce_editor_key="demo"))
    assert clip.media_type == "video/mp4"
    assert clip.path.parent.name == "studio_demos"
    assert clip.path.is_file()


async def test_each_format_and_practice_clip_have_playable_packaged_assets():
    import pytest
    from fastapi import HTTPException

    pilot = uuid.uuid4()
    request = Request({"type": "http", "headers": []})
    sample = await hooks.practice_clip(request, ws=pilot)
    assert sample.path.is_file() and sample.media_type == "video/mp4"
    for slug in hooks.formats.BY_ID:
        response = await hooks.format_studio_example(slug, request, ws=pilot)
        assert response.media_type == "video/mp4"
        assert response.path.read_bytes()[4:8] == b"ftyp", slug
    with pytest.raises(HTTPException) as error:
        await hooks.format_studio_example("unknown", request, ws=pilot)
    assert error.value.status_code == 404


async def test_kept_export_is_identical_and_survives_replacement(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import pytest
    from fastapi import HTTPException
    from tce.api.routers import production, studio_preview

    request = Request({"type": "http", "headers": []})
    ref = "4ad6f50"
    source = tmp_path / "source.mp4"
    edit = tmp_path / "edit.mp4"
    source.write_bytes(b"source")
    sample = (hooks.Path(hooks.__file__).resolve().parents[2] / "hooks" / "studio_demos" / "proof-pop.mp4").read_bytes()
    edit.write_bytes(sample)
    media = edit.stat()
    production._write_render_sidecar(edit, {"render_ref":ref,"file_size":media.st_size,"file_mtime_ns":media.st_mtime_ns})
    receipt = {"hook_id":"proof-pop","state":"applied","inputs":{"proof_picture":"picture-1"}}
    row = SimpleNamespace(storage_path=str(source), edited_path=str(edit), render_ref=ref,
                          edit_plan={"studio_revisions":{ref:receipt}}, original_filename="flowers.mp4")
    ws, upload_id = uuid.uuid4(), uuid.uuid4()

    async def own_upload(_db, workspace, target):
        if workspace != ws or target != upload_id:
            raise HTTPException(404)
        return row

    monkeypatch.setattr(studio_preview, "_upload", own_upload)
    db = SimpleNamespace(refresh=AsyncMock())
    with pytest.raises(HTTPException) as obsolete:
        await studio_preview.keep_cut(upload_id, "stale", ws, db)
    assert obsolete.value.status_code == 409

    async def race(item, *, with_for_update):
        assert with_for_update
        item.render_ref = "newer"

    db.refresh.side_effect = race
    with pytest.raises(HTTPException) as replaced:
        await studio_preview.keep_cut(upload_id, ref, ws, db)
    assert replaced.value.status_code == 409
    assert not (studio_preview._kept_dir(row) / ref / "cut.json").exists()
    row.render_ref = ref
    db.refresh = AsyncMock()
    kept = await studio_preview.keep_cut(upload_id, ref, ws, db)
    db.refresh.assert_awaited_once_with(row, with_for_update=True)
    assert kept["opening"] == receipt
    edit.write_bytes(b"later edit")
    row.render_ref = "newref"
    assert await studio_preview.keep_cut(upload_id, ref, ws, None) == kept
    assert (await studio_preview.kept_versions(upload_id, ws, None))["versions"] == [kept]
    assert (await studio_preview.saved_file(upload_id, ref, request, True, ws, None)).path.read_bytes() == sample
    with pytest.raises(HTTPException) as denied:
        await studio_preview.saved_file(upload_id, ref, request, False, uuid.uuid4(), None)
    assert denied.value.status_code == 404
