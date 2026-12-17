"""The hook library API (26-Nov-2026, T-25210).

GET    /hooks                      every proved hook (favorites first), this week's picks,
                                   and the videos of the week a pick can move to
GET    /hooks/{id}/preview         the hook's proof clip, rendered from his own take
POST   /hooks/{id}/favorite        {"on": true|false}
POST   /hooks/{id}/pick            {"candidate_id": optional} pick it for this week; with
                                   no video named, TCE puts it on the one it fits. The
                                   script is then rewritten to open on it (T-25711)
DELETE /hooks/{id}/pick            take it out of this week
POST   /hooks/{id}/number          {"candidate_id", "number": "7 million" | null, "action": "set" |
                                   "rewrite"} a number hook's number on one video: his own, or
                                   back to the script's, or the opening rewritten around one (1-Dec)
GET    /hooks/style                his color and the swatches, for the Settings page (15-Dec)
POST   /hooks/style                {"accent": "#2EA3F2" | null} his color for the edit
GET    /hooks/trending?again=1     the trending video studio: this week's most watched
                                   short videos in his field (YouTube, once a day)
POST   /hooks/trending/{id}/consider  put one on the list of new hooks to prove
GET    /hooks/for/{candidate_id}   the hooks picked onto that video this week, with what
                                   to do on camera (the recording screen, T-25711)
POST   /hooks/no-visual/{candidate_id}  {"off": true|false} no visual hook on that video, or
                                   take that back; TCE stops recommending one (T-28433)
GET    /hooks/openings/{candidate_id}  his ordered openings for that video, up to three (T-28289)
PUT    /hooks/openings/{candidate_id}  {"openings": [id or name or {"id", "note"}], "by", "expect"}

Trend formats (T-25834), a whole video shape beside the hooks:
POST   /hooks/formats/{id}/pick    {"candidate_id": optional} put it on a video this week;
                                   TCE then writes its script from the topic, for review
DELETE /hooks/formats/{id}/pick    take it out of this week
POST   /hooks/formats/{id}/script  {"action": "again"} write it again, or
                                   {"action": "accept", "lines": {step: line}} accept it
POST   /hooks/formats/{id}/decide  {"choice": "want" | "pass" | null} his yes (it goes on his
                                     big ideas list), his no, or taking it back (T-26074)
GET    /hooks/trend-ideas          the trends he said yes to and TCE's idea for each, for his
                                     next talk (T-26074; read only), and every trend's name
GET    /hooks/trend-list           every trend TCE supports, compact, and TCE's ready ideas for
                                     the undecided ones, built from what he said on calls (T-29568)
GET    /hooks/formats/{id}/examples?again=1  real short videos in the format (YouTube)
GET    /hooks/formats/{id}/drawing/{step}.svg  the recording card's drawing

The owner's only, like the Book: the proof clips are his own footage.
"""

from __future__ import annotations

from pathlib import Path

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from tce.api.private_access import require_private_access, require_private_workspace, scoped_editor_workspace, studio_pilot
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.api.routers import growth, storytelling, trends_business
from tce.editorial import lineup as lineup_service
from tce.editorial.common import open_session
from tce.hooks import ai_match, format_library, format_script, formats, hook_number, library, owner_proofs, script_fit, trend_idea, trend_script, trend_suggest, trending
from tce.hooks.catalog import BY_ID

EditorKey = Annotated[str | None, Header(alias="X-TCE-Editor-Key")]

router = APIRouter(prefix="/hooks", tags=["hooks"])


async def require_owner(
    ws: uuid.UUID = Depends(require_private_workspace),
    x_tce_editor_key: str | None = Header(None),
) -> uuid.UUID:
    if scoped_editor_workspace(x_tce_editor_key) is not None and not studio_pilot(ws):
        raise HTTPException(status_code=403, detail="The studios are not enabled for this workspace")
    return ws


router.include_router(trends_business.routes(require_owner))
router.include_router(storytelling.router)
router.include_router(growth.router)


def _scope_id(ws):
    import hashlib
    return hashlib.sha256(f"rehearsal:{ws}".encode()).hexdigest()[:24]


class RehearsalRequest(BaseModel):
    revision: int = Field(ge=0)
    data: dict[str, Any]


def _draft_path(ws, key):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
        raise HTTPException(422, "Invalid draft name.")
    return library.store_path(ws).parent / "rehearsals" / f"{key}.json"


