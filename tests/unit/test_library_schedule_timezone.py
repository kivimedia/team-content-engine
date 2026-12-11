"""9-Dec: Ziv's (the owner's) schedule box is on Israel time; any other workspace keeps
the browser's own clock."""

from __future__ import annotations

from tests.unit.test_jennifer_flow import (  # noqa: F401  (fixtures)
    auth, client, prod, seed, spoken, wired,
)
from tce.db import workspace_filter
from tce.editorial import library


async def test_only_the_owner_library_schedules_in_israel_time(wired, tmp_path, monkeypatch):
    src = tmp_path / "b.wav"
    src.write_bytes(b"RIFF")
    ws, _uid = await seed(wired["sm"], src, spoken("Hello there. Few clicks came in."))
    monkeypatch.setattr(workspace_filter, "owner_workspace_ids", lambda: {ws})
    async with wired["sm"]() as s:
        assert (await library.list_library(s, ws))["schedule_timezone"] == "Asia/Jerusalem"
    monkeypatch.setattr(workspace_filter, "owner_workspace_ids", lambda: set())
    async with wired["sm"]() as s:
        assert "schedule_timezone" not in await library.list_library(s, ws)
