"""One explicit recording action binds a checked script, opening and outcome identity."""

import uuid

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from tce.api.private_access import require_private_workspace
from tce.api.routers import hooks, production
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.db.session import get_db
from tce.hooks import ready_scripts, library
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.settings import settings


@pytest.mark.asyncio
async def test_record_one_ready_script_without_moving_prior_picks(
    tmp_path, monkeypatch, editorial_sessionmaker
):
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    app = FastAPI()
    app.include_router(hooks.router)
    app.include_router(production.router)
    app.dependency_overrides[hooks.require_owner] = lambda: ws
    app.dependency_overrides[require_private_workspace] = lambda: ws
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: editorial_sessionmaker

    async def session():
        async with editorial_sessionmaker() as db:
            yield db
            await db.commit()

    app.dependency_overrides[get_db] = session
    storage = library.read_store(ws)
    storage["video_openings"] = {"previous": "whip-in"}
    library.write_store(ws, storage)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        route = "/hooks/business"
        get = await client.get(route + "/scripts")
        assert get.status_code == 200 and "no-store" in get.headers["cache-control"]
        scripts = get.json()["scripts"]
        assert len(scripts) == 3 and all(row["lines"] for row in scripts)
        assert (await client.get(route + "/discovery")).status_code == 200
        script = scripts[0]
        script["confirmation"] = "This is accurate"

        async def shelf(*args):
            return {"scripts": scripts}

        monkeypatch.setattr(ready_scripts, "page", shelf)
        record = route + "/record"
        body = {"script_id": script["id"], "prep_seconds": 12}
        assert (await client.post(record, json=body)).status_code == 422
        assert (await client.post(record, json={"script_id": "stale"})).status_code == 409
        assert (
            await client.post(record, json={**body, "confirmed": True, "lines": [""]})
        ).status_code == 422
        body["confirmed"] = True
        start = await client.post(record, json=body)
        assert start.status_code == 200, start.text
        draft = start.json()
        assert draft["record_url"] and draft["status"] == "ready"
        assert (await client.post(record, json=body)).json() == draft
        cid = draft["candidate_id"]
        assert library.read_store(ws)["video_openings"]["previous"] == "whip-in"
        queue = await client.get("/production/recording-queue", params={"candidate": cid})
        idea = next(i for i in queue.json()["ideas"] if i["candidate_id"] == cid)
        assert idea["script_phrases"] == script["lines"]
        assert idea["visual_hooks"] and not idea.get("trend_formats")
        results = await client.get(route + "/results")
        assert results.status_code == 200, results.text
        row = next(r for r in results.json()["originals"] if r["candidate_id"] == cid)
        assert row["format_id"] == script["format_id"] and row["ready_id"] == body["script_id"]
        assert row["prep_seconds"] == 12 and row["latest"] is None
        saved = await client.post(
            route + "/results", json={"candidate_id": cid, "owner_seconds": 42}
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["originals"][0]["owner_seconds"] == 42
        async with editorial_sessionmaker() as db:
            for table in (RecordingPacket, TopicCandidate):
                assert (
                    await db.scalar(
                        select(func.count()).select_from(table).where(table.workspace_id == ws)
                    )
                    == 1
                )
        other = uuid.uuid4()
        app.dependency_overrides[hooks.require_owner] = lambda: other
        assert not (await client.get(route + "/results")).json()["originals"]
        assert (
            await client.post(route + "/results", json={"candidate_id": cid, "owner_seconds": 20})
        ).status_code in (400, 404, 422)
