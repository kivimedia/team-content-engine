"""Audition an opening on an owned upload without changing its edit or published file."""

import asyncio
import hashlib
import json
import re
import os
import shutil
import tempfile
import subprocess
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from starlette.datastructures import Headers
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.api.routers.hooks import require_owner, studio_video
from tce.api.routers.production import _read_render_sidecar, _upload
from tce.db.session import get_db
from tce.hooks.catalog import BY_ID, HOOKS, matches
from tce.models.editorial import RecordingPacket, RecordingUpload, TopicCandidate
from tce.production import media
from tce.production.creatorz import reels
from tce.production.studio_preview import make_preview

router = APIRouter(prefix="/hooks/studio", tags=["hooks"])
_preview_slot = asyncio.Semaphore(1)


class AuditionRequest(BaseModel):
    hook_id: str = Field(min_length=1, max_length=64)
    inputs: dict[str, str | bool | int | float] = Field(default_factory=dict, max_length=20)


@router.get("/clips")
async def clips(ws: uuid.UUID = Depends(require_owner), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(RecordingUpload, TopicCandidate.title).join(
        TopicCandidate, (TopicCandidate.id == RecordingUpload.candidate_id) & (TopicCandidate.workspace_id == ws)
    ).where(RecordingUpload.workspace_id == ws, RecordingUpload.archived_at.is_(None),
            RecordingUpload.status != "superseded").order_by(RecordingUpload.created_at.desc()).limit(60))).all()
    return {"clips": [{"id": str(row.id), "candidate_id": str(row.candidate_id),
                       "title": title, "filename": row.original_filename, "duration_s": row.duration_s,
                       "packet_id": str(row.packet_id) if row.packet_id else None}
                      for row, title in rows if Path(row.storage_path).suffix.lower() not in media.AUDIO_EXTS]}


@router.post("/candidates/{candidate_id}/use-clip/{upload_id}")
async def reuse_clip(candidate_id: uuid.UUID, upload_id: uuid.UUID, request: Request,
                     ws: uuid.UUID = Depends(require_owner), db: AsyncSession = Depends(get_db)):
    from tce.api.routers import production

    source = await _upload(db, ws, upload_id)
    target = await db.scalar(select(TopicCandidate).where(TopicCandidate.id == candidate_id,
        TopicCandidate.workspace_id == ws).with_for_update())
    if target is None:
        raise HTTPException(404, "This video draft is unavailable in your workspace.")
    if source.candidate_id == target.id:
        return production.upload_json(source)
    path = Path(source.storage_path)
    if not path.is_file() or path.suffix.lower() in media.AUDIO_EXTS:
        raise HTTPException(409, "Choose a recording that still has video.")
    previous = await db.scalar(select(RecordingUpload).where(RecordingUpload.workspace_id == ws,
        RecordingUpload.candidate_id == target.id, RecordingUpload.archived_at.is_(None),
        RecordingUpload.status != "superseded").limit(1))
    filename = f"studio-{source.id}.mp4"
    if previous:
        if previous.original_filename == filename:
            return production.upload_json(previous)
        raise HTTPException(409, "This draft already has a recording. Open its current cut to continue.")
    ff = media.ffmpeg_path()
    if not ff:
        raise HTTPException(503, "The media worker is unavailable. Try attaching the clip again.")
    # Preserve encoded frames and audio. The draft gets its own file, checksum and version history.
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        copy = Path(folder) / filename
        try:
            await asyncio.to_thread(subprocess.run, [ff, "-v", "error", "-nostdin", "-i", str(path),
                "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "-1", "-c", "copy",
                "-metadata", f"comment=TCE draft {target.id} source {source.id}", "-movflags", "+faststart",
                str(copy)], check=True, capture_output=True, timeout=180)
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(409, "This clip cannot be reused as an MP4. Upload a compatible recording.") from None
        with copy.open("rb") as handle:
            file = UploadFile(file=handle, filename=filename, headers=Headers({"content-type":"video/mp4"}))
            return await production.upload_recording(target.id, request, file, ws, db)


