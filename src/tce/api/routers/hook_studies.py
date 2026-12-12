"""Owner's weekly creator study. Reading never spends YouTube quota."""

import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from tce.api.private_access import require_private_access, require_private_workspace
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.hooks import studio_outcomes
from tce.hooks import weekly_study as study

router = APIRouter(prefix="/hooks/studies", tags=["hooks"])
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=220)]


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    zero: Note
    one: Note
    three: Note
    line: Note
    audio: Note
    question: Note
    effort: Note
    hook: Note
    prototype_version: Note
    upload_id: Note
    render_ref: Note
    checked_sound: bool
    checked_muted: bool
    checked_mobile: bool


async def owner(
    response: Response,
    ws: uuid.UUID = Depends(require_private_workspace),
    authenticated: None = Depends(require_private_access),
) -> uuid.UUID:
    if ws not in study.owner_workspace_ids():
        raise HTTPException(403, "Owner workspace required")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization, X-TCE-Editor-Key, X-Workspace-Id"
    return ws


@router.get("/panel.js", include_in_schema=False)
def panel() -> FileResponse:
    return FileResponse(
        Path(__file__).parents[1] / "weekly-study.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


async def trials(sm, ws):
    page = await studio_outcomes.page(sm, ws)
    return [
        {k: t[k] for k in ("hook_id", "upload_id", "render_ref", "title")}
        for t in page["openings"]
        if t["hook_id"] in study.EXPERIMENTS
    ]


@router.get("")
async def latest(ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)):
    saved = study.load(ws)
    if not saved.get("videos"):
        return {**saved, "videos": [], "prototypes": {}, "trials": []}
    return {
        **saved,
        "videos": study.entries(ws),
        "prototypes": await study.prototypes(ws),
        "trials": await trials(sm, ws),
    }


@router.post("/{video_id}/approve")
async def approve(
    video_id: str,
    body: Observation,
    ws: uuid.UUID = Depends(owner),
    sm: Any = Depends(get_editorial_sessionmaker),
):
    try:
        return await study.approve(ws, video_id, body.model_dump(), await trials(sm, ws))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
