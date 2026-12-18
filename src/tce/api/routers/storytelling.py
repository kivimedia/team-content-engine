"""The owner storytelling recorder. No public static media or client workspace access."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from tce.api.private_access import _authenticate, require_private_workspace
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.db.workspace_filter import owner_workspace_ids
from tce.hooks import story_catalog, story_sessions as sessions
from tce.settings import settings

_HEADERS = {
    "Cache-Control": "private, no-store",
    "Vary": "Authorization, X-TCE-Editor-Key, X-Workspace-Id",
}


def story_test(ws: uuid.UUID) -> bool:
    """18-Dec (T-29878): an internal team test workspace may record, into its OWN store, so
    team tests never land on the owner's shelf. The studio pilot list alone never opens it."""
    listed = {e.strip().lower() for e in settings.story_test_workspaces.split(",") if e.strip()}
    return str(ws).lower() in listed


def owner(response: Response, ws: uuid.UUID = Depends(require_private_workspace)):
    is_owner = ws in owner_workspace_ids() and str(ws) == str(settings.editor_default_workspace_id)
    if not is_owner and not story_test(ws):
        raise HTTPException(403, "Story recording is available to the owner only.")
    response.headers.update(_HEADERS)
    return ws


Owner = Annotated[uuid.UUID, Depends(owner)]
async def _access(
    authorization: str | None = Header(None),
    x_tce_editor_key: str | None = Header(None),
) -> None:
    """require_private_access, except a scoped login whose OWN workspace is a story test one."""
    principal, scoped_ws = _authenticate(authorization, x_tce_editor_key)
    if principal == "scoped" and not story_test(scoped_ws):
        raise HTTPException(status_code=403, detail="Not available for this login")


router = APIRouter(prefix="/business/storytelling", dependencies=[Depends(_access)])


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    format_id: str = Field(min_length=1, max_length=64)


class Start(Selection):
    lines: list[str] | None = Field(None, min_length=1, max_length=6)


class Adapt(Selection):
    topic: str = Field("", max_length=300)


async def _run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except sessions.Problem as exc:
        raise HTTPException(exc.status, detail=str(exc)) from None
    except OSError:
        raise HTTPException(
            503, detail="Recording storage is unavailable. Keep your clip and retry."
        ) from None


@router.get("")
async def shelf(ws: Owner):
    history = await _run(sessions.history, ws)
    latest = {}
    for row in history:
        latest.setdefault(row["format_id"], row)
    return {
        "history": history,
        "formats": story_catalog.formats(),
        "sessions": list(latest.values()),
        "can_adapt": settings.llm_provider == "subscription",
    }


@router.post("/adapt")
async def adapt(body: Adapt, ws: Owner, sm=Depends(get_editorial_sessionmaker)):
    from tce.hooks import story_writer

    try:
        lines = await story_writer.write(sm, ws, body.format_id, body.topic)
        return {"lines": lines}
    except sessions.Problem as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.post("/sessions")
async def start(body: Start, ws: Owner):
    return await _run(sessions.create, ws, body.format_id, body.lines)


@router.get("/sessions/{session_id}")
async def session(session_id: uuid.UUID, ws: Owner):
    return await _run(sessions.read, ws, session_id)


@router.put("/sessions/{session_id}/takes/{step_id}")
async def take(
    session_id: uuid.UUID,
    step_id: str,
    request: Request,
    ws: Owner,
    content_length: int | None = Header(None),
):
    if (content_length or 0) > sessions.MAX_BYTES:
        raise HTTPException(413, "Keep each take under 128 MB.")
    path, step, revision = await _run(sessions.prepare, ws, session_id, step_id)
    try:
        size = 0
        with path.open("xb") as stream:
            async for chunk in request.stream():
                size += len(chunk)
                if size > sessions.MAX_BYTES:
                    raise HTTPException(413, "Keep each take under 128 MB.")
                if chunk:
                    await asyncio.to_thread(stream.write, chunk)
        request_id = request.headers.get("X-Request-ID")
        if request_id and len(request_id) > 96:
            raise HTTPException(422, "Invalid take identifier.")
        return await _run(sessions.accept, path, step, revision, request_id)
    except OSError:
        raise HTTPException(503, "Could not save your take. Keep the clip and retry.") from None
    finally:
        path.unlink(missing_ok=True)


@router.post("/sessions/{session_id}/finish")
async def finish(session_id: uuid.UUID, ws: Owner):
    return await _run(sessions.finish, ws, session_id)


@router.get("/sessions/{session_id}/previous")
async def previous(session_id: uuid.UUID, ws: Owner):
    path, _ = await _run(sessions.previous_output, ws, session_id)
    return FileResponse(path, media_type="video/mp4", headers=_HEADERS)


@router.get("/sessions/{session_id}/output")
async def output(session_id: uuid.UUID, ws: Owner, download: bool = False):
    path, key = await _run(sessions.output, ws, session_id)
    return FileResponse(
        path,
        media_type="video/mp4",
        headers=_HEADERS,
        filename=f"{key}.mp4",
        content_disposition_type="attachment" if download else "inline",
    )
