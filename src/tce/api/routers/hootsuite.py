"""Connect Hootsuite (8-Dec-2026, T-28067, The Integral Approach).

GET  /api/v1/hootsuite/status       what the Settings card shows (never a token)
POST /api/v1/hootsuite/connect      {"url": Hootsuite's sign-in page for this workspace}
POST /api/v1/hootsuite/disconnect   forget the connection (and revoke it at Hootsuite)
GET  /hootsuite/callback            where Hootsuite sends him back after Allow; then /hootsuite

Only workspaces in TCE_HOOTSUITE_WORKSPACES reach any of it (404 otherwise, as if it
did not exist). The callback sits behind the same sign-in as every other page, so it
only completes in the browser that started it, and only once (the state is used up).
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from tce.api.private_access import require_private_workspace
from tce.db.session import get_db
from tce.production import hootsuite

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/hootsuite", tags=["hootsuite"])
pages = APIRouter(tags=["hootsuite"])


def _require_enabled(ws: uuid.UUID) -> None:
    if not hootsuite.enabled(ws):
        raise HTTPException(status_code=404, detail="Not found")


def _host(request: Request) -> str | None:
    return request.headers.get("x-forwarded-host") or request.headers.get("host")


@router.get("/status")
async def hootsuite_status(
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    return await hootsuite.status(db, ws)


@router.post("/connect")
async def hootsuite_connect(
    request: Request,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled(ws)
    try:
        url = await hootsuite.start_connect(db, ws, _host(request))
    except hootsuite.HootsuiteError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"url": url}


@router.post("/disconnect")
async def hootsuite_disconnect(
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled(ws)
    gone = await hootsuite.disconnect(db, ws)
    return {"disconnected": gone, **await hootsuite.status(db, ws)}


@pages.get(hootsuite.CALLBACK_PATH, include_in_schema=False)
async def hootsuite_callback(
    request: Request,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """Hootsuite sends him back here with ?code&state (or ?error after Cancel). He always
    lands on /hootsuite with one word the card turns into a sentence."""
    _require_enabled(ws)
    query = request.query_params
    if query.get("error"):
        hootsuite.take_pending_quietly(query.get("state"))
        return RedirectResponse(url="/hootsuite?hs=cancelled", status_code=303)
    try:
        pending = hootsuite.take_pending(query.get("state"), ws)
    except hootsuite.HootsuiteError:
        return RedirectResponse(url="/hootsuite?hs=expired", status_code=303)
    code = query.get("code") or ""
    if not code:
        return RedirectResponse(url="/hootsuite?hs=failed", status_code=303)
    try:
        await hootsuite.finish_connect(db, ws, pending, code)
    except hootsuite.HootsuiteError as exc:
        _log.warning("hootsuite.connect_failed workspace=%s reason=%s", ws, exc)
        return RedirectResponse(url="/hootsuite?hs=failed", status_code=303)
    _log.info("hootsuite.connected workspace=%s", ws)
    return RedirectResponse(url="/hootsuite?hs=connected", status_code=303)