def rehearsal_read(ws, key):
    import json
    path = _draft_path(ws, key)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        value = {"revision": 0, "data": {}}
    except (ValueError, OSError):
        raise HTTPException(503, "Could not read the saved words. Keep your local copy.") from None
    return {**value, "workspace_scope": _scope_id(ws)}


async def rehearsal_save(ws, key, revision, data):
    import json
    import os
    import tempfile
    path = _draft_path(ws, key)
    value = json.dumps({"revision": revision + 1, "data": data}, ensure_ascii=False, allow_nan=False)
    if len(value.encode()) > 96 * 1024:
        raise HTTPException(413, "Save only the rehearsal text and choices.")
    async with library._LOCK:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The API can briefly have two workers during a restart.
        with (path.parent / ".save.lock").open("ab") as lock:
            if os.name == "posix":
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            current = rehearsal_read(ws, key)
            if current["revision"] != revision:
                if current["data"] == data:
                    return current
                raise HTTPException(409, "Another session saved different words. Compare both drafts.")
            with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
                tmp.write(value)
                tmp.flush()
                os.fsync(tmp.fileno())
            try:
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            return rehearsal_read(ws, key)


def _draft_access(ws, key, response):
    response.headers["Cache-Control"] = "private, no-store"
    if key.startswith("story-"):
        storytelling.owner(response, ws)


@router.get("/rehearsal/{key}")
async def read_rehearsal(key: str, response: Response, ws: uuid.UUID = Depends(require_owner)):
    _draft_access(ws, key, response)
    return rehearsal_read(ws, key)


@router.put("/rehearsal/{key}")
async def save_rehearsal(key: str, body: RehearsalRequest, response: Response, ws: uuid.UUID = Depends(require_owner)):
    _draft_access(ws, key, response)
    return await rehearsal_save(ws, key, body.revision, body.data)


class FavoriteRequest(BaseModel):
    on: bool = True


class PickRequest(BaseModel):
    request_id: str | None = Field(None, min_length=1, max_length=96)
    candidate_id: str | None = None
    move_from: str | None = None
    keep_packet_id: uuid.UUID | None = None
    inputs: dict[str, Any] | None = None


class UploadOpeningRequest(BaseModel):
    expected_revision: str | None = None
    hook_id: str
    inputs: dict[str, Any] | None = None


def _opening_inputs(hook_id, inputs):
    from tce.hooks.catalog import PREREQUISITES
    import math
    allowed = {"title", "keyword", "spoken_hook", *PREREQUISITES.get(hook_id, ())}
    if hook_id in {"punch-in", "freeze-stamp", "bw-to-color", "background-jump"}:
        allowed.add("keyword_occurrence")
    if hook_id == "payoff-rewind":
        allowed.add("setup_s")
    if hook_id == "beat-the-clock":
        allowed.add("target")
    if hook_id in hook_number.NUMBER_HOOKS:
        allowed.add("number")  # 1-Dec (QC call): the number on screen, his to change
    values = {}
    for key, v in (inputs or {}).items():
        if key not in allowed or v is None or v == "":
            if key not in allowed:
                raise HTTPException(422, detail="Unknown input for this opening: " + key[:64])
            continue
        if key == "number":
            try:
                values[key] = hook_number.clean_number(v)
            except ValueError as error:
                raise HTTPException(422, detail=str(error)) from None
            continue
        if key == "keyword_occurrence":
            if type(v) is not int or not 1 <= v <= 100 or not str(inputs.get("keyword") or "").strip():
                raise HTTPException(422, detail="Choose one occurrence of the highlighted word.")
        elif key.endswith("_s"):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 86400:
                raise HTTPException(422, detail="Use a valid non-negative time in seconds for " + key)
        elif key == "spoken_hook":
            from tce.editorial.spoken_hooks import BY_ID as SPOKEN_BY_ID
            if not isinstance(v,str) or v not in SPOKEN_BY_ID:
                raise HTTPException(422, detail="Choose a supported spoken opening.")
        elif key == "original_action_audio":
            if not isinstance(v, bool):
                raise HTTPException(422, detail="Confirm whether the recording has original action sound.")
        elif not isinstance(v, str) or len(v) > 200:
            raise HTTPException(422, detail="Use up to 200 characters for " + key)
        values[key] = v
    return values