@router.get("/candidates/{candidate_id}/brief")
async def candidate_brief(candidate_id: uuid.UUID, ws: uuid.UUID = Depends(require_owner),
                          db: AsyncSession = Depends(get_db)):
    candidate = await db.scalar(select(TopicCandidate).where(
        TopicCandidate.workspace_id == ws, TopicCandidate.id == candidate_id))
    if candidate is None:
        raise HTTPException(404, "This topic is unavailable in your workspace.")
    packet = await db.scalar(select(RecordingPacket).where(RecordingPacket.workspace_id == ws,
        RecordingPacket.candidate_id == candidate_id).order_by(RecordingPacket.version.desc()).limit(1))
    line = next((str(p).strip() for p in (packet.script_phrases or []) if isinstance(p, str) and p.strip()), "") if packet else ""
    material = " ".join(filter(None, [candidate.title, candidate.lesson, candidate.public_angle, line]))
    from tce.hooks import auto_inputs
    script = " ".join(str(t) for t in (packet.script_phrases or [])) if packet else line
    prepared = auto_inputs.for_candidate(ws, candidate_id, script)
    choices = auto_inputs.preferred(prepared)
    suggestions = [{"id": hid, "reason": "This opening uses your approved image." if hid == "proof-pop" else
                    "Your script contains the cues for this opening."} for hid in choices]
    suggestions.extend({"id": h.id, "reason": h.fit_reason}
                       for h in HOOKS if h.id not in choices and h.fits and matches(h, material)
                       and auto_inputs.can_prepare(h.id, prepared))
    if not suggestions:
        suggestions.append({"id":"word-by-word" if line else "whip-in",
                            "reason":"The viewer can read your first line as you say it." if line else
                            "This opens immediately on your footage and works with a single take."})
    return {"title":candidate.title, "first_line":line, "suggestions":suggestions[:3],
            "approved_picture":prepared.get("proof_picture"),
            "prepared_comment":prepared.get("comment"), "prepared_openings":choices,
            "status":packet.status if packet else "needs_script",
            "format_id":((candidate.gates or {}).get("_studio_draft") or {}).get("format_id"),
            "room_url":f"/topics/{candidate_id}",
            "record_url":f"/record?candidate={candidate_id}" if packet and packet.status in {"ready","exported"} else None}


def _cache_file(source: Path, ref: str) -> Path:
    return source.parent / f".{source.stem}-auditions" / (ref + ".mp4")


@router.post("/clips/{upload_id}/audition")
async def audition(upload_id: uuid.UUID, body: AuditionRequest, ws: uuid.UUID = Depends(require_owner),
                   db: AsyncSession = Depends(get_db)):
    row = await _upload(db, ws, upload_id)
    hook = BY_ID.get(body.hook_id)
    if hook is None:
        raise HTTPException(404, "Choose an opening from the studio.")
    source = Path(row.storage_path)
    if not source.is_file() or source.suffix.lower() in media.AUDIO_EXTS:
        raise HTTPException(409, "Choose a video with a picture to try this opening.")
    duration = row.duration_s or await media.probe_duration(source)
    if not duration:
        raise HTTPException(409, "The recording duration is unavailable. Try another clip.")
    plan = row.edit_plan or {}
    pictures = reels.pictures_of(plan)
    transcript = row.transcript or []
    from tce.hooks import auto_inputs
    approved = auto_inputs.studio_proof(ws, row.candidate_id, hook.id, body.inputs, pictures, preview=True)
    if approved:
        pictures = [*pictures, {"id":approved.stem, "file":approved.name, "_approved":approved}]
    from tce.api.routers.hooks import _opening_inputs
    from tce.api.routers.production import edit_revision, studio_ranges
    revision = edit_revision(row)
    body.inputs = _opening_inputs(hook.id, body.inputs)
    plan = studio_ranges(plan, hook.id, duration)
    renderer_version = 10
    identity = [renderer_version, row.sha256, hook.id, body.inputs, plan.get("keep"), plan.get("words"), transcript,
                reels.pictures_seen(pictures), (plan.get("overrides") or {}).get("accent")]
    ref = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    output = _cache_file(source, ref)
    base_ref = hashlib.sha256(("before:" + ref).encode()).hexdigest()[:24]
    baseline = _cache_file(source, base_ref)
    if not output.is_file() or not baseline.is_file():
        await db.close()
        async with _preview_slot:
            if not output.is_file() or not baseline.is_file():
                try:
                    await asyncio.to_thread(make_preview, source, output, duration, hook, body.inputs, plan,
                                            transcript, pictures, baseline)
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from None
    return {"edit_revision":revision, "ref": ref, "url": f"hooks/studio/clips/{upload_id}/auditions/{ref}",
            "original_url": f"hooks/studio/clips/{upload_id}/auditions/{base_ref}"}


@router.get("/clips/{upload_id}/auditions/{ref}")
async def audition_file(upload_id: uuid.UUID, ref: str, request: Request, ws: uuid.UUID = Depends(require_owner),
                        db: AsyncSession = Depends(get_db)):
    row = await _upload(db, ws, upload_id)
    if not re.fullmatch("[0-9a-f]{24}", ref):
        raise HTTPException(404, "Preview unavailable")
    output = _cache_file(Path(row.storage_path), ref)
    if not output.is_file():
        raise HTTPException(404, "Build the opening preview again.")
    return studio_video(request, output)


def _kept_dir(row):
    path = Path(row.storage_path)
    return path.parent / f".{path.stem}-kept"


@router.get("/clips/{upload_id}/kept")
async def kept_versions(upload_id: uuid.UUID, ws: uuid.UUID = Depends(require_owner),
                        db: AsyncSession = Depends(get_db)):
    row = await _upload(db, ws, upload_id)
    versions = []
    for marker in sorted(_kept_dir(row).glob("*/cut.json"), key=lambda file: file.stat().st_mtime, reverse=True):
        try:
            versions.append(json.loads(marker.read_text("utf-8")))
        except (ValueError, OSError):
            continue
    return {"versions": versions}


