"""An installed browser must not mix studio scripts or styles from two releases."""

import re
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.api import dashboard


def test_workspace_replaces_legacy_cache_keys_and_revalidates_future_studio_assets(monkeypatch):
    monkeypatch.setattr(dashboard, "_workspace_enabled", AsyncMock(return_value=True))
    app = FastAPI()
    app.include_router(dashboard.router)
    with TestClient(app) as client:
        shell = client.get("/hooks")
        links = re.findall(r'(?:src|href)="([^"]+)"', shell.text)
        for name in ("creator-studio.js", "creator-studio.css", "creator-research.js"):
            url, = [link for link in links if urlsplit(link).path == name]
            assert urlsplit(url).query, f"{name} still points at the old heuristically fresh URL"
            asset = client.get("/" + url)
            assert asset.status_code == 200 and asset.content
            assert "no-cache" in asset.headers["cache-control"]