@router.post("/uploads/{upload_id}/opening")
async def set_upload_opening(upload_id: uuid.UUID, body: UploadOpeningRequest, ws: uuid.UUID = Depends(require_owner),
                             sm: Any = Depends(get_editorial_sessionmaker)):
    from sqlalchemy import select
    from tce.api.routers.production import edit_revision, guard_revision, upload_busy
    from tce.hooks import edit_open
    from tce.models.editorial import RecordingUpload
    if body.hook_id not in BY_ID:
        raise HTTPException(404, detail="Unknown opening")
    inputs = _opening_inputs(body.hook_id, body.inputs)
    async with open_session(sm) as db:
        row = (await db.execute(select(RecordingUpload).where(
            RecordingUpload.id == upload_id, RecordingUpload.workspace_id == ws).with_for_update())).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, detail="Recording not found")
        guard_revision(row, body.expected_revision)
        if body.hook_id == "proof-pop":
            from tce.hooks import auto_inputs
            from tce.production.creatorz import reels

            if not reels.pictures_of(row.edit_plan):
                inputs = auto_inputs.attach_choice(ws, row.candidate_id, body.hook_id, inputs)
        chosen = edit_open.version(body.hook_id, row.candidate_id, row.packet_id, inputs)
        prior = edit_open.frozen(row)
        existing_style = ((row.edit_plan or {}).get("overrides") or {}).get("style")
        if prior and prior.get("opening_version") == chosen["opening_version"] and existing_style != "pill":
            return {**chosen, "edit_revision":edit_revision(row)}
        if upload_busy(row):
            raise HTTPException(409, detail="Wait for the active edit to finish before changing the opening.")
        if row.edit_plan:
            plan = dict(row.edit_plan)
            if row.render_ref and row.edited_path:
                # A pre-Studio export has no certified opening. Preserve its bytes and identity.
                from tce.api.routers.production import _read_render_sidecar
                revisions = dict(plan.get("studio_revisions") or {})
                sidecar = _read_render_sidecar(row.edited_path)
                if row.render_ref not in revisions and sidecar.get("render_ref") == row.render_ref:
                    revisions[row.render_ref] = {
                        "render_ref": row.render_ref, "file": Path(row.edited_path).name,
                        "candidate_id":str(row.candidate_id), "packet_id":str(row.packet_id) if row.packet_id else None,
                        "state":"unattributed", "hook_id":None,
                    }
                    plan["studio_revisions"] = revisions
            plan["studio_opening"] = chosen
            plan["overrides"] = {**(plan.get("overrides") or {}), "studio_inputs": inputs, "style":"creatorz"}
            row.edit_plan = plan
        else:
            edit_open.capture(row.storage_path, chosen)
        revision = edit_revision(row)
        await db.commit()
        return {**chosen, "edit_revision":revision}


class StyleRequest(BaseModel):
    accent: str | None = None


class DecideRequest(BaseModel):
    request_id: str | None = Field(None, min_length=1, max_length=96)
    choice: str | None = None


class FormatScriptRequest(BaseModel):
    action: str = "again"
    lines: dict[str, str] | None = None


class MakeVideoRequest(BaseModel):
    idea_at: str
    idea_version: str | None = None
    episode: int = 1
    lines: dict[str, str] | None = None
    confirmed: bool = False
    asset_mode: str = "native"
    source_credit: str = ""
    source_ids: list[str] = []


class CreatorDraftRequest(BaseModel):
    topic: str = ""
    upload_id: uuid.UUID | None = None
    request_id: uuid.UUID | None = None
    source_ids: list[str] = []


@router.post("/drafts")
async def creator_draft(body: CreatorDraftRequest, ws: uuid.UUID = Depends(require_owner),
                        sm: Any = Depends(get_editorial_sessionmaker)) -> dict[str, Any]:
    from tce.hooks import studio_drafts

    if len(body.topic) > 3000:
        raise HTTPException(status_code=422, detail="Use up to 3,000 characters for your idea.")
    try:
        return await studio_drafts.standalone(sm, ws, body.topic, body.upload_id, body.source_ids, body.request_id)
    except library.HookError as error:
        raise _http(error) from None


@router.post("/formats/{format_id}/make-video")
async def make_trend_video(format_id: str, body: MakeVideoRequest, ws: uuid.UUID = Depends(require_owner),
                           sm: Any = Depends(get_editorial_sessionmaker)) -> dict[str, Any]:
    from tce.hooks import studio_drafts

    try:
        fmt = format_library._get(format_id)
        return await studio_drafts.make_video(sm, ws, fmt, body.idea_at, body.lines, body.confirmed, body.source_ids,
                                             asset_mode=body.asset_mode, source_credit=body.source_credit,
                                             episode=body.episode, idea_version=body.idea_version)
    except library.HookError as error:
        raise _http(error) from None