@router.post("/clips/{upload_id}/keep/{ref}")
async def keep_cut(upload_id: uuid.UUID, ref: str, ws: uuid.UUID = Depends(require_owner),
                   db: AsyncSession = Depends(get_db)):
    row = await _upload(db, ws, upload_id)
    if not re.fullmatch("[a-zA-Z0-9_-]{1,40}", ref):
        raise HTTPException(404, "Cut not found")
    folder = _kept_dir(row)
    target = folder / ref
    # A retry of a completed Keep reads its immutable receipt. Only the
    # current revision may create a new receipt, even during a racing render.
    if (target / "cut.json").is_file():
        return json.loads((target / "cut.json").read_text("utf-8"))
    from tce.api.routers.production import studio_verdict
    if row.render_ref != ref:
        raise HTTPException(409, "A newer version is available. Review it first.")
    ready, detail = studio_verdict(row)
    if not ready:
        raise HTTPException(409, detail)
    if row.render_ref != ref or not row.edited_path:
        raise HTTPException(409, "The cut has changed. Watch the new version before keeping it.")
    source = Path(row.edited_path)
    sidecar = _read_render_sidecar(source)
    if sidecar.get("render_ref") != ref or not source.is_file():
        raise HTTPException(409, "The export is still being finalized. Retry in a moment.")
    folder.mkdir(parents=True, exist_ok=True)
    receipt = ((row.edit_plan or {}).get("studio_revisions") or {}).get(ref) or {}
    if receipt.get("state") == "needs_input":
        raise HTTPException(409, receipt.get("reason") or "Finish the selected opening before keeping this cut.")
    info = {"render_ref": ref, "opening": receipt,
            "filename": row.original_filename, "url": f"hooks/studio/clips/{upload_id}/kept/{ref}"}
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        completed = Path(temp) / "complete"
        completed.mkdir()
        copy = completed / "video.mp4"
        before = source.stat()
        await asyncio.to_thread(shutil.copyfile, source, copy)
        after = source.stat()
        if (before.st_ino, before.st_mtime_ns, before.st_size) != (after.st_ino, after.st_mtime_ns, after.st_size) or (
            copy.stat().st_size != sidecar.get("file_size") or after.st_mtime_ns != sidecar.get("file_mtime_ns")
        ):
            raise HTTPException(409, "A newer edit arrived. Review it before keeping the file.")
        await db.refresh(row, with_for_update=True)
        if row.render_ref != ref or not studio_verdict(row)[0]:
            raise HTTPException(409, "The recording changed. Review the latest cut.")
        (completed / "cut.json").write_text(json.dumps(info), encoding="utf-8")
        try:
            os.rename(completed, target)
        except OSError:
            if not (target / "cut.json").is_file():
                raise
    return info


@router.get("/clips/{upload_id}/kept/{ref}")
async def saved_file(upload_id: uuid.UUID, ref: str, request: Request, download: bool = False, ws: uuid.UUID = Depends(require_owner),
                     db: AsyncSession = Depends(get_db)):
    row = await _upload(db, ws, upload_id)
    if not re.fullmatch("[a-zA-Z0-9_-]{1,40}", ref):
        raise HTTPException(404, "Cut not found")
    path = _kept_dir(row) / ref / "video.mp4"
    if not path.is_file():
        raise HTTPException(404, "Cut not found")
    return studio_video(request, path, filename=f"cut-{ref}.mp4", download=download)


async def _check_proof_topic(db, ws, candidate_id):
    cid = await db.scalar(select(TopicCandidate.id).where(
        TopicCandidate.workspace_id == ws, TopicCandidate.id == candidate_id))
    if not cid:
        raise HTTPException(404, "This video is unavailable.")


@router.post("/candidates/{candidate_id}/proof")
async def approve_proof(candidate_id: uuid.UUID, file: UploadFile, ws: uuid.UUID = Depends(require_owner),
                        db: AsyncSession = Depends(get_db)):
    from tce.hooks import auto_inputs
    await _check_proof_topic(db, ws, candidate_id)
    content = await file.read(10 * 1024 * 1024 + 1)
    try:
        return await asyncio.to_thread(auto_inputs.approve_picture, ws, candidate_id, content)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/candidates/{candidate_id}/proof")
async def revoke_proof(candidate_id: uuid.UUID, ws: uuid.UUID = Depends(require_owner),
                       db: AsyncSession = Depends(get_db)):
    from tce.hooks import auto_inputs
    await _check_proof_topic(db, ws, candidate_id)
    auto_inputs.remove_picture(ws, candidate_id)
    return {"removed": True}


@router.get("/candidates/{candidate_id}/proof/{key}")
async def show_proof(candidate_id: uuid.UUID, key: str, ws: uuid.UUID = Depends(require_owner),
                     db: AsyncSession = Depends(get_db)):
    from fastapi.responses import FileResponse
    from tce.hooks import auto_inputs
    await _check_proof_topic(db, ws, candidate_id)
    path = auto_inputs.picture(ws, candidate_id, key)
    if not path:
        raise HTTPException(404, "This picture is unavailable.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, no-store"})
