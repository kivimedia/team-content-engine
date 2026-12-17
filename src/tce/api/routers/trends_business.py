"""Prepare a short script, then enter the normal recording and publishing pipeline."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.hooks.discovery_trials import trial_scripts
from tce.hooks import business_results, discovery, library, ready_scripts, studio_drafts


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    script_id: str = Field(min_length=1, max_length=160)
    confirmed: bool = False
    prep_seconds: int = Field(0, ge=0, le=86400)
    lines: list[str] | None = Field(None, min_length=1, max_length=12)


class Measures(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: uuid.UUID
    owner_seconds: int | None = Field(None, strict=True, ge=0, le=604800)
    retakes: int | None = Field(None, strict=True, ge=0, le=10000)
    edits: int | None = Field(None, strict=True, ge=0, le=10000)
    abandoned: bool | None = None
    window: Literal["seven_day", "latest"] | None = None
    qualified_replies: int | None = Field(None, strict=True, ge=0)
    inquiries: int | None = Field(None, strict=True, ge=0)
    quotes: int | None = Field(None, strict=True, ge=0)
    bookings: int | None = Field(None, strict=True, ge=0)
    evidence: str | None = Field(None, max_length=60)


def _private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization, X-TCE-Editor-Key, X-Workspace-Id"


def _error(exc):
    return HTTPException(exc.status, {"code": exc.code, "message": exc.message})


_writers: dict[uuid.UUID, asyncio.Task] = {}
_states: dict[uuid.UUID, dict] = {}


def _writer_state(ws):
    import json
    try:
        return json.loads((library.store_path(ws).parent / "business-writer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _states.get(ws, {"state":"idle"})


def _save_writer(ws, state):
    import json
    from datetime import UTC, datetime
    path = library.store_path(ws).parent / "business-writer.json"
    path.parent.mkdir(parents=True,exist_ok=True)
    state = {**state, "at":datetime.now(UTC).isoformat()}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state),encoding="utf-8")
    temp.replace(path)
    _states[ws] = state


def recover_writer(sm, ws, cutoff):
    from datetime import datetime
    saved = _writer_state(ws)
    if ws in _writers or saved.get("state") != "writing":
        return
    age = (cutoff - datetime.fromisoformat(saved["at"])).total_seconds()
    if 0 < age < 300:
        _writers[ws] = asyncio.create_task(_write(sm, ws))
    elif age >= 300:
        _save_writer(ws, {"state":"failed","message":"Script writing was interrupted. Retry with your saved choices."})


async def _write(sm, ws):
    try:
        await asyncio.wait_for(ready_scripts.refresh(sm, ws), timeout=270)
        state = {"state": "ready", "message": "Your new scripts are ready."}
    except library.HookError as e:
        state = {"state": "failed", "message": e.message}
    except Exception:
        state = {
            "state": "failed",
            "message": "The writer could not finish. Your current scripts are still available.",
        }
    finally:
        _writers.pop(ws, None)
    _save_writer(ws, state)


async def start(sm, ws, body: Start):
    choices = (
        trial_scripts(ws, discovery.summary(ws))
        if body.script_id.startswith("trial-")
        else (await ready_scripts.page(sm, ws))["scripts"]
    )
    script = next((s for s in choices if s["id"] == body.script_id), None)
    if not script:
        raise library.HookError(
            "stale_script", "The available scripts changed. Reload and review this one again.", 409
        )
    if script.get("confirmation") and not body.confirmed:
        raise library.HookError("confirm", "Check the one detail above before recording.", 422)
    original = script["lines"]
    lines = original if body.lines is None else [" ".join(x.split()) for x in body.lines]
    if len(lines) != len(original) or not all(0 < len(line.strip()) <= 600 for line in lines):
        raise library.HookError(
            "invalid_lines", "Keep each line between 1 and 600 characters.", 422
        )
    import hashlib
    import json

    version = hashlib.sha256(json.dumps(lines, ensure_ascii=False).encode()).hexdigest()[:24]
    now = datetime.now(UTC)
    plan = {
        "ready_id": script["id"],
        "format_id": script["format_id"],
        "started_at": (now - timedelta(seconds=body.prep_seconds)).isoformat(),
        "reference_ids": script.get("reference_ids", []),
        "source_kind": script.get("source_kind"),
        "lines": lines,
        "prep_seconds": body.prep_seconds,
        "edits": sum(a != b for a, b in zip(original, lines)),
        "confirmed": body.confirmed,
        "generated": bool(script.get("generated")),
    }
    identity = f"ready:{script['id']}:{version}"
    async with studio_drafts._DRAFT_LOCK:
        result = await studio_drafts._save(
            sm, ws, identity, script["title"], lines[0], lines, plan, source_ids=[]
        )
        if result.get("record_url"):
            await choose_opening(ws, result["candidate_id"], " ".join(lines))
        return result


def routes(access):
    router = APIRouter(prefix="/business", dependencies=[Depends(_private)])

    @router.get("/scripts")
    async def scripts(
        ws: uuid.UUID = Depends(access), sm: Any = Depends(get_editorial_sessionmaker)
    ):
        try:
            return {
                **await ready_scripts.page(sm, ws),
                "writer": _writer_state(ws),
            }
        except library.HookError as exc:
            raise _error(exc) from None

    @router.post("/refresh")
    async def refresh(
        ws: uuid.UUID = Depends(access), sm: Any = Depends(get_editorial_sessionmaker)
    ):
        if ws not in _writers:
            _save_writer(ws, {
                "state": "writing",
                "message": "Writing three scripts using your workspace sources.",
            })
            _writers[ws] = asyncio.create_task(_write(sm, ws))
        return _states[ws]

    @router.get("/writer")
    async def writer(ws: uuid.UUID = Depends(access)):
        return _writer_state(ws)

    @router.post("/record")
    async def record(
        body: Start, ws: uuid.UUID = Depends(access), sm: Any = Depends(get_editorial_sessionmaker)
    ):
        try:
            return await start(sm, ws, body)
        except library.HookError as exc:
            raise _error(exc) from None

    @router.get("/discovery")
    async def research(ws: uuid.UUID = Depends(access)):
        report = discovery.summary(ws)
        return {**report, "trials": trial_scripts(ws, report)}

    @router.get("/results")
    async def results(
        ws: uuid.UUID = Depends(access), sm: Any = Depends(get_editorial_sessionmaker)
    ):
        return await business_results.page(sm, ws)

    @router.post("/results")
    async def measure(
        body: Measures,
        ws: uuid.UUID = Depends(access),
        sm: Any = Depends(get_editorial_sessionmaker),
    ):
        try:
            return await business_results.record(
                sm, ws, body.model_dump(mode="json", exclude_none=True)
            )
        except library.HookError as exc:
            raise _error(exc) from None

    return router


async def choose_opening(ws, candidate_id, text):
    """Bind this video alone. A weekly pick would move an existing video's opening."""
    async with library._LOCK:
        data = library.read_store(ws)
        if candidate_id in data.get("video_openings", {}):
            return
        offer = library.recommend(ws, candidate_id, text)
        if offer:
            # Each of these works with an ordinary talking head, without
            # positioning, hand movements or a prop.
            simple = ("punch-in", "word-by-word", "whip-in", "bw-to-color")
            used = list((data.get("video_openings") or {}).values())[-3:]
            ranked = [offer["id"], *(x["id"] for x in offer["others"]), *simple]
            pick = next(key for key in ranked if key in simple and key not in used)
            data.setdefault("video_openings", {})[candidate_id] = pick
            library.write_store(ws, data)
