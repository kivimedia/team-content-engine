"""Owner-only studio memory: real route, private credentials and in-memory editorial DB."""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from tce.api.routers import hooks
from tce.db.workspace_filter import set_workspace_context
from tce.editorial.feedback import record_feedback
from tce.models.editorial import TopicCandidate
from tce.models.editorial_workspace import TopicDecision
from tce.settings import settings


async def test_studio_recall_guards_and_retrieves_current_editorial_feedback(
    editorial_sessionmaker, monkeypatch,
):
    owner, other, target = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    owner_key, client_key = uuid.uuid4().hex, uuid.uuid4().hex
    monkeypatch.setattr(settings, "private_access_key", SecretStr(owner_key))
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{client_key}:{other}"))
    monkeypatch.setattr(settings, "owner_workspace_ids", str(owner))
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(owner))
    # Client studio pilots must not inherit owner voice privileges.
    monkeypatch.setattr(hooks, "studio_pilot", lambda ws: True)
    app = FastAPI()
    app.include_router(hooks.router)
    app.dependency_overrides[hooks.get_editorial_sessionmaker] = lambda: editorial_sessionmaker
    path = "/hooks/studio-memory"
    headers = {"Authorization": f"Bearer {owner_key}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers={"X-TCE-Editor-Key": client_key})).status_code == 403
        other_auth = {**headers, "X-Workspace-Id": str(other)}
        assert (await client.get(path, headers=other_auth)).status_code == 403
        blank = await client.get(path, headers=headers)
        assert blank.json() == {"preferences": [], "decisions": []}
        assert "no-store" in blank.headers["cache-control"]

        async with editorial_sessionmaker() as db:
            for n in range(8):
                ws = other if n == 7 else owner
                set_workspace_context(ws)
                cid = uuid.uuid4() if n else target
                db.add(TopicCandidate(
                    id=cid, workspace_id=ws, title=f"Topic {n}", week_start=datetime(2026, 12, 7),
                    moment_ids=[], lesson="Do not disclose", public_angle="test", audience="coaches",
                    status="proposed", gates={},
                ))
                await db.flush()
                if not n:
                    await record_feedback(db, ws, cid, kind="angle", note="Obsolete framing")
                    await record_feedback(db, ws, cid, kind="wording", note="Keep it spoken")
                await record_feedback(
                    db, ws, cid, kind="angle", rating="change_angle",
                    note=f"Show the screen {n} https://example.org/private mail@example.org",
                )
                db.add(TopicDecision(
                    workspace_id=ws, candidate_id=cid, decided_at=datetime(2026, 12, 1 + n),
                    decision=None if n == 6 else "away", note=f"Parked {n}",
                ))
            await db.commit()
        set_workspace_context(None)
        recent = (await client.get(path, headers=headers)).json()
        assert recent["preferences"][0]["title"] == "Topic 6"
        assert recent["decisions"][0]["title"] == "Topic 5"
        response = await client.get(path, params={"topic": str(target)}, headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert len(data["preferences"]) == len(data["decisions"]) == 4
        assert data["preferences"][0]["this_topic"] is True
        assert data["preferences"][0]["scope"] == "angle"
        assert data["preferences"][1]["scope"] == "wording"
        assert data["decisions"][0]["note"] == "Parked 0"
        assert "Show the screen 0" in response.text
        set_workspace_context(None)
        for excluded in ("example.org", "Topic 7", "Obsolete framing", "Do not disclose", "Parked 6"):
            assert excluded not in response.text


def test_studio_directions_are_separate_from_normal_and_client_briefs():
    root = Path(__file__).resolve().parents[2]
    seats = root / "deploy/voice-seat"
    studio = (seats / "tce-studio.md").read_text(encoding="utf-8")
    assert "studio_memory" in studio and "studio=true" in studio
    assert "tce-studio.md" in (root / "scripts/install-voice-seat.sh").read_text(encoding="utf-8")
    for path in [*seats.glob("*.json"), *seats.glob("*-brief.md")]:
        assert "studio_memory" not in path.read_text(encoding="utf-8")