def _week_key() -> str:
    return lineup_service.week_start_for(None).date().isoformat()


async def _lineup(sm: Any, ws: uuid.UUID) -> dict[str, Any]:
    async with open_session(sm) as db:
        row = await lineup_service.current_lineup(db, ws)
        payload = await lineup_service.lineup_to_json(db, ws, row)
        await db.commit()
        return payload


def _http(error: library.HookError) -> HTTPException:
    return HTTPException(status_code=error.status, detail={"code": error.code, "message": error.message})


def _preview_url(hook_id: str) -> str:
    return f"hooks/{hook_id}/preview"


async def _page(
    ws: uuid.UUID, week: str, lineup: dict[str, Any], editor_key: str | None = None,
) -> dict[str, Any]:
    """The studio's whole read: the hook library and, beside it, the trend formats (T-25834)."""
    data = await library.library(ws, week, lineup, _preview_url)
    data["workspace_scope"] = _scope_id(ws)
    data["formats"] = await format_library.page(ws, week, library.week_videos(lineup))
    if owner_proofs.allowed(ws, scoped_editor_workspace(editor_key)):
        await owner_proofs.attach(ws, data["hooks"])
        await owner_proofs.attach(ws, data["formats"], is_format=True)
        data["proved"] = sum(row["has_example_footage"] for row in data["hooks"])
    from tce.editorial.spoken_hooks import SPOKEN_HOOKS
    data["spoken_hooks"] = [{"id":h.id, "name":h.name, "template":h.template, "example":h.example} for h in SPOKEN_HOOKS]
    for card in data["formats"]:
        name = card["id"]
        if name in formats.BY_ID and (_DEMO_ROOT / "formats" / f"{name}.mp4").is_file():
            card["studio_example_url"] = f"hooks/formats/{name}/studio-example"
    data["big_ideas"] = trend_idea.ready_ideas(ws)  # T-26074: the trends he said yes to, with TCE's idea
    return data


