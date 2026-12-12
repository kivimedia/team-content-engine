"""The weekly writer skips fresh work and backs off after interrupted attempts."""

from datetime import UTC, datetime, timedelta
import importlib.util
from pathlib import Path
import time
import uuid

import httpx
import pytest


@pytest.mark.parametrize("succeeds", [True, False])
def test_weekly_checkpoint(tmp_path, monkeypatch, succeeds):
    pytest.importorskip("fcntl")
    path = Path(__file__).parents[2] / "scripts/business_trends_week.py"
    spec = importlib.util.spec_from_file_location("business_trends_week", path)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    ws = uuid.uuid4()
    now = datetime(2026, 12, 12, tzinfo=UTC)
    monkeypatch.setattr(worker.library, "store_path", lambda w: tmp_path / str(w) / "hooks.json")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    requests = []

    def mock(request):
        assert request.headers["X-Workspace-Id"] == str(ws)
        requests.append((request.method, request.url.path.split("/")[-1]))
        status = "ready" if succeeds else "failed"
        return httpx.Response(200, json={"state": "writing" if request.method == "POST" else status})

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(mock)) as api:
        outcome = "ready" if succeeds else "failed"
        assert worker.prepare(ws, now, api) == outcome
        delay = timedelta(days=7) if succeeds else timedelta(hours=12)
        assert worker.prepare(ws, now + delay - timedelta(seconds=1), api) == "waiting"
        assert requests == [("POST", "refresh"), ("GET", "writer")]
        assert worker.prepare(ws, now + delay, api) == outcome
        assert requests == [("POST", "refresh"), ("GET", "writer")] * 2