@router.get("")
async def get_library(
    response: Response, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization, X-TCE-Editor-Key, X-Workspace-Id"
    lineup = await _lineup(sm, ws)
    return await _page(ws, _week_key(), lineup, editor_key)


@router.get("/style")
async def get_style(ws: uuid.UUID = Depends(require_owner)) -> dict[str, Any]:
    """His color for the edit, read on its own: the Settings page shows it (15-Dec QC)."""
    return {"style": library.style(ws)}


@router.post("/style")
async def set_style(
    body: StyleRequest, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    """His color for every hook and headline in the Creatorz edit (T-25711)."""
    try:
        await library.set_accent(ws, body.accent or None)
    except library.HookError as error:
        raise _http(error) from None
    lineup = await _lineup(sm, ws)
    return await _page(ws, _week_key(), lineup, editor_key)


@router.get("/trending")
async def get_trending(again: bool = False, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker)) -> dict[str, Any]:
    """The trending video studio (T-25711): this week's most watched shorts in his field."""
    from tce.hooks.studio_research import search_context
    return await trending.look(ws, again=again, context=await search_context(sm, ws))


@router.post("/trending/{video_id}/consider")
async def consider_trending(video_id: str, ws: uuid.UUID = Depends(require_owner)) -> dict[str, Any]:
    try:
        return await trending.consider(ws, video_id)
    except library.HookError as error:
        raise _http(error) from None


@router.post("/formats/{format_id}/pick")
async def pick_format(
    format_id: str,
    body: PickRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    lineup = await _lineup(sm, ws)
    week = _week_key()
    try:
        entry = await format_library.pick(ws, week, format_id, lineup, body.candidate_id, **({"request_id":body.request_id} if body.request_id else {}))
    except library.HookError as error:
        raise _http(error) from None
    if entry.get("candidate_id") and not entry.get("replayed"):
        await _write_format_script(background, sm, ws, week, format_id, entry["candidate_id"], lineup)
    return await _page(ws, week, lineup, editor_key)


async def _write_format_script(
    background: BackgroundTasks, sm: Any, ws: uuid.UUID, week: str, format_id: str, candidate_id: str,
    lineup: dict[str, Any],
) -> None:
    """The script is written in the background (the writer queue can take minutes);
    the format's card shows it is being written, then the draft to review."""
    topic = next((v for v in library.week_videos(lineup) if v["candidate_id"] == candidate_id), {})
    fmt = formats.BY_ID[format_id]
    await format_library.set_script(
        ws, week, format_id, candidate_id,
        {"state": "writing", "detail": f"Writing the {fmt.name} script from this video's topic."},
    )
    background.add_task(format_script.fill, sm, ws, week, format_id, candidate_id, dict(topic))


@router.delete("/formats/{format_id}/pick")
async def unpick_format(
    format_id: str, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    try:
        await format_library.unpick(ws, _week_key(), format_id)
    except library.HookError as error:
        raise _http(error) from None
    lineup = await _lineup(sm, ws)
    return await _page(ws, _week_key(), lineup, editor_key)


@router.post("/formats/{format_id}/script")
async def format_script_action(
    format_id: str,
    body: FormatScriptRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    week = _week_key()
    lineup = await _lineup(sm, ws)
    try:
        if body.action == "accept":
            entry = await format_library.approve(ws, week, format_id, body.lines or {})
            # T-29310: the accepted trend script becomes the video's own script, so the
            # prompter reads the trend (good, better, best and all), never the old one.
            put = await trend_script.put_on_video(sm, ws, week, format_id)
            script = entry.get("script") or {}
            await format_library.set_script(ws, week, format_id, entry["candidate_id"], {
                **script, "detail": f"{script.get('detail', '')} {put['detail']}".strip(), "on_video": put["state"],
            })
        elif body.action == "again":
            entry = format_library.current(ws, week, format_id)
            if entry is None or not entry.get("candidate_id"):
                raise library.HookError("not_picked", "That format is not on a video this week.", status=409)
            await _write_format_script(background, sm, ws, week, format_id, entry["candidate_id"], lineup)
        else:
            raise library.HookError("unknown_action", "That is not something the script can do.", status=400)
    except library.HookError as error:
        raise _http(error) from None
    return await _page(ws, week, lineup, editor_key)


@router.post("/formats/{format_id}/decide")
async def decide_format(
    format_id: str,
    body: DecideRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    """T-26074: the trend page's only choice. A yes puts the trend on his big ideas
    list and TCE works out how he would do it in the background, for his next talk;
    nothing is put on a video and no script is written here."""
    try:
        kept = await format_library.decide(ws, format_id, body.choice, **({"request_id":body.request_id} if body.request_id else {}))
    except library.HookError as error:
        raise _http(error) from None
    if kept and kept.get("choice") == "want":
        # T-29568: a yes on a trend TCE already has an idea for keeps that idea (the one
        # he just heard), instead of writing a different one.
        if (kept.get("idea") or {}).get("state") != "ready" and not await trend_suggest.adopt(ws, format_id):
            generation, run = await trend_idea.begin(ws, format_id)
            if run:
                background.add_task(trend_idea.think, sm, ws, format_id, generation)
    lineup = await _lineup(sm, ws)
    return await _page(ws, _week_key(), lineup, editor_key)


@router.get("/studio-memory", dependencies=[Depends(require_private_access)])
async def get_studio_memory(
    response: Response,
    topic: uuid.UUID | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Owner voice pilot only. Scoped studio clients cannot read these notes."""
    from tce.editorial.news_rules import owner_policy
    from tce.editorial.studio_memory import studio_memory

    # require_owner permits studio pilot clients. Require the owner's private
    # principal above AND a configured owner workspace, even for service keys.
    if not owner_policy(ws):
        raise HTTPException(status_code=403, detail="Not available for this workspace")
    response.headers["Cache-Control"] = "private, no-store"
    async with open_session(sm) as db:
        return await studio_memory(db, ws, topic)


@router.get("/trend-ideas")
async def get_trend_ideas(ws: uuid.UUID = Depends(require_owner)) -> dict[str, Any]:
    """T-26074: what TCE's talk opens with: each trend he said yes to and its idea.
    T-29568: plus the names of every trend TCE supports and how many TCE has an idea
    ready for, so the call always knows them (one short line, not the workshop)."""
    view = trend_suggest.overview(ws)
    return {"trends": trend_idea.ready_ideas(ws), "supported": [t["trend"] for t in view["trends"]],
            "suggestions_ready": len(trend_suggest.suggestions(ws))}


@router.get("/trend-list")
async def get_trends(
    background: BackgroundTasks, ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """T-29568: every trend TCE supports, compact, with his yes or no and where its idea
    stands, and TCE's ready ideas for the trends he has not decided on, each built from
    what he said on calls with the facts to confirm. Read only; on the owner's workspace
    it also starts writing any idea that is missing or a week old, in the background."""
    out = {**trend_suggest.overview(ws), "suggestions": trend_suggest.suggestions(ws)}
    if trend_suggest.is_owner(ws):
        background.add_task(trend_suggest.keep_ready, sm, ws)
    return out


@router.get("/formats/{format_id}/examples")
async def format_examples(format_id: str, again: bool = False, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker)) -> dict[str, Any]:
    try:
        from tce.hooks.studio_research import search_context
        return await trending.format_examples(ws, format_id, again=again, context=await search_context(sm,ws))
    except library.HookError as error:
        raise _http(error) from None


@router.get("/formats/{format_id}/drawing/{step_id}.svg")
async def format_drawing(format_id: str, step_id: str, ws: uuid.UUID = Depends(require_owner)) -> Response:
    fmt = formats.BY_ID.get(format_id)
    svg = formats.drawing(fmt, step_id) if fmt is not None else None
    if svg is None:
        raise HTTPException(status_code=404, detail="No drawing for that step")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=86400"})


class OpeningListRequest(BaseModel):
    openings: list[Any]
    by: str = "owner"
    expect: list[str] | None = None


async def _opening_video(sm: Any, ws: uuid.UUID, candidate_id: str) -> dict[str, Any]:
    """The video on this week's list (filmed ones too), or a 404."""
    lineup = await _lineup(sm, ws)
    video = next((v for v in list(lineup.get("primary") or []) + list(lineup.get("reserve") or [])
                  if v.get("candidate_id") == candidate_id), None)
    if video is None:
        raise HTTPException(404, detail={"code": "not_this_week",
                                         "message": "That video is not on this week's list."})
    return video


@router.get("/openings/{candidate_id}")
async def get_opening_list(
    candidate_id: str, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """T-28289: his ordered openings for one video (up to three), what is on it now,
    and every opening he can name."""
    video = await _opening_video(sm, ws, candidate_id)
    out = library.opening_list(ws, candidate_id)
    return {**out, "title": video.get("title") or "", "filmed": bool(video.get("filmed")),
            "choices": library.all_opening_choices()}


@router.put("/openings/{candidate_id}")
async def put_opening_list(
    candidate_id: str, body: OpeningListRequest, ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """Save the list, first choice first. It does not move what is on the video: the
    first opening goes on through the pick (POST /hooks/{id}/pick or formats/{id}/pick)."""
    video = await _opening_video(sm, ws, candidate_id)
    try:
        previous = await library.set_opening_list(ws, candidate_id, body.openings, by=body.by, expect=body.expect)
    except library.HookError as error:
        raise _http(error) from None
    out = library.opening_list(ws, candidate_id)
    return {**out, "title": video.get("title") or "", "filmed": bool(video.get("filmed")),
            "previous": previous}


class NoVisualRequest(BaseModel):
    off: bool = True


@router.post("/no-visual/{candidate_id}")
async def set_no_visual(
    candidate_id: str, body: NoVisualRequest, ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """T-28433: "unless I asked for no hooks". His no for one video of this week; the
    recording screen then offers no visual hook on it until he takes it back."""
    lineup = await _lineup(sm, ws)
    if candidate_id not in {v.get("candidate_id") for v in library.week_videos(lineup)}:
        raise HTTPException(status_code=400, detail="That video is not on this week's list to record.")
    await library.set_no_visual(ws, candidate_id, body.off)
    return {"candidate_id": candidate_id, "no_visual_hook": library.no_visual(ws, candidate_id)}


@router.get("/for/{candidate_id}")
async def hooks_for_video(
    candidate_id: str, ws: uuid.UUID = Depends(require_owner),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    hooks = library.for_video(ws, _week_key(), candidate_id)
    for hook in hooks:
        hook["preview_url"] = _preview_url(hook["id"])
    if owner_proofs.allowed(ws, scoped_editor_workspace(editor_key)):
        await owner_proofs.attach(ws, hooks)
    return {"candidate_id": candidate_id, "week_start": _week_key(), "hooks": hooks}


@router.get("/{hook_id}/preview")
async def get_preview(
    hook_id: str, request: Request, ws: uuid.UUID = Depends(require_owner), x_tce_editor_key: str | None = Header(None),
) -> Response:
    hook = BY_ID.get(hook_id)
    if hook is None:
        raise HTTPException(status_code=404, detail="Unknown opening")
    if not owner_proofs.allowed(ws, scoped_editor_workspace(x_tce_editor_key)):
        return await studio_demo(hook_id, request, ws)
    if hook_id in owner_proofs.HOOK_IDS:
        proof = await owner_proofs.read(ws, hook_id)
        if proof is None:
            raise HTTPException(404, "An example from your footage is not available yet")
        return studio_video(request, proof.folder / "edited.mp4")
    if not hook.preview.is_file():
        return await studio_demo(hook_id, request, ws)
    return studio_video(request, hook.preview)


def studio_video(request: Request, path: Path, *, example: bool = False, download: bool = False,
                 filename: str | None = None) -> Response:
    from tce.api.routers.production import serve_video

    response = serve_video(request, path, "video/mp4", filename or path.name, download=download)
    response.headers["Cache-Control"] = "private, max-age=86400" if example else "private, no-store"
    response.headers["Vary"] = "Authorization, X-TCE-Editor-Key, X-Workspace-Id"
    return response


@router.get("/{hook_id}/owner-proof/{version}/{variant}")
async def owner_proof_video(
    hook_id: str, version: str, variant: str, request: Request, ws: uuid.UUID = Depends(require_owner),
    editor_key: EditorKey = None,
) -> Response:
    return await _owner_proof_video(request, ws, editor_key, hook_id, version, variant, is_format=False)


@router.get("/formats/{format_id}/owner-proof/{version}/{variant}")
async def format_owner_proof_video(
    format_id: str, version: str, variant: str, request: Request, ws: uuid.UUID = Depends(require_owner),
    editor_key: EditorKey = None,
) -> Response:
    return await _owner_proof_video(request, ws, editor_key, format_id, version, variant, is_format=True)


async def _owner_proof_video(
    request: Request, ws: uuid.UUID, editor_key: str | None, item_id: str, version: str, variant: str, *, is_format: bool,
) -> Response:
    if owner_proofs.allowed(ws, scoped_editor_workspace(editor_key)) and variant in ("source", "edited"):
        proof = await owner_proofs.read(ws, item_id, is_format=is_format)
        if proof and proof.version == version:
            return studio_video(request, proof.folder / f"{variant}.mp4")
    raise HTTPException(404, "Studio example unavailable")


_DEMO_ROOT = Path(__file__).resolve().parents[2] / "hooks" / "studio_demos"


@router.get("/studio/practice-clip")
async def practice_clip(request: Request, ws: uuid.UUID = Depends(require_owner)) -> Response:
    return studio_video(request, _DEMO_ROOT.parent / "studio_source" / "pinwheel.mp4", example=True)


@router.get("/formats/{format_id}/studio-example")
async def format_studio_example(format_id: str, request: Request, ws: uuid.UUID = Depends(require_owner)) -> Response:
    if format_id not in formats.BY_ID:
        raise HTTPException(status_code=404, detail="Unknown format")
    path = _DEMO_ROOT / "formats" / f"{format_id}.mp4"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No studio example for this format")
    return studio_video(request, path, example=True)


@router.get("/{hook_id}/demo")
async def studio_demo(hook_id: str, request: Request, ws: uuid.UUID = Depends(require_owner)) -> Response:
    if hook_id not in BY_ID:
        raise HTTPException(status_code=404, detail="Unknown opening")
    path = _DEMO_ROOT / f"{hook_id}.mp4"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No sample for that opening")
    return studio_video(request, path, example=True)


@router.post("/{hook_id}/favorite")
async def set_favorite(hook_id: str, body: FavoriteRequest, ws: uuid.UUID = Depends(require_owner)) -> dict[str, Any]:
    try:
        favorites = await library.toggle_favorite(ws, hook_id, body.on)
    except library.HookError as error:
        raise _http(error) from None
    return {"hook_id": hook_id, "favorite": hook_id in favorites, "favorites": favorites}


@router.post("/{hook_id}/pick")
async def pick_hook(
    hook_id: str,
    body: PickRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
) -> dict[str, Any]:
    lineup = await _lineup(sm, ws)
    week = _week_key()
    keep_words = body.keep_packet_id is not None
    inputs = _opening_inputs(hook_id, body.inputs) if body.inputs is not None else None
    if keep_words:
        if not body.candidate_id or body.move_from is not None:
            raise HTTPException(422, "Choose the video to use with this script.")
        packet = await script_fit._current_packet(sm, ws, body.candidate_id)
        if not packet or packet.id != body.keep_packet_id or packet.status not in ("ready", "exported"):
            raise HTTPException(409, "The script changed. Refresh before recording.")
        text = " ".join(map(str, packet.script_phrases or [])).strip()
        opening = hook_number.opening_text(packet).strip()
        if opening and not text.startswith(opening):
            text = f"{opening} {text}".strip()
        offer = library.recommend(ws, body.candidate_id, text)
        if not offer or offer["id"] != hook_id or (offer.get("inputs") or {}) != (inputs or {}):
            raise HTTPException(409, "The visual recommendation changed. Refresh before recording.")
    try:
        entry = await library.pick(ws, week, hook_id, lineup, body.candidate_id, inputs,
                                   start_script=not keep_words, move_from=body.move_from, keep_words=keep_words, request_id=body.request_id)
    except library.HookError as error:
        raise _http(error) from None
    if entry.get("start_writer"):
        if entry.get("chosen_by") == "tce":
            # The AI reads the week's videos and may move it first, with its reason.
            background.add_task(ai_match.match_and_fit, sm, ws, week, hook_id, lineup)
        else:
            background.add_task(script_fit.fit_script, sm, ws, week, entry["candidate_id"], hook_id)
    return await _page(ws, week, lineup, editor_key)


class NumberRequest(BaseModel):
    candidate_id: str
    number: str | None = None
    action: str = "set"  # "set": his number (None goes back to the script's); "rewrite"


@router.post("/{hook_id}/number")
async def hook_number_for_video(
    hook_id: str,
    body: NumberRequest,
    background: BackgroundTasks,
    ws: uuid.UUID = Depends(require_owner),
    sm: Any = Depends(get_editorial_sessionmaker),
) -> dict[str, Any]:
    """1-Dec (QC call): "we recommend the number is X, it's in the script; would you like
    to change it?" Sets the number a number hook shows on one video, or (action
    "rewrite") has the opening rewritten around a real number from the evidence."""
    if hook_id not in hook_number.NUMBER_HOOKS:
        raise HTTPException(status_code=404, detail="That hook shows no number")
    if body.action not in {"set", "rewrite"}:
        raise HTTPException(status_code=422, detail="Use set or rewrite")
    from tce.hooks import edit_open

    if edit_open.selected(ws, body.candidate_id) != hook_id:
        raise HTTPException(status_code=409, detail="That hook is no longer on this video. Reload the page.")
    week = _week_key()
    detail = ""
    try:
        number = hook_number.clean_number(body.number)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    found = await library.update_number(ws, week, hook_id, body.candidate_id, number, rewrite=body.action == "rewrite")
    if found is None:
        raise HTTPException(status_code=404, detail="That hook is not picked for this video")
    if body.action == "rewrite":
        detail = "Checking the source and rewriting your opening."
        background.add_task(script_fit.fit_script, sm, ws, found, body.candidate_id, hook_id)
    hooks = library.for_video(ws, week, body.candidate_id)
    packet = await script_fit._current_packet(sm, ws, body.candidate_id)
    if packet is not None:
        hook_number.attach(hooks, packet)
    hook = next((h for h in hooks if h["id"] == hook_id), {})
    return {"candidate_id": body.candidate_id, "hook_id": hook_id,
            "number": hook.get("number"), "rewriting": body.action == "rewrite", "detail": detail}


@router.delete("/{hook_id}/pick")
async def unpick_hook(
    hook_id: str, ws: uuid.UUID = Depends(require_owner), sm: Any = Depends(get_editorial_sessionmaker),
    editor_key: EditorKey = None,
    candidate_id: str | None = None,
) -> dict[str, Any]:
    if hook_id not in BY_ID:
        raise HTTPException(status_code=404, detail="That hook is not in the library")
    try:
        await library.unpick(ws, _week_key(), hook_id, candidate_id)
    except library.HookError as error:
        raise _http(error) from None
    lineup = await _lineup(sm, ws)
    return await _page(ws, _week_key(), lineup, editor_key)
