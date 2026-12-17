"""/production routes: recording docs, uploads, edit plans, render, publications, activity.

Every route depends on `require_private_workspace` and filters
`Model.workspace_id == ws` explicitly.

Nothing here publishes, posts or calls a metered API:
- export: Google Doc via the server's `gws` CLI when enabled, else a private .docx
- transcription: local faster-whisper worker, else `unavailable` with the reason
- render: local ffmpeg, else `unavailable`
- steps never auto-run after upload; the editor starts each one
- a running transcribe/render step holds a lease in `job_ids` (attempt, owning process,
  heartbeat). A step whose process died (restart, crash) is marked `interrupted` once
  its lease is provably dead: never while this process still runs it, and never while
  another process keeps heartbeating it. The original upload is kept and the editor
  retries with the same button. A superseded attempt can no longer write its result.

Publication receipts dedupe on (workspace, platform, external_post_id): a repeat POST
returns HTTP 200 with `{"duplicate": true, "publication": <existing row>}`; a new
receipt returns 201 with `"duplicate": false`.
"""

from __future__ import annotations

import asyncio
import re as _re
import hashlib
import io
import json
import logging
import os
import shutil
import socket
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial.recording_length import recording_details
from tce.api.private_access import refuse_lane_workspace, require_private_workspace, scoped_editor_workspace
from tce.db.session import get_db
from tce.db.workspace_filter import workspace_asr_hints, workspace_language
from tce.editorial import editor_rules
from tce.editorial import library as library_service
from tce.editorial.common import ORIGIN_TECHNICAL_VALIDATION
from tce.models.editorial import (
    EvidenceCollectionRun,
    PublicationReceipt,
    RecordingPacket,
    RecordingUpload,
    TopicCandidate,
    VideoPublication,
)
from tce.models.jennifer import RenderCheck
from tce.models.llm_job import LLMJob
from tce.models.recording_session import RecordingClip, RecordingSession
from tce.editorial.cut_reviews import TRIAL_RELEASE
from tce.production import (
    agent_talks,
    autoedit,
    first_cut_audio,
    media,
    publishing,
    qc,
    relisten,
    tail,
    tightcut,
    wordbox,
)
from tce.production import delivery
from tce.production import hootsuite
from tce.production import laughs as laugh_rules
from tce.production import rules as rule_text
from tce.production.backdrop import config as backdrop_config
from tce.production.backdrop import trial as backdrop_trial
from tce.production.creatorz import reels as creatorz_reels
from tce.production.creatorz import style_examples
from tce.production import sessions as recording_sessions
from tce.production.export import GoogleDocsClient, GwsDocsClient, export_packet_durable
from tce.production.retakes import (
    build_cues,
    caption_gap_s,
    edit_join,
    fmt_ts,
    frame_keep,
    is_word_level,
    map_to_edit,
    plan_edit,
    to_ass,
    to_srt,
    to_vtt,
    uncut_plan,
)
from tce.settings import settings

router = APIRouter(prefix="/production", tags=["production"])
_log = logging.getLogger(__name__)

PLATFORMS = ("facebook", "linkedin", "instagram", "youtube", "tiktok", "newsletter", "other")
_CHUNK = 1024 * 1024
_background: set[asyncio.Task] = set()

BUSY_STATUSES = ("transcribing", "rendering")
# Sitting notes that never became a change: taken back (rejected), or still waiting for
# "make it". A typed request's history on the video leaves them out (1-Oct review).
SITTING_NOTES_NEVER_MADE = ("rejected", "listening", "held")
PROCESS_OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
LEASE_PREFIX = "media-lease|"
LEASE_HEARTBEAT_S = 20.0
LEASE_TTL_S = 120.0
_active_attempts: set[str] = set()  # attempts running in THIS process
_STEP_LABEL = {
    "transcribing": ("transcription", "Transcribe"),
    "rendering": ("the render", "Render edit"),
}


class RecordingSessionCreate(BaseModel):
    candidate_id: uuid.UUID
    packet_id: uuid.UUID
    device_meta: dict[str, Any] = Field(default_factory=dict)
    # 25-Nov: the video he stopped partway through, when this take set records the rest.
    continues_upload_id: uuid.UUID | None = None


class RecordingClipCreate(BaseModel):
    local_clip_id: str = Field(min_length=1, max_length=120)
    mime_type: str = Field(min_length=1, max_length=120)
    extension: str = Field(min_length=1, max_length=12)


class RecordingClipFinish(BaseModel):
    active_duration_s: float = Field(ge=0)
    take_markers: list[dict[str, Any]] = Field(default_factory=list)
    # What the phone measured during the take (recording.js phoneReport). A diagnosis only:
    # anything that is not a short plain value is dropped, never a reason to refuse the clip.
    phone: dict[str, Any] | None = None

    @field_validator("phone", mode="before")
    @classmethod
    def _plain_phone_report(cls, value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        kept: dict[str, Any] = {}
        for key, item in list(value.items())[:24]:
            if isinstance(item, str):
                item = item[:120]
            elif not (item is None or isinstance(item, (bool, int, float))):
                continue
            kept[str(key)[:40]] = item
        return kept or None


class RecordingSessionFinish(BaseModel):
    selected_clip_ids: list[uuid.UUID] = Field(min_length=1)


def _recording_root() -> Path:
    return Path(settings.evidence_upload_dir) / "sessions"


def _clip_json(row: RecordingClip) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "local_clip_id": row.local_clip_id,
        "position": row.position,
        "status": row.status,
        "mime_type": row.mime_type,
        "duration_s": row.duration_s,
        "active_duration_s": row.active_duration_s,
        "chunk_count": row.chunk_count,
        "take_markers": row.take_markers or [],
        "timing_meta": row.timing_meta or {},
        "error_detail": row.error_detail,
    }


async def _recording_session_json(db: AsyncSession, row: RecordingSession) -> dict[str, Any]:
    clips = list(
        (
            await db.execute(
                select(RecordingClip)
                .where(
                    RecordingClip.workspace_id == row.workspace_id,
                    RecordingClip.session_id == row.id,
                )
                .order_by(RecordingClip.position)
            )
        )
        .scalars()
        .all()
    )
    return {
        "id": str(row.id),
        "candidate_id": str(row.candidate_id),
        "packet_id": str(row.packet_id),
        "packet_version": row.packet_version,
        "retake_index": row.retake_index,
        "status": row.status,
        "active_duration_s": row.active_duration_s,
        "selected_clip_ids": row.selected_clip_ids or [],
        "timeline_map": row.timeline_map or [],
        "canonical_upload_id": str(row.canonical_upload_id) if row.canonical_upload_id else None,
        "continues_upload_id": str(row.continues_upload_id) if row.continues_upload_id else None,
        "device_meta": row.device_meta or {},
        "error_detail": row.error_detail,
        "clips": [_clip_json(clip) for clip in clips],
    }


# ---------------------------------------------------------------------------
# Injection points (tests replace these)


def session_factory():
    from tce.db.session import async_session

    return async_session


def google_client() -> GoogleDocsClient | None:
    if settings.production_google_export.strip().lower() == "gws":
        return GwsDocsClient(settings.production_gws_binary)
    return None


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


# ---------------------------------------------------------------------------
# Step leases and restart recovery


def _lease_entry(step: str, attempt: str, at: datetime) -> str:
    return f"{LEASE_PREFIX}{step}|{attempt}|{PROCESS_OWNER}|{at.isoformat()}"


def parse_lease(job_ids: list[Any] | None) -> dict[str, Any] | None:
    for entry in reversed(job_ids or []):
        if isinstance(entry, str) and entry.startswith(LEASE_PREFIX):
            try:
                step, attempt, owner, at = entry[len(LEASE_PREFIX) :].split("|")
                return {
                    "step": step,
                    "attempt": attempt,
                    "owner": owner,
                    "heartbeat_at": datetime.fromisoformat(at),
                }
            except ValueError:
                return None
    return None


def _with_lease(job_ids: list[Any] | None, entry: str | None) -> list[Any]:
    kept = [j for j in job_ids or [] if not (isinstance(j, str) and j.startswith(LEASE_PREFIX))]
    return kept + ([entry] if entry else [])


def _lease_is_dead(row: RecordingUpload, now: datetime, *, startup: bool) -> bool:
    lease = parse_lease(row.job_ids)
    if lease is None:
        # Started before leases existed. At startup no process can still own it (the
        # previous server is gone); later, only a long silence proves it.
        if startup:
            return True
        return row.updated_at is not None and now - row.updated_at > timedelta(seconds=LEASE_TTL_S)
    if lease["attempt"] in _active_attempts:
        return False
    if lease["owner"] == PROCESS_OWNER:
        return True  # this process started it and no longer runs it
    return now - lease["heartbeat_at"] > timedelta(seconds=LEASE_TTL_S)


def _remove_partial_render(row: RecordingUpload) -> None:
    src = Path(row.storage_path)
    for part in src.parent.glob(f".{src.stem}-edited.rendering*"):
        part.unlink(missing_ok=True)
    for band in src.parent.glob(f".{src.stem}-captions*"):  # caption images of a dead render
        shutil.rmtree(band, ignore_errors=True)


async def reconcile_interrupted_uploads(
    db: AsyncSession, ws: uuid.UUID | None = None, *, startup: bool = False
) -> list[uuid.UUID]:
    """Turn busy uploads whose step died into a visible, retryable `interrupted` state."""
    now = _utcnow()
    stmt = select(RecordingUpload).where(RecordingUpload.status.in_(BUSY_STATUSES))
    if ws is not None:
        stmt = stmt.where(RecordingUpload.workspace_id == ws)
    changed: list[uuid.UUID] = []
    for row in (await db.execute(stmt)).scalars().all():
        if not _lease_is_dead(row, now, startup=startup):
            continue
        lease = parse_lease(row.job_ids)
        what, button = _STEP_LABEL.get(row.status, ("the step", "the step button"))
        if row.status == "rendering":
            _remove_partial_render(row)
        beat = f" (last heartbeat {lease['heartbeat_at']:%H:%M} UTC)" if lease else ""
        if Path(row.storage_path).exists():
            row.status = "interrupted"
            row.status_detail = (
                f"Interrupted: {what} stopped when the server restarted{beat}. "
                f"The original upload is kept. Click {button} to retry."
            )[:500]
        else:
            row.status = "failed"
            row.status_detail = (
                f"Interrupted: {what} stopped when the server restarted{beat}, and the "
                "original upload is missing from storage. Upload the file again."
            )[:500]
        row.job_ids = _with_lease(row.job_ids, None)
        changed.append(row.id)
    if changed:
        await db.commit()
    return changed


async def recover_media_on_startup() -> None:
    """Startup wiring: sweep now, then once more after a lease can have expired."""
    import structlog

    log = structlog.get_logger()
    for delay, startup in ((0.0, True), (LEASE_TTL_S + 5, False)):
        if delay:
            await asyncio.sleep(delay)
        try:
            async with session_factory()() as db:
                ids = await reconcile_interrupted_uploads(db, startup=startup)
            if ids:
                log.info("production.media_interrupted", count=len(ids), ids=[str(i) for i in ids])
        except Exception:
            log.warning("production.media_recovery_failed", exc_info=True)
        if startup:
            # After the sweep has marked dead steps: pick up edits and requests the
            # restart cut short, so nothing he asked for waits for a click.
            await resume_auto_work()


# ---------------------------------------------------------------------------
# Lookups


async def _candidate(db: AsyncSession, ws: uuid.UUID, candidate_id: uuid.UUID) -> TopicCandidate:
    row = (
        await db.execute(
            select(TopicCandidate).where(
                TopicCandidate.id == candidate_id, TopicCandidate.workspace_id == ws
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return row


async def _packet(db: AsyncSession, ws: uuid.UUID, packet_id: uuid.UUID) -> RecordingPacket:
    row = (
        await db.execute(
            select(RecordingPacket).where(
                RecordingPacket.id == packet_id, RecordingPacket.workspace_id == ws
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Packet not found")
    return row


async def _upload(db: AsyncSession, ws: uuid.UUID, upload_id: uuid.UUID) -> RecordingUpload:
    row = (
        await db.execute(
            select(RecordingUpload).where(
                RecordingUpload.id == upload_id, RecordingUpload.workspace_id == ws
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Upload not found")
    return row


def studio_ranges(plan, hook_id, duration):
    """Keep intentional non-speech actions on short, untrimmed automated takes."""
    if (duration and duration <= 30 and hook_id in {
            "beat-the-clock", "payoff-rewind", "hands-sound-first", "mistake-replay", "split-screen", "blind-ab"
        } and not (plan.get("overrides") or {}).get("keep") and not plan.get("manual_keep")
            and not plan.get("removed") and not (plan.get("overrides") or {}).get("cut")
            and all(isinstance(p,dict) and p.get("reason") == "pause" and not str(p.get("text","")).strip()
                    for p in plan.get("dropped") or [])):
        return {**plan, "keep_action":True, "keep":[[0.0,float(duration)]]}
    return plan


def edit_revision(row) -> str:
    """Bind a preview to the inputs that can affect its frames and sound."""
    from tce.hooks import edit_open
    plan = row.edit_plan or {}
    fields = [str(getattr(row, k, None)) for k in ("id", "candidate_id", "packet_id", "sha256", "render_ref")]
    fields.extend([edit_open.frozen(row), plan.get("overrides"), plan.get("keep"), plan.get("words"),
                   plan.get("pictures"), getattr(row, "transcript", None), plan.get("rendered_speed")])
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()[:32]


def guard_revision(row, expected):
    if expected is not None and expected != edit_revision(row):
        raise HTTPException(409, "This edit changed. Refresh the preview before applying it.")


def studio_verdict(row, ref=None, *, prior=False) -> tuple[bool, str]:
    """Draft playback is allowed. Only a completed matching revision may be delivered."""
    plan = row.edit_plan or {}
    ref = ref or row.render_ref
    if not ref or not row.edited_path:
        return False, "Wait for your finished edit."
    receipt = (plan.get("studio_revisions") or {}).get(ref) or {}
    selected = plan.get("studio_opening") or {}
    if receipt.get("state") == "needs_input":
        return False, receipt.get("reason") or "Finish the selected opening."
    if not prior and ref == row.render_ref and selected.get("hook_id"):
        if (receipt.get("state") != "applied" or receipt.get("hook_id") != selected["hook_id"]
                or receipt.get("opening_version") != selected.get("opening_version")):
            return False, "Render the selected opening before downloading."
    if receipt.get("requested_hook_id") and receipt.get("hook_id") != receipt["requested_hook_id"]:
        return False, "The finished edit is missing its selected opening."
    trend = receipt.get("trend_format") or {}
    if trend and trend.get("state") != "applied":
        return False, trend.get("detail") or "Finish the required trend step before downloading."
    if not prior and ref == row.render_ref and receipt.get("edit_revision") and receipt["edit_revision"] != edit_revision(row):
        return False, "The saved settings changed. Render and review this version."
    return True, ""


async def _checked_upload(db, ws, upload_id, expected):
    if expected is None:
        return await _upload(db, ws, upload_id)
    row = (await db.execute(select(RecordingUpload).where(
        RecordingUpload.id == upload_id, RecordingUpload.workspace_id == ws
    ).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Recording not found.")
    guard_revision(row, expected)
    return row


def upload_json(u: RecordingUpload) -> dict[str, Any]:
    plan = u.edit_plan or None
    ready, detail = studio_verdict(u)
    previous = None
    if not ready:
        for ref, saved in sorted(((plan or {}).get("studio_revisions") or {}).items(),
                                 key=lambda pair: pair[1].get("rendered_at",""), reverse=True):
            if saved.get("file") and (ref != u.render_ref or saved.get("opening_version") !=
                    ((plan or {}).get("studio_opening") or {}).get("opening_version")) and studio_verdict(u, ref, prior=True)[0]:
                previous = f"/api/v1/production/uploads/{u.id}/edited?opening_ref={ref}"
                break
    return {
        "last_good_url": previous,
        "edit_revision": edit_revision(u),
        "final_ready": ready, "final_detail": detail,
        "id": str(u.id),
        "candidate_id": str(u.candidate_id),
        "packet_id": str(u.packet_id) if u.packet_id else None,
        "original_filename": u.original_filename,
        "sha256": u.sha256,
        "duration_s": u.duration_s,
        "status": u.status,
        "status_detail": u.status_detail,
        "edit_running": u.status in BUSY_STATUSES or AUTO_MARK in (u.job_ids or []),
        "has_transcript": bool(u.transcript),
        "transcript": u.transcript,
        "edit_plan": plan,
        "captions_available": bool(plan and plan.get("keep")),
        "captions_srt_url": f"/api/v1/production/uploads/{u.id}/captions.srt" if plan else None,
        "captions_vtt_url": f"/api/v1/production/uploads/{u.id}/captions.vtt" if plan else None,
        "video_url": f"/api/v1/production/uploads/{u.id}/video" if u.storage_path else None,
        "edited_url": f"/api/v1/production/uploads/{u.id}/edited" if u.edited_path else None,
        "render_ref": u.render_ref,
        # T-27469: the speed the edit plays at (1 for an edit made before speeds).
        "speed": media.speed_value((plan or {}).get("rendered_speed")) if u.edited_path else 1.0,
        # 3-Oct: what Jennifer found on this render (the verdict, one line, the numbers).
        "qc": library_service.qc_json(u),
        # 3-Oct: "agent_talk" for a filmed voice call with an agent, null for a walk.
        "source": u.source,
        "agent_name": u.agent_name,
        # 4-Oct (C4.1): kept under the Library's Archived list, out of Still to do.
        "archived": u.archived_at is not None,
        # 11-Nov: the pictures he attached for the Creatorz writer.
        "pictures": creatorz_reels.pictures_json(u.id, plan),
        "created_at": _iso(u.created_at),
        "updated_at": _iso(u.updated_at),
    }


def publication_json(p: PublicationReceipt) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "candidate_id": str(p.candidate_id),
        "packet_id": str(p.packet_id) if p.packet_id else None,
        "platform": p.platform,
        "external_post_id": p.external_post_id,
        "url": p.url,
        "published_at": _iso(p.published_at),
        "final_text": p.final_text,
        "outcome": p.outcome or {},
        "recorded_by": p.recorded_by,
        "created_at": _iso(p.created_at),
    }


# ---------------------------------------------------------------------------
# Export


@router.post("/packets/{packet_id}/export")
async def export_packet_route(
    packet_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    # An export is a Google Doc shared with the owner's team: never for a lane workspace
    # (the exporting stage refuses it too). The one guard, before any lookup.
    refuse_lane_workspace(ws, "Exporting to Google Docs", "ייצוא ל-Google Docs")
    packet = await _packet(db, ws, packet_id)
    candidate = (
        await db.execute(
            select(TopicCandidate).where(
                TopicCandidate.id == packet.candidate_id, TopicCandidate.workspace_id == ws
            )
        )
    ).scalar_one_or_none()
    # An owner can press Export immediately after a rewrite, before the next
    # background pass. Resolve the existing identity first so it cannot fork.
    from tce.editorial import doc_sync, news_rules
    from tce.models.editorial import ExportIntent

    if candidate and news_rules.owner_policy(ws) and google_client() is not None:
        linked = await db.scalar(
            select(RecordingPacket.id)
            .outerjoin(ExportIntent, (ExportIntent.packet_id == RecordingPacket.id)
                       & (ExportIntent.workspace_id == ws))
            .where(RecordingPacket.workspace_id == ws,
                   RecordingPacket.candidate_id == candidate.id,
                   RecordingPacket.version < packet.version,
                   RecordingPacket.google_doc_id.is_not(None) | ExportIntent.document_id.is_not(None))
            .limit(1)
        )
        if linked and not packet.google_doc_id:
            outcome = await doc_sync.sync_candidate(db, ws, candidate.id)
            if (outcome["status"] not in {"current", "synced"}
                    or outcome.get("packet_id") != str(packet_id)):
                raise HTTPException(
                    status_code=409,
                    detail="The linked Google Doc could not be updated safely. "
                           "Your TCE script and the existing Doc are both kept.",
                )
            await db.refresh(packet)
            return {
                "status": "exported", "google_doc_id": packet.google_doc_id,
                "google_doc_url": packet.google_doc_url, "access": packet.google_doc_access,
            }
    try:
        result = await export_packet_durable(
            db,
            packet,
            candidate,
            client=google_client(),
            docx_dir=Path(settings.evidence_upload_dir) / str(ws) / "exports",
            docx_url=f"/api/v1/production/packets/{packet.id}/docx",
            team_emails=settings.production_doc_team_emails.split(","),
        )
    except Exception as exc:  # Google call failed mid-way: record it honestly
        packet.google_doc_access = {
            "intended": "restricted: owner only, no link sharing",
            "verified": False,
            "detail": f"Google export failed: {str(exc)[:300]}",
            "status": "failed",
        }
        await db.commit()
        raise HTTPException(status_code=502, detail=packet.google_doc_access["detail"]) from exc
    await db.commit()
    return result


@router.get("/packets/{packet_id}/docx")
async def packet_docx(
    packet_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    packet = await _packet(db, ws, packet_id)
    path = (
        Path(settings.evidence_upload_dir)
        / str(ws)
        / "exports"
        / f"packet-{packet.id}-v{packet.version}.docx"
    )
    if not path.exists():
        raise HTTPException(
            status_code=404, detail="No .docx generated yet; export the packet first"
        )
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=path.name,
    )


# ---------------------------------------------------------------------------
# Recording upload


def _allowed(upload: UploadFile) -> bool:
    allowed = {
        t.strip().lower() for t in settings.production_allowed_media_types.split(",") if t.strip()
    }
    ctype = (upload.content_type or "").split(";")[0].strip().lower()
    return ctype in allowed or ctype in {'', 'application/octet-stream', 'binary/octet-stream'}


@router.post("/candidates/{candidate_id}/recording", status_code=201)
async def upload_recording(
    candidate_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _candidate(db, ws, candidate_id)
    limit = settings.production_max_upload_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1_000_000:
        raise HTTPException(
            status_code=413, detail=f"File is larger than the {limit // 1_000_000} MB limit"
        )
    if not _allowed(file):
        raise HTTPException(
            status_code=415,
            detail=(
                f"Unsupported media type {file.content_type or 'unknown'}; "
                "upload a video or audio file"
            ),
        )

    folder = Path(settings.evidence_upload_dir) / str(ws) / str(candidate.id)
    folder.mkdir(parents=True, exist_ok=True)
    upload_id = uuid.uuid4()
    suffix = Path(file.filename or "").suffix.lower()[:10] or ".bin"
    tmp = folder / f".{upload_id}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        with tmp.open("wb") as fh:
            while chunk := await file.read(_CHUNK):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File is larger than the {limit // 1_000_000} MB limit",
                    )
                digest.update(chunk)
                fh.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Empty file")
    sha = digest.hexdigest()
    if (file.content_type or "").partition(";")[0].lower().strip() in {"", "application/octet-stream", "binary/octet-stream"}:
        try:
            with tmp.open("rb") as stream:
                header = stream.read(12)
            if not (header.startswith(b"\x1aE\xdf\xa3") or header[4:8] == b"ftyp"):
                raise ValueError()
            probe = await asyncio.wait_for(media.probe_media(tmp), 15)
            if not probe["has_video"] or not probe["has_audio"] or (probe["duration_s"] or 1) <= 0:
                raise ValueError()
            suffix = ".webm" if header.startswith(b"\x1aE\xdf\xa3") else ".mp4"
        except (ValueError, OSError, TimeoutError, media.StepUnavailableError):
            tmp.unlink(missing_ok=True)
            raise HTTPException(415, "Use a playable phone recording with video and audio.") from None

    existing = (
        await db.execute(
            select(RecordingUpload).where(
                RecordingUpload.workspace_id == ws, RecordingUpload.sha256 == sha
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        tmp.unlink(missing_ok=True)
        if existing.candidate_id != candidate.id:
            raise HTTPException(
                status_code=409,
                detail="This exact file is already attached to a different idea",
            )
        return JSONResponse(
            status_code=200, content={**upload_json(existing), "deduplicated": True}
        )

    final = folder / f"{upload_id}{suffix}"
    os.replace(tmp, final)

    previous = (
        (
            await db.execute(
                select(RecordingUpload).where(
                    RecordingUpload.workspace_id == ws,
                    RecordingUpload.candidate_id == candidate.id,
                    RecordingUpload.status != "superseded",
                )
            )
        )
        .scalars()
        .all()
    )
    packet = (
        await db.execute(
            select(RecordingPacket)
            .where(RecordingPacket.workspace_id == ws, RecordingPacket.candidate_id == candidate.id)
            .order_by(RecordingPacket.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    from tce.hooks import edit_open
    edit_open.capture(final, edit_open.binding(ws, candidate.id, packet.id if packet else None))
    row = RecordingUpload(
        id=upload_id,
        workspace_id=ws,
        candidate_id=candidate.id,
        packet_id=packet.id if packet else None,
        original_filename=(file.filename or "recording")[:300],
        storage_path=str(final),
        sha256=sha,
        status="uploaded",
        status_detail=(
            f"Uploaded {size // 1_000_000} MB. Retake set {len(previous) + 1}. "
            "Click Transcribe to start (nothing runs automatically)."
        ),
        job_ids=[],
    )
    db.add(row)
    now = _utcnow()
    for prev in previous:
        prev.status = "superseded"
        prev.status_detail = (
            f"Superseded by retake set {len(previous) + 1} ({row.original_filename}) "
            f"at {now:%Y-%m-%d %H:%M} UTC; kept for history"
        )
    if candidate.status not in ("published",):
        candidate.status = "recorded"
    await db.commit()
    await db.refresh(row)
    duration = await media.probe_duration(final)
    if duration:
        row.duration_s = duration
        await db.commit()
        await db.refresh(row)
    return {
        **upload_json(row),
        "deduplicated": False,
        "superseded_ids": [str(p.id) for p in previous],
    }


@router.get("/candidates/{candidate_id}/recordings")
async def list_recordings(
    candidate_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    await _candidate(db, ws, candidate_id)
    await reconcile_interrupted_uploads(db, ws)
    rows = (
        (
            await db.execute(
                select(RecordingUpload)
                .where(
                    RecordingUpload.workspace_id == ws, RecordingUpload.candidate_id == candidate_id
                )
                .order_by(RecordingUpload.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {"uploads": [upload_json(r) for r in rows]}


@router.get("/uploads/{upload_id}")
async def get_upload(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    await reconcile_interrupted_uploads(db, ws)
    return upload_json(await _upload(db, ws, upload_id))


# ---------------------------------------------------------------------------
# Transcribe, plan, render


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _load(s: AsyncSession, upload_id: uuid.UUID, ws: uuid.UUID) -> RecordingUpload:
    return (
        await s.execute(
            select(RecordingUpload).where(
                RecordingUpload.id == upload_id, RecordingUpload.workspace_id == ws
            )
        )
    ).scalar_one()


def _owns(row: RecordingUpload, attempt: str) -> bool:
    lease = parse_lease(row.job_ids)
    return lease is not None and lease["attempt"] == attempt and row.status in BUSY_STATUSES


async def _set_status(
    upload_id: uuid.UUID, ws: uuid.UUID, status: str | None, detail: str, attempt: str
) -> bool:
    """Write progress or an outcome only while this attempt still holds the lease."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        if not _owns(row, attempt):
            return False
        if status:
            row.status = status
        row.status_detail = detail[:500]
        if status not in BUSY_STATUSES:
            row.job_ids = _with_lease(row.job_ids, None)
        await s.commit()
        return True


async def _heartbeat(upload_id: uuid.UUID, ws: uuid.UUID, step: str, attempt: str) -> None:
    while True:
        await asyncio.sleep(LEASE_HEARTBEAT_S)
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            if not _owns(row, attempt):
                return
            row.job_ids = _with_lease(row.job_ids, _lease_entry(step, attempt, _utcnow()))
            await s.commit()


def _claim(row: RecordingUpload, status: str, detail: str) -> str:
    attempt = uuid.uuid4().hex[:12]
    _active_attempts.add(attempt)  # before commit: a concurrent read must see it as alive
    row.status = status
    row.status_detail = detail
    row.job_ids = _with_lease(row.job_ids, _lease_entry(status, attempt, _utcnow()))
    return attempt


async def _run_leased(upload_id: uuid.UUID, ws: uuid.UUID, step: str, attempt: str, work) -> None:
    # `work` is a factory, so a step that never starts leaves no unawaited coroutine
    beat = asyncio.create_task(_heartbeat(upload_id, ws, step, attempt))
    try:
        await work()
    finally:
        beat.cancel()
        _active_attempts.discard(attempt)


def _asr_language(ws: uuid.UUID | None) -> str | None:
    """The language the recogniser is asked for: the workspace's own in a Hebrew or
    French workspace (4-Oct, 8-Dec: never auto-detected, so a Hebrew or French stretch
    is never heard as English), else the server setting, exactly as before."""
    language = workspace_language(ws)
    if language != "en":
        return language
    return settings.production_transcribe_language or None


def _main_language(ws: uuid.UUID | None, words: list[dict[str, Any]]) -> str:
    """The second listen's main language. A Hebrew or French workspace is its own
    language (8-Dec: a French take was "NOT ENGLISH" and went as an aside); a stretch is
    compared with it, never with English."""
    language = workspace_language(ws)
    if language != "en":
        return language
    latin = sum(1 for w in words if wordbox.usable([{"text": w.get("text")}]))
    return "en" if latin >= 0.8 * len(words) else "other"


def _clip_language(ws: uuid.UUID | None) -> dict[str, str]:
    """Extra arguments for a clip heard again: the workspace's own language in a Hebrew
    or French workspace; none (auto, as before) elsewhere."""
    language = workspace_language(ws)
    return {"language": language} if language != "en" else {}


def _asr_hints(ws: uuid.UUID | None) -> dict[str, str]:
    """Extra arguments for any listen in the workspace's own language (9-Dec, IH4U): the
    names its speakers use, so "Malki" is not written "Maliki". None listed: nothing, the
    recogniser is asked exactly as before."""
    words = workspace_asr_hints(ws)
    return {"hotwords": words} if words else {}


async def _run_transcription(upload_id: uuid.UUID, ws: uuid.UUID, attempt: str) -> None:
    async def report(text: str) -> None:
        await _set_status(upload_id, ws, "transcribing", text, attempt)

    try:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            path, duration = row.storage_path, row.duration_s
        timings = await media.transcribe_local(
            path,
            ws_url=settings.production_transcribe_ws_url,
            language=_asr_language(ws),
            duration_s=duration,
            on_status=report,
            **_asr_hints(ws),
        )
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            if not _owns(row, attempt):
                return  # superseded by a retry; its result is the one that counts
            _new_transcript(row, timings)
            row.status = "transcribed"
            precise = bool(timings) and all(item.get("precision") == "word" for item in timings)
            row.status_detail = (
                f"Transcribed {len(timings)} {'words' if precise else 'segments'} locally. "
                + (
                    "Word timestamps are available. "
                    if precise
                    else "Timing uses whole-second segment starts, so cuts are approximate. "
                )
                + "Click Plan edit to find retakes."
            )
            row.job_ids = _with_lease(row.job_ids, None)
            await s.commit()
    except media.StepUnavailableError as exc:
        await _set_status(upload_id, ws, "unavailable", str(exc), attempt)
    except Exception as exc:
        await _set_status(
            upload_id, ws, "failed", f"Transcription failed: {str(exc)[:400]}", attempt
        )


@router.post("/uploads/{upload_id}/transcribe", status_code=202)
async def transcribe_upload(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    await reconcile_interrupted_uploads(db, ws)
    row = await _upload(db, ws, upload_id)
    if row.status in BUSY_STATUSES:
        return upload_json(row)
    if not Path(row.storage_path).exists():
        raise HTTPException(
            status_code=409, detail="The original upload is missing from storage; upload it again"
        )
    if not settings.production_transcribe_ws_url:
        row.status = "unavailable"
        row.status_detail = (
            "Transcription unavailable: no local transcription worker is configured "
            "on this server. "
            "Paid transcription is intentionally not used."
        )
        await db.commit()
        await db.refresh(row)
        return upload_json(row)
    attempt = _claim(
        row,
        "transcribing",
        f"Queued for local transcription ({media.fmt_duration(row.duration_s)} file)",
    )
    try:
        await db.commit()
    except BaseException:
        _active_attempts.discard(attempt)
        raise
    await db.refresh(row)
    _spawn(
        _run_leased(
            row.id, ws, "transcribing", attempt, lambda: _run_transcription(row.id, ws, attempt)
        )
    )
    return upload_json(row)


def _new_transcript(row: RecordingUpload, words: list[dict[str, Any]]) -> None:
    """A transcript from the recogniser or from outside: not heard a second time yet."""
    row.transcript = words
    if (row.edit_plan or {}).get("second_listen"):
        plan = dict(row.edit_plan)
        plan.pop("second_listen")
        row.edit_plan = plan


class PlanEditRequest(BaseModel):
    # Optional externally produced timings [{start_s, end_s, text}] (e.g. a manual transcript)
    transcript: list[dict[str, Any]] | None = None
    pause_threshold_s: float | None = Field(default=None, ge=0.2, le=10)


@router.post("/uploads/{upload_id}/plan-edit")
async def plan_edit_route(
    upload_id: uuid.UUID,
    body: PlanEditRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    row = await _upload(db, ws, upload_id)
    body = body or PlanEditRequest()
    if body.transcript is not None:
        _new_transcript(row, body.transcript)
    if not row.transcript:
        raise HTTPException(
            status_code=409, detail="No transcript yet. Transcribe the recording first."
        )
    await laugh_rules.find_laughs(row.storage_path, media.ffmpeg_path(), row.duration_s)
    await _compute_plan(db, ws, row, pause_threshold_s=body.pause_threshold_s)
    await db.commit()
    await db.refresh(row)
    return upload_json(row)


def aside_names(persona: Any = None) -> list[str]:
    """Who he talks to off camera. A client workspace (5-Oct, `persona`) has its own
    (TCE_WORKSPACE_ASIDE_NAMES), never the owner's dogs."""
    if persona is not None:
        return list(getattr(persona, "aside_names", ()) or ())
    return [n.strip() for n in settings.production_aside_names.split(",") if n.strip()]


async def _persona(ws: uuid.UUID | None, db: AsyncSession | None = None) -> Any:
    """The client workspace's persona (5-Oct), or None: every owner workspace keeps every
    prompt exactly as it was. A client workspace with no profile of its own gets a neutral
    persona (14-Dec, T-29120), never the owner's text."""
    from tce.db.workspace_filter import owner_workspace_ids
    from tce.editorial import persona as persona_service

    if ws is None or ws in owner_workspace_ids():
        return None
    try:
        if db is not None:
            return await persona_service.load_persona(db, ws)
        return await persona_service.load_persona_from(session_factory(), ws)
    except Exception:  # noqa: BLE001 - logged; the owner text is what ran before 5-Oct
        import structlog

        from tce.editorial.lane_profile import profile_for

        structlog.get_logger().warning("production.persona_unavailable", workspace=str(ws), exc_info=True)
        # Review 5-Oct: a configured client (idea lanes or its own language) never falls
        # back to the owner's text (his name, his dogs): the job fails instead.
        if profile_for(ws) is not None or workspace_language(ws) != "en":
            raise
        return None


async def _levels(path: str | Path | None, hiss: bool = False) -> list[float] | None:
    """10 ms levels of the recording, read once per file (about 5 s for a 10-minute walk)
    and kept beside it, keyed by size and time, so re-planning after an editing request is
    instant. `hiss`: only the band above 3.5 kHz, where an "s" shows. None when the audio
    cannot be read."""
    ff = media.ffmpeg_path()
    src = Path(path) if path else None
    if not ff or src is None or not src.exists():
        return None
    cache = src.with_name(f".{src.stem}-{'hiss' if hiss else 'levels'}.txt")
    stat = src.stat()
    key = f"{stat.st_size}:{int(stat.st_mtime)}"
    levels: list[float] | None = None
    try:
        if cache.exists():
            head, _, body = cache.read_text(encoding="utf-8").partition("\n")
            if head == key:
                levels = [float(x) for x in body.split()]
    except (OSError, ValueError):
        levels = None
    if levels is None:
        try:
            levels = await tightcut.measure_levels(str(src), ff, hiss=hiss)
        except RuntimeError:
            return None
        try:  # written aside and renamed: a crash never leaves a short envelope behind
            part = cache.with_name(cache.name + ".part")
            part.write_text(key + "\n" + " ".join(f"{v:.1f}" for v in levels), encoding="utf-8")
            os.replace(part, cache)
        except OSError:
            pass
    return levels or None


async def _speech_activity(path: str | Path | None) -> tightcut.Activity | None:
    """Where he speaks in the recording, from a 10 ms level reading (28-Sep). None when
    the audio cannot be read: the plan then falls back to the padded cut."""
    levels = await _levels(path)
    return tightcut.find_activity(levels) if levels else None


async def _find_laughs(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Read the recording's laughs once (29-Oct, Connie), outside any database session:
    on a long walk the detector takes about as long as the walk. The plan then reads the
    answer from beside the recording (_compute_plan). Never stops an edit."""
    if not laugh_rules.configured():
        return
    try:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            path, duration = row.storage_path, row.duration_s
        await laugh_rules.find_laughs(path, media.ffmpeg_path(), duration)
    except Exception:  # noqa: BLE001 - the cut goes on without laughs
        import structlog

        structlog.get_logger().warning("production.laughs_unavailable", upload=str(upload_id), exc_info=True)


# Laugh reads started ahead of the plan (auto_edit), held so they are not collected mid-run.
_laugh_reads: set[asyncio.Task[None]] = set()


def _start_laughs(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    if not laugh_rules.configured():
        return
    task = asyncio.create_task(_find_laughs(upload_id, ws))
    _laugh_reads.add(task)
    task.add_done_callback(_laugh_reads.discard)


async def talk_voices(
    row: RecordingUpload, words: list[dict[str, Any]] | None = None
) -> agent_talks.Voices | None:
    """Who says each word of an agent talk (3-Oct), from the call's own transcript; None
    for a walk. Lining up a long talk takes a moment, so it runs off the event loop."""
    if getattr(row, "source", None) != agent_talks.SOURCE:
        return None
    heard = list(words if words is not None else row.transcript or [])
    return await asyncio.to_thread(
        agent_talks.voices, heard, list(row.call_transcript or []), row.agent_name or "the agent"
    )


async def _speakers(row: RecordingUpload) -> dict[int, str] | None:
    """An agent talk's speaker for each word, for what Jennifer reads with his notes."""
    voices = await talk_voices(row)
    return voices.speaker_names() if voices is not None and voices.known else None


async def _compute_plan(
    db: AsyncSession, ws: uuid.UUID, row: RecordingUpload, *, pause_threshold_s: float | None = None
) -> None:
    """Plan the cut from the transcript. Cuts and restores an editing request made
    (edit_plan.overrides), the editor's review and the proofread record survive every
    re-plan. Word timings are cut tight on the audio (28-Sep)."""
    previous = dict(row.edit_plan or {})
    phrases: list[str] = []
    if row.packet_id:
        packet = (
            await db.execute(
                select(RecordingPacket).where(
                    RecordingPacket.id == row.packet_id, RecordingPacket.workspace_id == ws
                )
            )
        ).scalar_one_or_none()
        if packet is not None:
            phrases = list(packet.script_phrases or [])
    review = previous.get("review") or {}
    word_level = is_word_level(row.transcript or [])
    activity = await _speech_activity(row.storage_path) if word_level else None
    # 3-Oct, an agent talk: the agent's words are content, never cut by a rule or the
    # review (only his own request can cut them).
    voices = await talk_voices(row)
    # 5-Oct: a client workspace's own asides, never the owner's dogs.
    names = aside_names(await _persona(ws, db))
    # 29-Oct: laughs the detector found (read ahead by _find_laughs); none = the cut as before.
    laughs = laugh_rules.cached(row.storage_path) if word_level and laugh_rules.configured() else None
    overrides = previous.get("overrides")
    cleanup = previous.get("first_cut_audio")
    # Once, before the first rendering. Notes, explicit restores and later edits win.
    if (cleanup is None and not getattr(row, "render_ref", None) and not overrides
            and voices is None and activity is not None and activity.levels
            and row.storage_path and Path(row.storage_path).is_file()):
        ff = media.ffmpeg_path()
        if ff and (laughs is not None or not laugh_rules.configured()):
            try:
                band = await tightcut.measure_levels(str(row.storage_path), ff, speech_band=True)
                cleanup = await asyncio.to_thread(first_cut_audio.cleanup, row.transcript or [],
                                                  activity.levels, band, laughs or [])
                if cleanup["trim"] or cleanup["denoise"]:
                    overrides = autoedit.merge_overrides(
                        {}, [], [], trim=cleanup["trim"], denoise=cleanup["denoise"]
                    )
            except (OSError, RuntimeError):
                _log.warning("First cut speech-band measurement unavailable for %s", row.id)
    # A long walk takes a second or more to plan: off the event loop.
    plan = await asyncio.to_thread(
        plan_edit,
        row.transcript,
        phrases,
        pause_threshold_s=pause_threshold_s or settings.production_pause_threshold_s,
        duration_s=row.duration_s,
        activity=activity,
        removals=review.get("removals") if review.get("state") == "done" else None,
        overrides=overrides,
        aside_names=names,
        protected=voices.agent_words if voices is not None else (),
        language=workspace_language(ws),
        laughs=laughs,
    )
    if voices is not None:
        plan["voices"] = {
            "agent": voices.agent,
            "agent_words": len(voices.agent_words),
            "words": len(row.transcript or []),
            "known": voices.known,
            "matched": voices.matched,
            "offset_s": voices.offset_s,
        }
    if word_level:
        if overrides:
            plan["overrides"] = overrides
    else:
        plan = autoedit.apply_overrides(plan, overrides)
    if cleanup is not None:
        plan["first_cut_audio"] = cleanup
    if (not getattr(row, "edited_path", None) and not getattr(row, "render_ref", None)
            and row.storage_path and Path(row.storage_path).suffix.lower() not in media.AUDIO_EXTS
            and creatorz_reels.enabled_for(ws)):
        backdrop_config.automatic(ws, row.id, plan)
    if previous.get("proofread") is not None:
        plan["proofread"] = previous["proofread"]
    if review:
        plan["review"] = review
    if previous.get("second_listen"):
        # Once per transcript: a re-plan must not send every stretch to be heard again
        # (and undo a correction he asked for on the words it would hear).
        plan["second_listen"] = previous["second_listen"]
    if activity is not None:
        # 30-Sep: kept words whose end the phone cut ("cou" for "course"). No cut can
        # bring the sound back, so the card says so before he finds it by ear.
        hiss = await _levels(row.storage_path, hiss=True)
        kept = {int(w["index"]) for w in plan.get("words") or [] if "index" in w}
        marks = autoedit.word_marks(row.transcript or [], None, activity.levels, activity.low_db, hiss=hiss)
        plan["phone_cut"] = [
            {
                "index": i,
                "text": str(row.transcript[i]["text"]),
                "source_s": round(float(row.transcript[i]["start_s"]), 2),
                "edit_s": round(map_to_edit(float(row.transcript[i]["start_s"]), plan["keep"]) or 0.0, 2),
            }
            for i, m in sorted(marks.items())
            if m == "phone cut its end short" and i in kept
        ]
    from tce.hooks import edit_open
    snapshot = edit_open.frozen(row)
    candidate_id = getattr(row, "candidate_id", None)
    if snapshot is None and candidate_id is not None and edit_open.hook_on(ws, candidate_id) is not None:
        snapshot = edit_open.binding(ws, candidate_id, getattr(row, "packet_id", None))
    if snapshot is not None and snapshot.get("hook_id"):
        plan["studio_opening"] = snapshot
        # Preserve explicit opening choices on a phrase-level transcript or a freshly computed cut.
        durable = {k:v for k,v in (previous.get("overrides") or {}).items() if k in {"style","studio_inputs","pictures","backdrop","backdrop_redos"}}
        if durable:
            plan["overrides"] = {**(plan.get("overrides") or {}), **durable}
    if previous.get("backdrop_delivery"):
        plan["backdrop_delivery"] = previous["backdrop_delivery"]
    if "studio_revisions" in previous:
        plan["studio_revisions"] = previous["studio_revisions"]
    # 14-Dec ("Listen harder before you offer your way": Creatorz chosen, Pill made, and the
    # card lit Creatorz so a tap on it did nothing): the style the edit on the card was made
    # in, and why Creatorz was not, describe that file, which a new plan does not change.
    # Only the next render rewrites them.
    for key in ("rendered_style", "style_failure"):
        if key in previous:
            plan[key] = previous[key]
    row.edit_plan = plan
    mc = plan["meaning_check"]
    drops = [d for d in plan["dropped"] if d["reason"] != "pause"]
    pauses = [d for d in plan["dropped"] if d["reason"] == "pause"]
    if mc["status"] == "blocked":
        row.status = "needs_review"
        row.status_detail = f"Needs review: {mc['issues'][0]['detail']}"[:500]
    else:
        row.status = "planned"
        row.status_detail = (
            f"Plan ready: keep {len(plan['keep'])} ranges ({plan['stats']['kept_seconds']:.0f}s), "
            f"drop {len(drops)} retakes and {len(pauses)} pauses. Meaning check passed. "
            f"{plan['timing']['summary']}."
        )


def _caption_text(row: RecordingUpload, fmt: str) -> str:
    # The row can already hold a later plan while the library still serves the older MP4.
    if row.captions_path:
        try:
            return Path(row.captions_path).with_suffix(f".{fmt}").read_text(encoding="utf-8")
        except FileNotFoundError:
            pass  # older recordings might only have the plan
    if not row.edit_plan:
        raise HTTPException(status_code=409, detail="No edit plan yet")
    cues = build_cues(row.edit_plan, workspace_language(getattr(row, "workspace_id", None)))
    return to_srt(cues) if fmt == "srt" else to_vtt(cues)


@router.get("/uploads/{upload_id}/captions.{fmt}")
async def captions(
    upload_id: uuid.UUID,
    fmt: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    if fmt not in ("srt", "vtt"):
        raise HTTPException(status_code=404, detail="Unknown caption format")
    row = await _upload(db, ws, upload_id)
    media_type = "application/x-subrip" if fmt == "srt" else "text/vtt"
    return PlainTextResponse(
        _caption_text(row, fmt),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="captions-{row.id}.{fmt}"'},
    )


def render_ref(rendered_keep: list[list[float]], captions: str, attempt: str) -> str:
    """A short id for one render: its frame keep, its captions and the attempt.

    The keep alone is not enough: a caption fix re-renders with the same keep, and the
    player must still see a new address. The attempt makes every render its own.
    """
    body = "\x1f".join([json.dumps(rendered_keep), captions, attempt])
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def render_sidecar(edited: str | Path) -> Path:
    """What a render was made from (its caption data, what it did about loudness),
    beside the edit: "<name>-edited.render.json"."""
    p = Path(edited)
    return p.with_name(f"{p.stem}.render.json")


def _write_render_sidecar(edited: Path, data: dict[str, Any]) -> None:
    """Written aside and renamed, like the edit. Never fails a render: without it the
    check says the captions could not be checked."""
    target = render_sidecar(edited)
    part = target.with_name(f".{target.name}.{os.urandom(4).hex()}.part")
    try:
        part.write_text(json.dumps(data), encoding="utf-8")
        os.replace(part, target)
    except (OSError, TypeError, ValueError):
        part.unlink(missing_ok=True)


def _read_render_sidecar(edited: str | Path) -> dict[str, Any]:
    try:
        data = json.loads(render_sidecar(edited).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


CREATORZ_ASK_WAIT_S = 900.0


def creatorz_voice_path(edited: str | Path) -> Path:
    """The voice alone of a Creatorz render, beside the edit: what Jennifer listens to."""
    p = Path(edited)
    return p.with_name(f"{p.stem}.voice.wav")


def qc_listen_source(edited: str | Path, sidecar: dict[str, Any]) -> Path:
    """Music and whooshes under the words must not read as words he did not say or pauses
    that are not there, so her ear gets the voice of a Creatorz render."""
    voice = creatorz_voice_path(edited)
    return voice if sidecar.get("style") == creatorz_reels.CREATORZ and voice.exists() else Path(edited)


_REEL_PACING_LINES = ("first word at", "tail after the last word", "pauses over")


@dataclass
class _Styled:
    """A finished Creatorz render, for the rest of _run_render."""

    shots: int
    checklist: list[list[str]]
    captions: list[list[Any]]
    keep: list[list[float]]  # what the file was cut on: the edit with the air taken out
    cache: dict[str, Any]
    backdrop: dict[str, Any] | None = None  # 18-Nov: what the new-backgrounds step did
    opening: str = ""  # T-25711: how the edit opens on the hook picked for this topic

    def detail(self, length: str, top_text: str | None, denoise: str | None) -> str:
        # The engine's three short-reel pacing lines (first word on frame 1, a 0.2 s tail, no
        # pause over 0.3 s) are rules for a 30 second reel. This is a full edit whose pacing
        # Jennifer checks, so they are not counted here: "15 of 18" on every card read as a
        # failure the moment clients could see it (11-Nov, before the switch was opened).
        scored = [
            v for v in self.checklist
            if v[0] in ("PASS", "FAIL") and not str(v[1]).startswith(_REEL_PACING_LINES)
        ]
        passed = sum(1 for v in scored if v[0] == "PASS")
        missing = [
            what
            for what, on in (("the fixed top line", top_text), ("the background-noise cleaning", denoise))
            if on
        ]
        return (
            f"Creatorz style ready: {self.shots} shots, {length} long, checklist {passed} of {len(scored)}"
            + (f". This style leaves out {' and '.join(missing)}" if missing else "")
            + backdrop_config.said(self.backdrop)
            + (f". {self.opening.rstrip('.')}" if self.opening else "")
        )[:500]


async def _interviewer_room(fmt: Any, tight: list[list[float]], words: list[dict[str, Any]], src: Path, report) -> tuple[
        list[list[float]], list[Any], str]:
    """The keep with room for the interviewer's questions, the questions placed, and one
    plain sentence on it ("" when this video has no questions). Never fails the render."""
    from tce.hooks import trend_voice
    from tce.services.tts import TTSService

    wanted = trend_voice.asks(fmt)
    if not wanted:
        return tight, [], ""
    too_long = [a for a in wanted if len(a.text) > settings.interviewer_max_chars]
    wanted = [a for a in wanted if a not in too_long]
    note = " ".join(f"No question before round {a.round or 1}: it is too long to read out." for a in too_long)
    if not settings.elevenlabs_api_key or not settings.interviewer_voice_id:
        return tight, [], " ".join(filter(None, [note, "The interviewer's voice was not added: no voice is set up."]))
    if not wanted:
        return tight, [], note
    await report(f"Making the interviewer's {len(wanted)} question{'s' if len(wanted) > 1 else ''}")
    folder = src.with_name(f".{src.stem}-interviewer")

    async def speak(text: str, path: Path) -> float:
        svc = TTSService(api_key=settings.elevenlabs_api_key, voice_id=settings.interviewer_voice_id,
                         model=settings.elevenlabs_model, output_dir=str(folder / "tmp"))
        made = await svc.generate([{"narratorText": text}])
        os.replace(made.file_path, path)
        shutil.rmtree(Path(made.file_path).parent, ignore_errors=True)
        return made.duration_seconds

    files, lengths, failed = await trend_voice.voice_files(
        wanted, folder, settings.interviewer_voice_id, settings.elevenlabs_model, speak
    )
    if failed:
        return tight, [], " ".join(filter(None, [note, failed]))
    at = trend_voice.line_starts(fmt, words, tight, wanted)
    new, holds, left = trend_voice.make_room(tight, words, at, wanted, lengths, files)
    return new, holds, " ".join(filter(None, [trend_voice.said(holds, left, ""), note]))


async def _render_creatorz(
    upload_id: uuid.UUID, ws: uuid.UUID, attempt: str, src: Path, plan: dict[str, Any], keep: list[list[float]],
    size: tuple[int, int], out: Path, lang: str, transcript: list[dict[str, Any]], report,
    late_ms: int = 0, hook: Any = None, fmt: Any = None,
) -> tuple[_Styled | None, str | None]:
    """The finished Creatorz file at `out` and what the render needs to say about it, or
    (None, why) so the same render makes the Pill version instead."""
    from tce.hooks import edit_open, format_edit, library as hook_library
    from tce.llm import LLMUnavailable
    from tce.llm.queue import QueueError

    if size[1] < size[0]:
        return None, "it needs an upright recording"
    words = creatorz_reels.engine_words(
        plan.get("words") or [], lang, (plan.get("overrides") or {}).get("caption_anchors")
    )
    if not words:
        return None, "this video has no word-by-word transcript"
    levels = await _levels(src)
    tight = [list(r) for r in keep]
    if levels and not (fmt and fmt.id == "beat-montage") and not plan.get('keep_action'):
        floor = tightcut.find_activity(levels).low_db + 2.0  # this recording's own "speech has stopped" level
        tight = creatorz_reels.tighten_keep(
            keep, levels, words, protect=laugh_rules.spans(plan), transcript=transcript, edge_db=floor
        )
    if not tight:
        return None, "there is no voice in this edit"
    # T-29310: the interviewer's question goes into his pause before each round, so the
    # ranges that open a round reach back into it before anything is cut to shots.
    tight, holds, asked_note = await _interviewer_room(fmt, tight, words, src, report)
    pictures = creatorz_reels.pictures_of(plan)
    key = creatorz_reels.moments_key(tight, words, pictures)
    if hook is not None:  # T-25711: a hook picked for this topic asks the moments again
        key = f"{key}-{hook.id}-{edit_open.RECIPE_VERSION}-{(plan.get('studio_opening') or {}).get('opening_version','legacy')}"
    if fmt is not None:  # T-25834: so does a trend format
        # Distinct approved packet versions can share footage and have different spoken anchors.
        anchors = hashlib.sha256(repr((getattr(fmt, "approved_lines", ()), getattr(fmt,"asset_mode",None), getattr(fmt,"source_credit",None))).encode()).hexdigest()[:12]
        key = f"{key}-{fmt.id}-studio6-{anchors}"

    async def ask(prompt: str, system: str, schema: dict[str, Any], try_no: int) -> dict[str, Any]:
        try:
            answer = await _ask(
                creatorz_reels.MOMENTS_JOB, prompt, system, schema, ws, f"{upload_id}:{key}:{try_no}",
                wait_timeout_s=CREATORZ_ASK_WAIT_S, prompt_version=creatorz_reels.PROMPT_VERSION,
                max_tokens=8000, requeue_failed=True,
            )
        except (LLMUnavailable, QueueError) as exc:
            raise creatorz_reels.CreatorzFailed("the writer of the text moments did not answer") from exc
        return answer.structured or {}

    work = src.with_name(f".{src.stem}-creatorz-{attempt}")
    try:
        saved = plan.get("creatorz") or {}
        reuse_moments = saved.get("key") == key and saved.get("moments")
        shots = await asyncio.to_thread(creatorz_reels.shots_for, tight, words) if hook or fmt or not reuse_moments else []
        inputs = (plan.get("overrides") or {}).get("studio_inputs") or (plan.get("studio_opening") or {}).get("inputs") or {}
        from tce.hooks import auto_inputs
        assets = list(pictures)
        approved = auto_inputs.studio_proof(
            ws, (plan.get("studio_opening") or {}).get("candidate_id"),
            hook.id if hook else None, inputs, assets,
        )
        if approved:
            assets.append({"id": approved.stem, "file": approved.name})
        recipe = edit_open.recipe(hook, shots, assets, inputs) if hook is not None else None
        if recipe and fmt:
            from tce.hooks import format_edit
            recipe["format_labels"] = format_edit.ensure_beats([], shots, fmt)[2]
        if reuse_moments:
            chosen = {"moments": saved["moments"], "punchline": saved.get("punchline")}
            if saved.get("opening"):
                chosen["opening"] = saved["opening"]
        else:
            examples = style_examples.for_workspace(ws) if fmt is None else []
            await report(
                "Creatorz style: choosing the words that pop, on the subscription"
                + (f", in the style of your {len(examples)} example reels" if examples else "")
            )
            try:
                chosen = await creatorz_reels.get_moments(
                    shots, lang, ask, pictures=pictures, hook=hook, fmt=fmt, style=style_examples.directive(ws)
                )
            except creatorz_reels.CreatorzFailed:
                if recipe is None:
                    raise
                # The opening and trend cues are deterministic. An unavailable creative writer cannot erase the user's edit.
                beats, detail, _ = format_edit.ensure_beats([], shots, fmt) if fmt else ([], "", [])
                chosen = {"moments":beats, "punchline":None, "opening":detail}
        # 11-Nov: the engine gets each picture as its file; the saved moments keep the ids.
        if fmt is not None and fmt.id == "what-it-costs":
            from tce.hooks import format_edit
            chosen["moments"] = format_edit.price_cards(chosen["moments"], shots, pictures)
        moments, missing = creatorz_reels.with_picture_files(
            chosen["moments"], pictures, creatorz_reels.pictures_dir(src)
        )
        if missing:
            _log.warning("creatorz %s: left out picture(s) %s, the file is gone", upload_id, ", ".join(missing))
        if fmt is not None:
            chosen["format_receipt"] = format_edit.receipt(fmt, shots, moments)
            if asked_note:
                receipt = chosen["format_receipt"]
                receipt["interviewer"] = {"asked": [h.round or 1 for h in holds], "note": asked_note}
                receipt["detail"] = " ".join(filter(None, [receipt.get("detail"), asked_note]))
        if holds:
            from tce.hooks import trend_voice
            moments = [*moments, *trend_voice.moments(holds, shots)]
        made = await creatorz_reels.render_reel(
            src=src, words=words, keep=tight, lang=lang, work=work, moments=moments,
            **({"studio_opening":recipe, "studio_pictures":{
                str(p["id"]): str(approved if approved and p["id"] == approved.stem else
                                  creatorz_reels.pictures_dir(src) / Path(str(p["file"])).name) for p in assets
            }} if recipe else {}),
            punchline=chosen["punchline"], bed=None if fmt and fmt.id=="beat-montage" else creatorz_reels.bed_for(upload_id), on_status=report,
            caption_gap_s=caption_gap_s(plan.get("overrides")),
            caption_anchors=[w["caption_anchor"] for w in wordbox.on_edit_timeline(
                plan.get("words") or [], tight, (plan.get("overrides") or {}).get("caption_anchors")
            ) if "caption_anchor" in w],
            # 18-Nov: new backgrounds on every other scene, only when he switched it on for this video.
            backdrop=backdrop_config.for_render(ws, upload_id, src, plan),
            # 19-Nov: the sound a moment later when this recording's lips trail it.
            **({"sound_delay_ms": late_ms} if late_ms else {}),
            # T-25711: his color from the hook studio, when he chose one.
            **({"accent": accent} if (accent := hook_library.accent_rgb(ws)) else {}),
        )
        os.replace(made.voice, creatorz_voice_path(out))
        os.replace(made.out, out)
    except creatorz_reels.CreatorzFailed as exc:
        return None, str(exc)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        return None, f"the engine stopped ({str(exc)[:200]})"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    await media.make_light_copy(out, report)
    actual = getattr(made, "studio_opening", None)
    if hook is not None:
        applied = actual and actual.get("state") == "applied"
        chosen["studio_receipt"] = actual or {"id": hook.id, "state":"needs_input", "reason":"The opening has no rendered frames."}
        reason = chosen["studio_receipt"].get("reason") or "The selected opening was not rendered."
        chosen["opening"] = f"Opens with {hook.name}." if applied else f"{hook.name}: {reason}"
    if fmt is not None and (hook is not None or missing):
        chosen["opening"] = " ".join(filter(None, [chosen["opening"] if hook is not None else "", chosen["format_receipt"]["detail"]]))
    return _Styled(made.shots, made.checklist, made.captions, tight, {
        "key": key, "keep": tight, **chosen, "pictures": creatorz_reels.pictures_seen(pictures),
    }, made.backdrop, chosen.get("opening", "")), None


async def _run_render(upload_id: uuid.UUID, ws: uuid.UUID, attempt: str, mode: str, *,
                      qc_retry: bool = False) -> None:
    async def report(text: str) -> None:
        await _set_status(upload_id, ws, "rendering", text, attempt)

    try:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            src, plan, duration = Path(row.storage_path), dict(row.edit_plan or {}), row.duration_s
            candidate_id, packet_id = row.candidate_id, row.packet_id
            from tce.hooks import spoken_results
            spoken_packet = await spoken_results.source(s, ws, packet_id, candidate_id)
            packet_lines = None
            if packet_id and mode == "cut" and src.suffix.lower() not in media.AUDIO_EXTS:
                packet_lines = await s.scalar(select(RecordingPacket.script_phrases).where(
                    RecordingPacket.id == packet_id, RecordingPacket.workspace_id == ws,
                    RecordingPacket.candidate_id == candidate_id,
                ))
            words = list(row.transcript or [])
            previous_ref = row.render_ref
            from tce.hooks import edit_open
            requested_opening = edit_open.frozen(row) or edit_open.binding(ws, row.candidate_id, row.packet_id)
            plan["studio_opening"] = requested_opening
            first_preview = not (row.edited_path or previous_ref)
            if qc_retry and row.edited_path and previous_ref:
                previous = _read_render_sidecar(row.edited_path)
                old_stamp = previous.get("generated_cut") or {}
                first_preview = (previous.get("render_ref") == previous_ref
                                 and old_stamp.get("release") == TRIAL_RELEASE and old_stamp.get("first") is True)
        # 19-Oct: background-noise cleaning asked for in a note; the uncut version too.
        denoise = (plan.get("overrides") or {}).get("denoise")
        # 20-Oct: a fixed line at the top over the whole video, asked for in a note.
        top_text = (plan.get("overrides") or {}).get("top_caption")
        if mode == "uncut":
            if not duration:
                duration = await media.probe_duration(src)
            plan = uncut_plan(plan, duration)
        keep = plan.get("keep") or []
        if mode == "cut":
            plan = studio_ranges(plan, requested_opening.get("hook_id"), duration)
            keep = plan.get("keep") or keep
        audio_only = src.suffix.lower() in media.AUDIO_EXTS
        size = media.AUDIO_ONLY_CANVAS if audio_only else await media.probe_video_size(src)
        # 19-Nov: a recording with few pictures a second shows lips that trail the sound. The
        # sound is then played a moment later, in both styles; 0 for a recording that keeps up.
        late_ms = 0 if audio_only else media.sound_delay_for(await media.picture_gap_ms(src))
        if size is None:
            raise RuntimeError("could not read the video frame size with ffprobe")
        # Keep the bytes of a Studio revision immutable even if a superseded attempt finishes late.
        from tce.hooks import format_edit
        fmt = format_edit.format_on(ws, candidate_id, packet_id, packet_lines) if mode == "cut" and not audio_only else None
        studio_revision = bool(spoken_packet or requested_opening.get("hook_id") or fmt or plan.get("studio_revisions"))
        file_tag = "-" + hashlib.sha256(attempt.encode()).hexdigest()[:14] if studio_revision else ""
        out = src.with_name(f"{src.stem}{file_tag}-edited.mp4")
        # TJ's look (28-Sep): the word being said on an orange box, when every caption
        # word has its own timing and Roboto can draw it; the plain captions otherwise.
        band_dir = src.with_name(f".{src.stem}-captions-{attempt}")
        band = None
        if mode == "uncut":  # every word he said, on the recording's own clock
            spoken = [
                {"text": w["text"], "start": float(w["start_s"]), "end": float(w["end_s"])}
                for w in words
            ] if is_word_level(words) else []
        else:
            spoken = list(plan.get("words") or [])
        lang = workspace_language(ws)
        cues = build_cues({**plan, "words": spoken} if spoken else plan, lang)
        srt_text = to_srt(cues)
        on_edit = wordbox.on_edit_timeline(spoken, keep, (plan.get("overrides") or {}).get("caption_anchors"), lang)
        pages = None
        # 10-Nov: Creatorz style, when he chose it for this video. It never decides what
        # stays, only how the edit looks; if it cannot run he gets the Pill version and why.
        styled: _Styled | None = None
        style_failure = None
        # T-25711: the hook picked for this topic in the hook library. A video with no style
        # chosen gets the Creatorz edit when the editor can draw that hook, so it opens with it.
        # T-25834: so does a trend format on the topic; the edit puts its words on screen.
        from tce.hooks import edit_open

        hook = edit_open.for_upload(ws, row) if mode == "cut" and not audio_only else None
        chosen_style = (plan.get("overrides") or {}).get("style")
        wants_creatorz = creatorz_reels.style_of(plan) == creatorz_reels.CREATORZ or (
            chosen_style is None
            and ((hook is not None and hook.id in edit_open.DRAWN) or fmt is not None)
            and (hook is not None or fmt is not None or creatorz_reels.enabled_for(ws))
        )
        montage_opening = None
        silent_montage = bool(fmt and fmt.id=="beat-montage" and not spoken)
        plain_footage = bool(hook and hook.id in edit_open.SPEECH_OPTIONAL and not spoken and not fmt)
        if silent_montage or plain_footage:
            source_media = await media.probe_media(src)
            if silent_montage:
                from tce.hooks import montage
                await report("Cutting your source clips to the original 120 BPM beat")
                keep = await montage.select_spans(src, keep, duration)
                await montage.render(src, out, keep)
            else:
                from tce.hooks import original_footage
                await report("Cutting the original footage and keeping its recorded sound")
                await original_footage.render(src, out, keep, bool(source_media.get("has_audio")))
            if hook is not None:
                from tce.production.creatorz.engine.creatorz_reel.opening import overlay_encoded
                pictures = creatorz_reels.pictures_of(plan)
                files = {str(p["id"]):creatorz_reels.pictures_dir(src)/Path(str(p["file"])).name for p in pictures}
                from tce.hooks import auto_inputs
                approved = auto_inputs.studio_proof(
                    ws, requested_opening.get("candidate_id"), hook.id, requested_opening.get("inputs"), pictures,
                )
                if approved:
                    files[approved.stem] = approved
                    pictures.append({"id": approved.stem, "file": approved.name})
                recipe = edit_open.recipe(hook, creatorz_reels.shots_for(keep, []), pictures, requested_opening.get("inputs"))
                if hook.id == "hands-sound-first" and (not source_media.get("has_audio") or silent_montage):
                    recipe.update(state="needs_input", reason="Use an edit that keeps the recorded action sound.")
                await report("Compositing the selected opening over your footage")
                montage_opening = await asyncio.to_thread(
                    overlay_encoded, out, size, recipe, files,
                    replay_source_audio=bool(plain_footage and source_media.get("has_audio")),
                )
            await media.make_light_copy(out, report)
            plan = {**plan, "keep": keep}
            cues, srt_text, on_edit = [], "", []
        elif mode == "cut" and not audio_only and wants_creatorz:
            if fmt and fmt.id == "beat-montage":
                from tce.hooks import montage
                keep = await montage.select_spans(src, keep, duration, words=words)
            styled, style_failure = await _render_creatorz(
                upload_id, ws, attempt, src, plan, keep, size, out, lang,
                [w for w in words if w.get("start_s") is not None and w.get("end_s") is not None], report,
                late_ms=late_ms, hook=hook, fmt=fmt,
            )
        if styled is not None:
            # From here on this render's clock is the one it was cut on, for every reader.
            keep = styled.keep
            plan = {**plan, "keep": keep}
            cues = [{"start": a, "end": b, "lines": [text]} for a, b, text in styled.captions]
            srt_text = to_srt(cues)
            on_edit = wordbox.on_edit_timeline(
                spoken, keep, (plan.get("overrides") or {}).get("caption_anchors"), lang
            )
        top = None
        made: dict[str, Any] = {}
        if styled is None and not (silent_montage or plain_footage):
            if not audio_only and on_edit and wordbox.usable(on_edit, lang):
                await report(f"Drawing {len(on_edit)} caption words, each boxed while you say it")
                pages = wordbox.pages(on_edit, lang, gap_s=caption_gap_s(plan.get("overrides")))
                # Hundreds of images: drawn off the event loop so the API keeps answering.
                band = await asyncio.to_thread(
                    wordbox.render_band,
                    pages, size[0], size[1], band_dir, sum(e - s for s, e in keep), lang,
                )
            if top_text and not audio_only:
                top = await asyncio.to_thread(
                    wordbox.render_top_caption, top_text, size[0], size[1], band_dir / "top.png", lang
                )
                if top is None:
                    await report("The top line has letters the caption font cannot draw; left it off")
                else:
                    await report(f'Adding the top line: "{top_text}"')
            try:
                await media.render_edit(
                    src,
                    keep,
                    out,
                    on_status=report,
                    ass_text=None if band else to_ass(cues, *size),
                    srt_text=srt_text,
                    caption_band=band,
                    make_preview=not audio_only,
                    report=made,
                    **({"sound_delay_ms": late_ms} if late_ms else {}),
                    denoise=denoise,
                    top_caption=top,
                )
            finally:
                shutil.rmtree(band_dir, ignore_errors=True)
        srt = out.with_suffix(".srt")
        srt.write_text(srt_text, encoding="utf-8")
        out.with_suffix(".vtt").write_text(to_vtt(cues), encoding="utf-8")
        # 3-Oct, Jennifer's check: what this render's captions were drawn from, and what
        # the render did about loudness, kept beside the file. The check reads the
        # render's own data, never a plan that may have moved on since.
        delivered_ref = render_ref(frame_keep(keep), srt_text, attempt)
        artifact = out.stat()
        sidecar: dict[str, Any] = {
            "render_ref": delivered_ref,
            "generated_cut": {"release": TRIAL_RELEASE, "first": first_preview and mode == "cut" and not audio_only},
            "file_size": artifact.st_size,
            "file_mtime_ns": artifact.st_mtime_ns,
            "mode": mode,
            "keep": frame_keep(keep),
            "captions": qc.caption_data(on_edit, pages if band else None, cues),
            "caption_gap_s": caption_gap_s(plan.get("overrides")) if on_edit else None,
            "loudness": made.get("loudness"),
            "denoise": made.get("denoise"),
            "top_caption": top_text if top else None,
        }
        if silent_montage:
            sidecar["trend_format"] = {"id": "beat-montage", "name":fmt.name, "state":"applied", "bpm":120,
                                       "track":"original", "detail":"Cut to the original 120 BPM rhythm."}
        elif fmt is not None:
            sidecar["trend_format"] = (styled.cache.get("format_receipt") if styled else None) or {
                "id": fmt.id, "name": fmt.name, "state": "needs_input",
                "detail": style_failure or "Choose the Creatorz style and apply your video format.",
            }
        if styled is not None:
            sidecar["style"] = creatorz_reels.CREATORZ
            sidecar["checklist"] = styled.checklist
            if styled.backdrop:
                sidecar["backdrop"] = backdrop_config.summary(styled.backdrop)
            sidecar["captions"] = qc.caption_data(on_edit, None, cues)
        # Report only anchors that started a displayed cue in the finished renderer.
        displayed = sidecar["captions"].get("cues") or []
        sidecar["caption_anchors"] = [
            a for w in on_edit if (a := w.get("caption_anchor")) and any(
                abs(c["start"] - a["edit_s"]) <= 1 / 30 and
                wordbox.shown(str(c["text"]).split()[0]).casefold() == wordbox.shown(a["text"]).casefold()
                for c in displayed if str(c.get("text") or "").strip()
            )
        ]
        if late_ms:
            sidecar["sound_delay_ms"] = late_ms
        # T-27469 (Ziv, 3-Dec): the edit plays at 1.25x unless a note chose another speed.
        # The file above stays on the recording's clock for every reader; the copy that is
        # downloaded and posted is made at the speed, and the player plays at it.
        # Not a cut on the beat (its 120 BPM is the point) nor footage kept as it was shot.
        speed = (autoedit.speed_of(plan.get("overrides"))
                 if mode == "cut" and not audio_only and not (fmt and fmt.id == "beat-montage")
                 and not (hook and hook.id == "beat-the-clock") and not plain_footage else 1.0)
        try:
            await media.make_speed_copy(out, speed, report)
        except (RuntimeError, OSError) as exc:
            _log.warning("speed copy for %s failed: %s", upload_id, exc)
            await report(f"Edit ready at normal speed; the {speed:g}x copy failed ({str(exc)[:120]})")
            media.clear_speed_copies(out)
            speed = 1.0
        sidecar["speed"] = speed
        _write_render_sidecar(out, sidecar)
        async with session_factory()() as s:
            row = (await s.execute(select(RecordingUpload).where(
                RecordingUpload.id == upload_id, RecordingUpload.workspace_id == ws).with_for_update())).scalar_one()
            if not _owns(row, attempt):
                if studio_revision:
                    for path in (out,srt,out.with_suffix(".vtt"),media.preview_path(out),render_sidecar(out),creatorz_voice_path(out)):
                        path.unlink(missing_ok=True)
                    media.clear_speed_copies(out)
                return
            if styled is not None:
                row.edit_plan = {**dict(row.edit_plan or {}), "creatorz": styled.cache}
            # 7-Dec (Ziv: "I picked Creatorz but the edit rendered a Pill style"): the style this
            # file was actually made in, and why Creatorz was not, so the card lights the truth
            # and one tap on Creatorz makes it again instead of doing nothing.
            missed = wants_creatorz and styled is None and mode == "cut" and not audio_only
            row.edit_plan = {
                **dict(row.edit_plan or {}),
                "rendered_style": creatorz_reels.CREATORZ if styled is not None else creatorz_reels.PILL,
                "style_failure": ((style_failure or "the Creatorz render did not finish")[:300] if missed else None),
            }
            row.edited_path = str(out)
            row.captions_path = str(srt)
            row.status = "edited"
            # 30-Sep, talk to the editor: the keep that made THIS file, on its own frame
            # clock, and a short id for it. Only here: a plan that never renders must not
            # say it is the file he watches.
            row.rendered_keep = frame_keep(keep)
            row.render_ref = delivered_ref
            # T-27469: the speed this file plays at, for the player and the Library.
            row.edit_plan = {**dict(row.edit_plan or {}), "rendered_speed": speed}
            actual_opening = montage_opening or (styled.cache.get("studio_receipt") if styled is not None else None) or {}
            revisions = dict((row.edit_plan or {}).get("studio_revisions") or {})
            spoken_info = {}
            if spoken_packet:
                source_packet, source_length = spoken_packet
                raw_line = " ".join(str(w.get("text") or "") for w in words if not w.get("sound"))
                kept_line = publishing.spoken_text(words, row.rendered_keep, spoken if mode == "cut" else None) if not montage_opening else ""
                spoken_info = spoken_results.receipt(source_packet, raw_line, kept_line, source_length)
            revisions[delivered_ref] = {
                **({"spoken": spoken_info} if spoken_info else {}),
                **requested_opening, "render_ref": delivered_ref, "requested_hook_id":requested_opening.get("hook_id"),
                "rendered_at": _utcnow().isoformat(),
                # Comparisons require the same source take, kept frames, captions, speed, style and format.
                "body_signature": hashlib.sha256(json.dumps([
                    str(upload_id), frame_keep(keep), srt_text, speed, row.edit_plan["rendered_style"],
                    fmt.id if fmt else None,
                ], separators=(",", ":")).encode()).hexdigest(),
                "hook_id":actual_opening.get("id") if actual_opening.get("state")=="applied" else None,
                "state": actual_opening.get("state") or ("needs_input" if requested_opening.get("hook_id") else "none"),
                "reason": actual_opening.get("reason") or (style_failure or ""),
                **({"trend_format": sidecar["trend_format"]} if "trend_format" in sidecar else {}),
                "file":out.name if studio_revision else None,
            }
            revisions[delivered_ref]["edit_revision"] = edit_revision(row)
            if sidecar.get("backdrop") or "backdrop_delivery" in (row.edit_plan or {}):
                row.edit_plan = {**(row.edit_plan or {}), "backdrop_delivery": sidecar.get("backdrop")}
            if studio_revision or actual_opening.get("state") == "applied":
                row.edit_plan = {**(row.edit_plan or {}), "studio_opening":requested_opening, "studio_revisions":revisions}
            kept_s = sum(e - b for b, e in keep)
            what = (
                "Uncut captioned MP4 ready (nothing removed)"
                if mode == "uncut"
                else f"Captioned MP4 ready: {len(keep)} ranges"
            )
            pauses = (plan.get("stats") or {}).get("pauses") or {}
            row.status_detail = (
                f"{what}, {fmt_ts(kept_s)} long"
                + (f", longest pause {pauses['max_pause_s']:.2f} s" if pauses and mode != "uncut" else "")
                + (", word-box captions" if band else f", {len(cues)} captions burned in")
                + ", plus a subtitle track and SRT and VTT sidecars"
            )
            if silent_montage or plain_footage:
                row.status_detail = (f"Beat montage ready: {len(keep)} source clips on an original 120 BPM rhythm."
                                     if silent_montage else "Original footage edited without captions.")
                if hook:
                    row.status_detail += f" Opens with {hook.name}." if actual_opening.get("state")=="applied" else " " + (actual_opening.get("reason") or "The opening needs another input.")
            elif styled is not None:
                row.status_detail = styled.detail(fmt_ts(kept_s), top_text, denoise)
            elif hook and not wants_creatorz:
                row.status_detail = f"{hook.name} needs the Creatorz edit style. " + row.status_detail
            elif style_failure:
                row.status_detail = f"Creatorz style could not be made ({style_failure}), so this is the Pill version. {row.status_detail}"[:500]
            if studio_revision:
                ready, detail = studio_verdict(row)
                if not ready:
                    row.status_detail = "Draft. " + detail
            row.job_ids = _with_lease(row.job_ids, None)
            await s.commit()
    except media.StepUnavailableError as exc:
        await _set_status(upload_id, ws, "unavailable", str(exc), attempt)
    except Exception as exc:
        await _set_status(upload_id, ws, "failed", f"Render failed: {str(exc)[:400]}", attempt)


# 30-Sep, talk to the editor: while he is giving notes on a video, nothing else may
# swap the file under his player, or every second he pins would point somewhere else.
SITTING_REFUSAL = (
    "You are giving notes on this video right now. Make the new version from your notes, "
    "or close the notes and try again in two minutes."
)


async def _refuse_while_sitting(db: AsyncSession, ws: uuid.UUID, upload_id: uuid.UUID) -> None:
    if await library_service.active_sitting(db, ws, upload_id) is not None:
        raise HTTPException(status_code=409, detail=SITTING_REFUSAL)


# 1-Oct review: a typed request being carried out is editing the video too. It reads the
# words, waits on the subscription worker (up to 15 minutes), then rewrites them and
# renders: a sitting opened meanwhile would have the file change under its player.
# upload id -> {request id: what that request is doing now}, for the requests running
# in this process (like the render lock). A request parked until a restart (the worker
# was away) is not running; when it carries on it joins or waits for his notes instead.
_requests_running: dict[uuid.UUID, dict[uuid.UUID, str]] = {}


def request_busy_sentence(status: str) -> str:
    return f"An editing request you typed is being made right now ({status}). Give your notes once it is done."


def _request_running(upload_id: uuid.UUID, request_id: uuid.UUID, status: str) -> None:
    _requests_running.setdefault(upload_id, {})[request_id] = status


def _request_stopped(request_id: uuid.UUID) -> None:
    for upload_id, running in list(_requests_running.items()):
        running.pop(request_id, None)
        if not running:
            _requests_running.pop(upload_id, None)


def upload_busy(row: RecordingUpload) -> str | None:
    """What is editing this video right now, in his words; None when nothing is."""
    if row.status in BUSY_STATUSES or AUTO_MARK in (row.job_ids or []) or _render_lock(row.id).locked():
        return row.status_detail or "This video is being edited right now."
    if row.status == QC_STATUS:  # 3-Oct: her check may still re-render it once
        return row.status_detail or "Jennifer is checking this edit right now."
    running = _requests_running.get(row.id)
    if running:
        return request_busy_sentence(list(running.values())[-1])
    return None


async def word_marks_for(
    src: str | Path | None, words: list[dict[str, Any]], keep: list[list[float]]
) -> dict[int, str]:
    """What the editor cannot hear for itself, word by word (autoedit.word_marks), from
    the recording's levels (read once per file, then cached beside it)."""
    activity = await _speech_activity(src) if src and Path(src).exists() else None
    if activity is None:
        return {}
    return autoedit.word_marks(words, keep, activity.levels, activity.low_db, hiss=await _levels(src, hiss=True))


class RenderRequest(BaseModel):
    expected_revision: str | None = None
    # The editor must explicitly accept a plan the meaning check blocked
    override_meaning_check: bool = False
    # "uncut" keeps the whole recording and only adds captions; it never needs an override
    mode: Literal["cut", "uncut"] = "cut"


@router.post("/uploads/{upload_id}/auto-edit", status_code=202)
async def auto_edit_again(
    upload_id: uuid.UUID,
    body: RenderRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """Edit a recording again the way a finished session is edited: the editor's
    review, the tight cut, the captions. The transcript and his editing requests
    stay; the review is reused only while the words and the editor's brief are
    unchanged."""
    await reconcile_interrupted_uploads(db, ws)
    row = await _checked_upload(db, ws, upload_id, body.expected_revision if body else None)
    if row.status in BUSY_STATUSES or AUTO_MARK in (row.job_ids or []) or _render_lock(row.id).locked():
        return upload_json(row)
    await _refuse_while_sitting(db, ws, row.id)
    if not row.storage_path or not Path(row.storage_path).exists():
        raise HTTPException(status_code=409, detail="The recording is not on this server")
    plan = dict(row.edit_plan or {})
    if plan.pop("review", None) is not None:
        row.edit_plan = plan
    # 4-Oct (C4.1): "Edit this now" on a recording archived without an edit. It leaves
    # Archived, so the card he is waiting on sits in Still to do with its steps.
    first_edit = not row.edited_path
    was_archived = row.archived_at is not None
    row.archived_at = None
    # 4-Oct review: the edit counts as running from his tap, not from when its task first
    # runs. A second tap finds it busy (one edit, not two), and a restart in between
    # resumes it (resume_auto_work) instead of leaving the card on "Editing it now".
    row.job_ids = [j for j in row.job_ids or [] if j != AUTO_MARK] + [AUTO_MARK]
    # A live status straight away, so the Library keeps refreshing the card.
    row.status = "proofreading"
    if first_edit:
        row.status_detail = (
            ("Taken out of Archived. " if was_archived else "")
            + "Editing it now: "
            + ("transcribing first, then " if not row.transcript else "")
            + "Jennifer's review, the cut and the captions"
        )
    else:
        row.status_detail = "Editing it again: Jennifer's review, then the cut and the captions"
    await db.commit()
    await db.refresh(row)
    _spawn(auto_edit(row.id, ws))
    return upload_json(row)


@router.post("/uploads/{upload_id}/render", status_code=202)
async def render_upload(
    upload_id: uuid.UUID,
    body: RenderRequest | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    await reconcile_interrupted_uploads(db, ws)
    body = body or RenderRequest()
    row = await _checked_upload(db, ws, upload_id, body.expected_revision)
    if not (row.edit_plan or {}).get("keep"):
        from tce.hooks import edit_open, format_edit, montage
        fmt = format_edit.format_on(ws, row.candidate_id, row.packet_id)
        hook = edit_open.for_upload(ws, row)
        if body.mode == "cut" and not row.transcript and row.duration_s and (
            (fmt and fmt.id == "beat-montage") or (not fmt and hook and hook.id in edit_open.SPEECH_OPTIONAL)
        ):
            if fmt:
                try:
                    montage.spans([], row.duration_s)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from None
            keep = [[0.0, row.duration_s]]
            row.edit_plan = {**(row.edit_plan or {}), "keep":keep, "words":[], "meaning_check":{"status":"ok","issues":[]}}
        else:
            raise HTTPException(status_code=409, detail="Plan the edit before rendering")
    await _refuse_while_sitting(db, ws, row.id)
    if (
        body.mode == "cut"
        and row.edit_plan.get("meaning_check", {}).get("status") == "blocked"
        and not body.override_meaning_check
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "The meaning check blocked this plan. Review the issues before rendering, "
                "or render uncut with captions."
            ),
        )
    if row.status in BUSY_STATUSES:
        return upload_json(row)
    if not Path(row.storage_path).exists():
        raise HTTPException(
            status_code=409, detail="The original upload is missing from storage; upload it again"
        )
    if not media.ffmpeg_path():
        row.status = "unavailable"
        row.status_detail = "Render unavailable: ffmpeg is not installed on this server"
        await db.commit()
        await db.refresh(row)
        return upload_json(row)
    detail = (
        "Queued: captioning the whole recording with ffmpeg (nothing removed)"
        if body.mode == "uncut"
        else f"Queued: cutting {len(row.edit_plan.get('keep') or [])} ranges with ffmpeg"
    )
    attempt = _claim(row, "rendering", detail)
    try:
        await db.commit()
    except BaseException:
        _active_attempts.discard(attempt)
        raise
    await db.refresh(row)
    # 3-Oct: a render he starts by hand is checked too; Jennifer measures and says,
    # and changes nothing about a render he chose himself.
    _spawn(_render_then_check(row.id, ws, attempt, body.mode))
    return upload_json(row)


class StyleChoice(BaseModel):
    style: Literal["pill", "creatorz"]


@router.post("/uploads/{upload_id}/style", status_code=202)
async def choose_style(
    upload_id: uuid.UUID,
    body: StyleChoice,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """10-Nov: Pill or Creatorz for this one video. Saved with the edit's other choices, so
    his later notes and Jennifer's fixes keep it, then rendered like any render he starts."""
    if not creatorz_reels.enabled_for(ws):
        raise HTTPException(status_code=404, detail="Styles are not switched on for this workspace")
    await reconcile_interrupted_uploads(db, ws)
    row = await _upload(db, ws, upload_id)
    if not row.edit_plan or not row.edited_path:
        raise HTTPException(status_code=409, detail="This video has no edit to restyle yet")
    await _refuse_while_sitting(db, ws, row.id)
    if row.edit_plan.get("meaning_check", {}).get("status") == "blocked":
        raise HTTPException(status_code=409, detail="The meaning check is holding this edit. Settle that first.")
    # 11-Nov: Creatorz again after a picture changed makes a new version that uses them.
    # 7-Dec: and Creatorz again when the last render could not make it and handed him Pill.
    same = (creatorz_reels.style_of(row.edit_plan) == body.style
            and creatorz_reels.rendered_style(row.edit_plan) == body.style
            and not creatorz_reels.pictures_changed(row.edit_plan))
    if upload_busy(row) or same:
        return upload_json(row)
    if not row.storage_path or not Path(row.storage_path).exists():
        raise HTTPException(status_code=409, detail="The original upload is missing from storage; upload it again")
    plan = dict(row.edit_plan)
    overrides = dict(plan.get("overrides") or {})
    test = None
    if body.style == creatorz_reels.CREATORZ:
        overrides["style"] = body.style
        # 19-Nov: the live test of new backgrounds. A new video turned to Creatorz takes the
        # next place in it; on a "new places" place this same render already has them.
        test = backdrop_config.join_trial(ws, row.id, row.created_at)
        if not test and backdrop_config.automatic(ws, row.id, plan):
            overrides[backdrop_config.KEY] = backdrop_config.LOCAL
        if test and test.get("joined") and test["arm"] == backdrop_trial.NEW:
            overrides[backdrop_config.KEY] = backdrop_config.ON
    else:
        overrides.pop("style", None)
    plan["overrides"] = overrides
    row.edit_plan = plan
    attempt = _claim(
        row, "rendering",
        ("Queued: making the Creatorz version" + backdrop_trial.said(test))[:500]
        if body.style == creatorz_reels.CREATORZ else "Queued: making the Pill version",
    )
    try:
        await db.commit()
    except BaseException:
        _active_attempts.discard(attempt)
        raise
    await db.refresh(row)
    _spawn(_render_then_check(row.id, ws, attempt, "cut"))
    return upload_json(row)


class BackdropChoice(BaseModel):
    on: bool


@router.post("/uploads/{upload_id}/backdrop", status_code=202)
async def choose_backdrop(
    upload_id: uuid.UUID,
    body: BackdropChoice,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """18-Nov: new backgrounds for this one video, on or off. A paid video model redraws every
    other scene, so it is never on unless he switched it on here; saved with the edit's other
    choices like its style, then rendered like any render he starts."""
    if not creatorz_reels.enabled_for(ws) or not backdrop_config.offered(ws):
        raise HTTPException(status_code=404, detail="New backgrounds are not switched on for this workspace")
    await reconcile_interrupted_uploads(db, ws)
    row = await _upload(db, ws, upload_id)
    if not row.edit_plan or not row.edited_path:
        raise HTTPException(status_code=409, detail="This video has no edit yet")
    await _refuse_while_sitting(db, ws, row.id)
    if row.edit_plan.get("meaning_check", {}).get("status") == "blocked":
        raise HTTPException(status_code=409, detail="The meaning check is holding this edit. Settle that first.")
    use_local = bool(backdrop_config.local.plates(backdrop_config.looks_dir(ws)))
    if creatorz_reels.style_of(row.edit_plan) != creatorz_reels.CREATORZ and not use_local:
        raise HTTPException(status_code=409, detail="New backgrounds are made in the Creatorz style. Choose Creatorz first.")
    if upload_busy(row) or backdrop_config.wanted(row.edit_plan) == body.on:
        return upload_json(row)
    if not row.storage_path or not Path(row.storage_path).exists():
        raise HTTPException(status_code=409, detail="The original upload is missing from storage; upload it again")
    plan = dict(row.edit_plan)
    overrides = dict(plan.get("overrides") or {})
    if body.on:
        if use_local:
            overrides["style"] = creatorz_reels.CREATORZ
        overrides[backdrop_config.KEY] = backdrop_config.LOCAL if use_local else backdrop_config.ON
    elif use_local:
        overrides[backdrop_config.KEY] = backdrop_config.OFF
    else:
        overrides.pop(backdrop_config.KEY, None)
    plan["overrides"] = overrides
    row.edit_plan = plan
    attempt = _claim(
        row, "rendering",
        "Queued: making the Creatorz version with new backgrounds" if body.on
        else "Queued: making the Creatorz version with the real backgrounds",
    )
    try:
        await db.commit()
    except BaseException:
        _active_attempts.discard(attempt)
        raise
    await db.refresh(row)
    _spawn(_render_then_check(row.id, ws, attempt, "cut"))
    return upload_json(row)


# ---------------------------------------------------------------- pictures (11-Nov)
# Ziv, 11-Nov: "pictures". Real pictures or screenshots attached to a video, each with a
# short note saying what it shows; the Creatorz writer cuts away to one when he talks about
# that thing. The files sit next to the recording, the list in the edit's overrides, so his
# notes and Jennifer's fixes keep them. Adding or removing one never starts a render.
PICTURE_TYPES = {"image/png", "image/jpeg", "image/webp"}
PICTURE_MAX_BYTES = 15 * 1024 * 1024
# Review, 11-Nov: a phone or camera JPEG with an MPF segment (more than one frame) is "MPO" to Pillow.
_PICTURE_FORMATS = {"image/png": {"PNG"}, "image/jpeg": {"JPEG", "MPO"}, "image/webp": {"WEBP"}}
_PICTURE_SUFFIXES = {"image/png": (".png",), "image/jpeg": (".jpg", ".jpeg"), "image/webp": (".webp",)}
_PICTURE_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_PICTURE_SAVE_AS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
PICTURE_NOTE_MAX = 120
# Review, 11-Nov: a small file can still hold a huge picture the engine decodes in full.
PICTURE_MAX_PIXELS = 40_000_000


class PictureTooLarge(ValueError):
    """More pixels than PICTURE_MAX_PIXELS."""


def picture_size(data: bytes, ctype: str) -> tuple[int, int]:
    """The picture's width and height, read from its own bytes. ValueError when the bytes are
    not the kind of picture the upload says they are, or do not decode in full."""
    return _read_picture(data, ctype)[:2]


def _read_picture(data: bytes, ctype: str) -> tuple[int, int, bytes]:
    """Width, height and the bytes to store: the upload itself, or (review, 11-Nov) the picture
    turned upright when its EXIF says it was taken sideways, since the engine never turns it."""
    import warnings

    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as img:
                fmt, size = img.format, img.size
                if size[0] * size[1] > PICTURE_MAX_PIXELS:
                    raise PictureTooLarge(f"{size[0]}x{size[1]}")
                img.verify()
            # verify() does not decode the pixels: a cut-off JPEG passes it and stops the engine later
            with Image.open(io.BytesIO(data)) as img:
                img.load()
                orientation = img.getexif().get(0x0112, 1)
                upright = ImageOps.exif_transpose(img) if orientation not in (None, 1) else None
                if upright is not None:
                    out = io.BytesIO()
                    save_as = _PICTURE_SAVE_AS.get(ctype, "PNG")
                    if save_as == "JPEG" and upright.mode not in ("RGB", "L"):
                        upright = upright.convert("RGB")
                    upright.save(out, save_as, **({"quality": 95} if save_as in ("JPEG", "WEBP") else {}))
                    size, data = upright.size, out.getvalue()
    except PictureTooLarge:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError, OSError,
            SyntaxError, ValueError) as exc:
        raise ValueError("not a picture") from exc
    if fmt not in _PICTURE_FORMATS.get(ctype, set()):
        raise ValueError(f"a {fmt} file sent as {ctype}")
    return int(size[0]), int(size[1]), data


async def _picture_row(
    db: AsyncSession, ws: uuid.UUID, upload_id: uuid.UUID, *, changing: bool
) -> RecordingUpload:
    if not creatorz_reels.enabled_for(ws):
        raise HTTPException(status_code=404, detail="Pictures are not switched on for this workspace")
    if changing:
        await reconcile_interrupted_uploads(db, ws)
    row = await _upload(db, ws, upload_id)
    if changing:
        from tce.api.private_access import studio_pilot
        studio_workspace = studio_pilot(ws) or str(ws) == str(settings.editor_default_workspace_id)
        if not row.storage_path or (not row.edit_plan and not studio_workspace):
            raise HTTPException(status_code=409, detail="This video has no edit to add pictures to yet")
        await _refuse_while_sitting(db, ws, row.id)
        busy = upload_busy(row)
        if busy:
            raise HTTPException(status_code=409, detail=busy)
    return row


_picture_locks: dict[uuid.UUID, asyncio.Lock] = {}


def _picture_lock(upload_id: uuid.UUID) -> asyncio.Lock:
    """One change to a video's pictures at a time in this process. Not the render lock: holding
    that would make the video look busy to everything else."""
    lock = _picture_locks.get(upload_id)
    if lock is None:
        lock = _picture_locks[upload_id] = asyncio.Lock()
    return lock


def _set_pictures(row: RecordingUpload, pictures: list[dict[str, Any]]) -> None:
    plan = dict(row.edit_plan or {})
    overrides = dict(plan.get("overrides") or {})
    if pictures:
        overrides["pictures"] = pictures
    else:
        overrides.pop("pictures", None)
    plan["overrides"] = overrides
    row.edit_plan = plan


def _picture(row: RecordingUpload, picture_id: str) -> dict[str, Any]:
    hit = next((p for p in creatorz_reels.pictures_of(row.edit_plan) if p["id"] == picture_id), None)
    if hit is None or not row.storage_path:
        raise HTTPException(status_code=404, detail="This video has no such picture")
    return hit


def _picture_path(row: RecordingUpload, picture: dict[str, Any]) -> Path:
    return creatorz_reels.pictures_dir(row.storage_path) / Path(str(picture["file"])).name


@router.post("/uploads/{upload_id}/pictures", status_code=201)
async def add_picture(
    upload_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    note: str = Form(...),
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """One picture for the Creatorz writer, with a line saying what it shows."""
    row = await _picture_row(db, ws, upload_id, changing=True)
    note = " ".join(note.split())
    if not 1 <= len(note) <= PICTURE_NOTE_MAX:
        raise HTTPException(
            status_code=422, detail=f"Say what the picture shows in one short line, up to {PICTURE_NOTE_MAX} characters"
        )
    pictures = creatorz_reels.pictures_of(row.edit_plan)
    if len(pictures) >= creatorz_reels.MAX_PICTURES:
        raise HTTPException(
            status_code=409, detail=f"A video holds at most {creatorz_reels.MAX_PICTURES} pictures. Remove one first."
        )
    ctype = (file.content_type or "").split(";")[0].strip().lower()
    if ctype not in PICTURE_TYPES:
        raise HTTPException(status_code=415, detail="Add a PNG, JPEG or WebP picture")
    too_big = f"The picture is larger than the {PICTURE_MAX_BYTES // (1024 * 1024)} MB limit"
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > PICTURE_MAX_BYTES + 1_000_000:
        raise HTTPException(status_code=413, detail=too_big)
    data = bytearray()
    while chunk := await file.read(_CHUNK):
        data += chunk
        if len(data) > PICTURE_MAX_BYTES:
            raise HTTPException(status_code=413, detail=too_big)
    if not data:
        raise HTTPException(status_code=400, detail="This picture file is empty")
    try:
        w, h, stored = await asyncio.to_thread(_read_picture, bytes(data), ctype)
    except PictureTooLarge as exc:
        raise HTTPException(
            status_code=413, detail=f"The picture has too many pixels (over {PICTURE_MAX_PIXELS // 1_000_000} million)"
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="This file is not a real PNG, JPEG or WebP picture") from exc
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in _PICTURE_SUFFIXES[ctype]:
        suffix = _PICTURE_SUFFIXES[ctype][0]
    # Review, 11-Nov: one change to a video's pictures at a time (a double tap read the same list twice).
    async with _picture_lock(row.id):
        await db.refresh(row)
        busy = upload_busy(row)
        if busy:
            raise HTTPException(status_code=409, detail=busy)
        pictures = creatorz_reels.pictures_of(row.edit_plan)
        if len(pictures) >= creatorz_reels.MAX_PICTURES:
            raise HTTPException(
                status_code=409, detail=f"A video holds at most {creatorz_reels.MAX_PICTURES} pictures. Remove one first."
            )
        numbers = [int(m.group(1)) for p in pictures if (m := _re.fullmatch(r"p(\d+)", str(p["id"])))]
        pid = f"p{max(numbers, default=0) + 1}"
        folder = creatorz_reels.pictures_dir(row.storage_path)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{pid}{suffix}"
        tmp = folder / f".{name}.part"
        try:
            tmp.write_bytes(stored)
            os.replace(tmp, folder / name)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        _set_pictures(row, [*pictures, {"id": pid, "file": name, "note": note, "w": w, "h": h}])
        await db.commit()
    await db.refresh(row)
    return upload_json(row)


@router.delete("/uploads/{upload_id}/pictures/{picture_id}")
async def remove_picture(
    upload_id: uuid.UUID,
    picture_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    row = await _picture_row(db, ws, upload_id, changing=True)
    async with _picture_lock(row.id):
        await db.refresh(row)
        busy = upload_busy(row)
        if busy:
            raise HTTPException(status_code=409, detail=busy)
        hit = _picture(row, picture_id)
        _picture_path(row, hit).unlink(missing_ok=True)
        _set_pictures(row, [p for p in creatorz_reels.pictures_of(row.edit_plan) if p["id"] != picture_id])
        await db.commit()
    await db.refresh(row)
    return upload_json(row)


@router.get("/uploads/{upload_id}/pictures/{picture_id}")
async def get_picture(
    upload_id: uuid.UUID,
    picture_id: str,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    row = await _picture_row(db, ws, upload_id, changing=False)
    path = _picture_path(row, _picture(row, picture_id))
    if not path.is_file():
        raise HTTPException(status_code=404, detail="This picture's file is missing")
    # no-cache: an id can come back for a new picture after the last one was removed
    return FileResponse(
        path, media_type=_PICTURE_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, no-cache"},
    )

class MeaningHoldChoice(BaseModel):
    choice: Literal["keep_mine", "use_script"]


def _without_span(keep: list[list[float]], start: float, end: float) -> list[list[float]]:
    """The keep ranges with [start, end] taken out."""
    out: list[list[float]] = []
    for s, e in keep:
        if e <= start or s >= end:
            out.append([s, e])
            continue
        if start - s >= 0.05:
            out.append([s, round(start, 3)])
        if e - end >= 0.05:
            out.append([round(end, 3), e])
    return out


@router.post("/uploads/{upload_id}/meaning-hold", status_code=202)
async def settle_meaning_hold(
    upload_id: uuid.UUID,
    body: MeaningHoldChoice,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """He answers a cut the meaning check blocked (T-13809). `keep_mine`: what he said
    stays, and the plan renders as planned. `use_script`: the take that differs from the
    script is cut out, the rest renders. Either way the plan records his answer, and it
    renders exactly like a render he started by hand."""
    await reconcile_interrupted_uploads(db, ws)
    row = await _upload(db, ws, upload_id)
    hold = library_service.meaning_hold(row)
    if hold is None:
        raise HTTPException(status_code=409, detail="This video is not waiting on a meaning check")
    await _refuse_while_sitting(db, ws, row.id)
    plan = dict(row.edit_plan or {})
    check = dict(plan.get("meaning_check") or {})
    issues = [i for i in check.get("issues") or [] if isinstance(i, dict)]
    if body.choice == "use_script":
        differ = [i for i in issues if i.get("kind") == "negation_differs_from_script"]
        if not differ:
            raise HTTPException(status_code=409, detail="There is no script line to use for this hold")
        units = {int(u["index"]): u for u in plan.get("units") or [] if "index" in u}
        keep = [list(r) for r in plan.get("keep") or []]
        dropped = list(plan.get("dropped") or [])
        for issue in differ:
            unit = units.get(int(issue.get("kept_index", -1)))
            if unit is None:
                raise HTTPException(status_code=409, detail="That line is not in the plan any more")
            # The keep ranges carry a breath of padding around each take: cut it with the take.
            keep = _without_span(keep, float(unit["start"]) - 0.1, float(unit["end"]) + 0.1)
            unit["kept"] = False
            unit["reason"] = "script_line"
            dropped.append(
                {"start": unit["start"], "end": unit["end"], "text": unit.get("text", ""), "reason": "script_line"}
            )
        dropped.sort(key=lambda d: d["start"])
        plan["keep"] = keep
        plan["dropped"] = dropped
        plan["units"] = list(units.values())
        remaining = [i for i in issues if i not in differ]
    else:
        remaining = []
    plan["meaning_check"] = {
        **check,
        "status": "blocked" if remaining else "ok",
        "issues": remaining,
        "settled": {"choice": body.choice, "at": _utcnow().isoformat(), "issues": issues},
    }
    row.edit_plan = plan
    await db.commit()
    await db.refresh(row)
    if remaining:
        row.status_detail = f"Needs review: {library_service.issue_sentence(remaining[0])}"[:500]
        await db.commit()
        await db.refresh(row)
        return upload_json(row)
    return await render_upload(upload_id, RenderRequest(), ws, db)


STREAM_PART_BYTES = 32 * 1024 * 1024


def serve_video(
    request: Request, path: Path, media_type: str, filename: str, *, download: bool
) -> Response:
    """A video to PLAY by default, or to save with ?download=1.

    Every Watch button used to download the file, because FileResponse with a
    filename says "attachment" ("when I click watch it - it downloads the
    video", 23-Sep). And the server's Starlette (0.38) answers no Range
    requests, so an in-page player could not seek. This answers both: inline or
    attachment by choice, and byte ranges for scrubbing.

    28-Sep: "after watching it on my app for a minute and 4 sec it got stuck". His
    phone's first request ran as one open-ended response that ended after 61.9 MB, the
    first 63 s of a 7.8 Mbps file, on a line slower than the file. The Library now
    plays a 1.5 Mbps copy; a player gets at most STREAM_PART_BYTES per answer, so a
    raw recording or a full edit (100-250 MB) comes in parts it can re-ask for. Small
    parts cost a stall at every boundary on a thin line (4 MiB: 7.2 s stalled in 90 s
    at 2.5 Mbps, one stream: 1.1 s), so the part is large enough that the phone copy
    streams whole. A download (?download=1) is unchanged.
    """
    size = path.stat().st_size
    # No quotes or line breaks in a header value.
    safe_name = "".join(ch for ch in filename if ch not in '"\r\n')
    disposition = f'{"attachment" if download else "inline"}; filename="{safe_name}"'
    headers = {"Accept-Ranges": "bytes", "Content-Disposition": disposition}
    spec = request.headers.get("range", "")
    if not spec.startswith("bytes="):
        return FileResponse(path, media_type=media_type, headers=headers)
    first = spec[len("bytes="):].split(",")[0].strip()
    start_text, _, end_text = first.partition("-")
    try:
        if start_text == "":
            start = max(0, size - int(end_text))
            end = size - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
    except ValueError:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    end = min(end, size - 1)
    if start > end or start >= size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    if not download:
        end = min(end, start + STREAM_PART_BYTES - 1)

    def body(start: int = start, end: int = end):
        with path.open("rb") as handle:
            handle.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = handle.read(min(1 << 20, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    headers.update({"Content-Range": f"bytes {start}-{end}/{size}", "Content-Length": str(end - start + 1)})
    return StreamingResponse(body(), status_code=206, media_type=media_type, headers=headers)


@router.get("/uploads/{upload_id}/video")
async def recorded_file(
    upload_id: uuid.UUID,
    request: Request,
    download: bool = False,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """The recording itself, as it came off the phone.

    An edited cut only exists after a render, so without this there was no way to
    watch back a video that had just been recorded.
    """
    row = await _upload(db, ws, upload_id)
    path = Path(row.storage_path) if row.storage_path else None
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="The video file is not on this server")
    return serve_video(
        request, path, _video_media_type(path), row.original_filename or path.name, download=download
    )


def _video_media_type(path: Path) -> str:
    return {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
        ".m4v": "video/mp4",
    }.get(path.suffix.lower(), "application/octet-stream")


@router.get("/uploads/{upload_id}/edited")
async def edited_file(
    upload_id: uuid.UUID,
    request: Request,
    download: bool = False,
    preview: bool = False,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """The edit. ?preview=1 is the light 720p copy the Library plays on his phone
    (about 1.5 Mbps instead of 5-6); the full edit is what gets downloaded and
    posted. An edit rendered before the preview existed plays in full."""
    row = await _upload(db, ws, upload_id)
    review_ref = request.query_params.get("review_ref") or request.query_params.get("v")
    if review_ref and review_ref != row.render_ref:
        raise HTTPException(status_code=409, detail="A newer edit replaced this review clip. Open the latest edit.")
    if not row.edited_path or not Path(row.edited_path).exists():
        raise HTTPException(status_code=404, detail="No edited file yet")
    edited = Path(row.edited_path)
    revision = request.query_params.get("opening_ref")
    if revision and revision != row.render_ref:
        saved = ((row.edit_plan or {}).get("studio_revisions") or {}).get(revision) or {}
        name = saved.get("file")
        if not name or Path(name).name != name:
            raise HTTPException(404, detail="This opening version has no saved video.")
        edited = Path(row.storage_path).parent / name
        if not edited.is_file() or _read_render_sidecar(edited).get("render_ref") != revision:
            raise HTTPException(404, detail="This opening version is unavailable.")
    light = media.preview_path(edited)
    if download and ((row.edit_plan or {}).get("studio_revisions") or (row.edit_plan or {}).get("studio_opening")):
        ready, reason = studio_verdict(row, revision)
        if not ready:
            raise HTTPException(409, reason)
    if download:
        # T-27469: what is saved is the edit at its speed (1.25x unless a note chose
        # another); the player plays the edit itself at that speed.
        fast = media.speed_path(edited, _read_render_sidecar(edited).get("speed"))
        if fast != edited and fast.is_file() and fast.stat().st_mtime >= edited.stat().st_mtime:
            return serve_video(request, fast, "video/mp4", fast.name, download=True)
    if preview and not download and light.exists() and light.stat().st_mtime >= edited.stat().st_mtime:
        edited = light
    return serve_video(request, edited, "video/mp4", edited.name, download=download)


# ---------------------------------------------------------------------------
# Publication receipts


class PublicationCreate(BaseModel):
    platform: str
    external_post_id: str = Field(min_length=1, max_length=300)
    url: str | None = Field(default=None, max_length=1000)
    published_at: datetime | None = None
    final_text: str | None = None
    packet_id: uuid.UUID | None = None
    outcome: dict[str, Any] | None = None


class Outcome(BaseModel):
    qualified_conversations: int | None = Field(default=None, ge=0)
    strategy_sessions_booked: int | None = Field(default=None, ge=0)
    mentions: list[str] | None = None
    notes: str | None = None


class PublicationPatch(BaseModel):
    outcome: Outcome


@router.post("/candidates/{candidate_id}/publications", status_code=201)
async def create_publication(
    candidate_id: uuid.UUID,
    body: PublicationCreate,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """Record a publication a human already made. This never publishes anything."""
    candidate = await _candidate(db, ws, candidate_id)
    platform = body.platform.strip().lower()
    if platform not in PLATFORMS:
        raise HTTPException(
            status_code=422, detail=f"platform must be one of {', '.join(PLATFORMS)}"
        )
    if body.packet_id is not None:
        # A receipt cites the packet the post came from; another candidate's (or another
        # workspace's) packet would attribute the publication to work that never fed it.
        packet = await _packet(db, ws, body.packet_id)
        if packet.candidate_id != candidate.id:
            raise HTTPException(status_code=422, detail="packet_id belongs to a different idea")
    ext_id = body.external_post_id.strip()
    existing = (
        await db.execute(
            select(PublicationReceipt).where(
                PublicationReceipt.workspace_id == ws,
                PublicationReceipt.platform == platform,
                PublicationReceipt.external_post_id == ext_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return JSONResponse(
            status_code=200, content={"duplicate": True, "publication": publication_json(existing)}
        )
    outcome = (
        Outcome(**(body.outcome or {})).model_dump(exclude_none=True) if body.outcome else None
    )
    published_at = body.published_at
    if published_at is not None and published_at.tzinfo is not None:
        published_at = published_at.astimezone(UTC).replace(tzinfo=None)
    row = PublicationReceipt(
        workspace_id=ws,
        candidate_id=candidate.id,
        packet_id=body.packet_id,
        platform=platform,
        external_post_id=ext_id,
        url=body.url,
        published_at=published_at,
        final_text=body.final_text,
        outcome=outcome,
        recorded_by="editor",
    )
    db.add(row)
    candidate.status = "published"
    await db.commit()
    await db.refresh(row)
    return {"duplicate": False, "publication": publication_json(row)}


@router.get("/candidates/{candidate_id}/publications")
async def list_publications(
    candidate_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    await _candidate(db, ws, candidate_id)
    rows = (
        (
            await db.execute(
                select(PublicationReceipt)
                .where(
                    PublicationReceipt.workspace_id == ws,
                    PublicationReceipt.candidate_id == candidate_id,
                )
                .order_by(PublicationReceipt.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {"publications": [publication_json(r) for r in rows]}


@router.patch("/publications/{publication_id}")
async def patch_publication(
    publication_id: uuid.UUID,
    body: PublicationPatch,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(PublicationReceipt).where(
                PublicationReceipt.id == publication_id, PublicationReceipt.workspace_id == ws
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Publication not found")
    merged = dict(row.outcome or {})
    merged.update(body.outcome.model_dump(exclude_none=True))
    merged["updated_at"] = _utcnow().isoformat() + "Z"
    row.outcome = merged
    await db.commit()
    await db.refresh(row)
    return publication_json(row)


# ---------------------------------------------------------------------------
# Mobile recording sessions. Source chunks are append-only and never published.


@router.get("/recording-queue")
async def recording_queue(
    candidate: uuid.UUID | None = None,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
    editor_key: Annotated[str | None, Header(alias="X-TCE-Editor-Key")] = None,
) -> dict[str, Any]:
    """The ideas Today counts as ready, and only those.

    This used to list every selected or recorded idea that ever got a script,
    from any week: Today said "1 script ready" and the studio showed 3 (an old
    week's idea, a technical test and one already recorded) while missing the
    one Today meant. One source now: this week's lineup, primary slots, in the
    lineup's order, script ready. The same rows `today.build` counts.

    Read through `current_lineup`, like Today (28-Sep): on the Monday a week
    turns over it brings last week's unrecorded topics in, so the studio does
    not open empty while he has scripts waiting. `get_db` commits that copy.
    A topic he has filmed stays in the week but not here: the studio is for
    what he has still to film.

    A topic he names (`?candidate=`: "Record it again" in the Library, "Start
    recording" in the topic room) is in the list as well when its script is
    ready, filmed or not, in this week or not. The studio can only open what its
    list holds, so without it those buttons answered "That script is not ready
    to record yet" for every topic he had filmed (28-Sep review). A named topic
    whose script is not ready is left out, and then that answer is true.
    """
    from tce.editorial import lineup as lineup_service

    lineup = await lineup_service.current_lineup(db, ws)
    week = await lineup_service.lineup_to_json(db, ws, lineup)
    named = str(candidate) if candidate is not None else None
    wanted = [
        (uuid.UUID(r["candidate_id"]), uuid.UUID(r["packet_id"]))
        for r in week.get("primary") or []
        if r.get("script_state") == "ready"
        and r.get("packet_id")
        # 11-Dec (T-28457): one recorded whose video is still coming from his phone is
        # left out like a filmed one. Listed last it still read as "record this again".
        and (not (r.get("filmed") or r.get("on_the_way")) or r["candidate_id"] == named)
    ]
    if candidate is not None and candidate not in {cid for cid, _ in wanted}:
        packet = await lineup_service.ready_script(db, ws, candidate)
        if packet is not None:
            wanted.append((candidate, packet.id))
    # Only when he names it: marked, and last.
    arriving = await lineup_service.on_the_way_candidate_ids(db, ws, [cid for cid, _ in wanted])
    wanted.sort(key=lambda pair: pair[0] in arriving)
    rows = []
    for candidate_id, packet_id in wanted:
        candidate = await db.get(TopicCandidate, candidate_id)
        packet = await db.get(RecordingPacket, packet_id)
        if candidate is not None and packet is not None and candidate.workspace_id == ws:
            rows.append((candidate, packet))
    ideas: list[dict[str, Any]] = []
    # T-25711: the visual hook picked for each video in the hook library, so the
    # studio coaches it without a second request. A workspace with no library has none.
    from tce.hooks import format_library, hook_number, owner_proofs
    from tce.hooks import library as hook_library

    hook_week = lineup_service.week_start_for(None).date().isoformat()
    owner_view = owner_proofs.allowed(ws, scoped_editor_workspace(editor_key))
    pickable = {v["candidate_id"] for v in hook_library.week_videos(week)}
    for candidate, packet in rows:
        active = (
            await db.execute(
                select(RecordingSession)
                .where(
                    RecordingSession.workspace_id == ws,
                    RecordingSession.candidate_id == candidate.id,
                    RecordingSession.packet_id == packet.id,
                    RecordingSession.status.notin_(("uploaded", "failed")),
                )
                .order_by(RecordingSession.retake_index.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        visual_hooks = hook_library.for_video(ws, hook_week, str(candidate.id))
        for hook in visual_hooks:
            hook["preview_url"] = f"hooks/{hook['id']}/preview"
        # 1-Dec (QC call): the number taken from this script (he can change it) and a short
        # menu of other hooks to swap to before he presses record.
        hook_number.attach(visual_hooks, packet)
        if owner_view:
            await owner_proofs.attach(ws, visual_hooks)
        trend_formats = format_library.for_video(ws, hook_week, str(candidate.id), packet.id, packet.script_phrases)
        # T-28433: with no visual hook on it, TCE recommends one before he records,
        # unless a trend format opens it or he said no visual hook. Only a video the
        # hook pick can reach (this week's, not filmed) gets the offer.
        visual_offer = None
        if not visual_hooks and str(candidate.id) in pickable:
            script_text = " ".join(map(str, packet.script_phrases or [])).strip()
            opening = hook_number.opening_text(packet).strip()
            if opening and not script_text.startswith(opening):
                script_text = f"{opening} {script_text}".strip()
            visual_offer = hook_library.recommend(ws, str(candidate.id), script_text, has_format=bool(trend_formats))
            if visual_offer is not None:
                visual_offer["preview_url"] = f"hooks/{visual_offer['id']}/preview"
        ideas.append(
            {
                "candidate_id": str(candidate.id),
                "packet_id": str(packet.id),
                "packet_version": packet.version,
                "title": candidate.title,
                "big_idea": candidate.lesson,
                "bullets": packet.bullets or [],
                "script_phrases": packet.script_phrases or [],
                "hook_options": packet.hook_options or [],
                "selected_hook_id": packet.selected_hook_id,
                "beats": packet.beats or [],
                "interviewer_prompt": packet.interviewer_prompt,
                "packet_format": "v2" if packet.hook_options and packet.beats else "legacy",
                "active_session_id": str(active.id) if active else None,
                "active_session_status": active.status if active else None,
                "on_the_way": candidate.id in arriving,
                **recording_details(candidate, packet),
                "visual_hooks": visual_hooks,
                "visual_hook_offer": visual_offer,
                "no_visual_hook": hook_library.no_visual(ws, str(candidate.id)),
                # T-25834: the trend format on this video, step by step for the recording cards
                "trend_formats": trend_formats,
            }
        )
    # 25-Nov: the studio's "To continue recording" tab. Videos he stopped partway
    # through that the team sent back, each with the script and the line to start on.
    from tce.editorial import continuation

    return {
        "ideas": ideas,
        "count": len(ideas),
        "continue": await continuation.waiting_list(db, ws),
        "continue_label": continuation.TAB_LABEL,
    }


@router.get("/recorded")
async def recorded(
    limit: int = 20,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """What he has already recorded, and what came of it.

    The recorder could take a video and then showed nothing back: the file, the
    captions and the Google Doc each lived behind a different route and none of
    them was on screen. This is one call with all three.
    """
    limit = max(1, min(limit, 100))
    await reconcile_interrupted_uploads(db, ws)
    rows = (
        await db.execute(
            select(RecordingUpload, TopicCandidate, RecordingPacket)
            .join(TopicCandidate, TopicCandidate.id == RecordingUpload.candidate_id)
            .outerjoin(RecordingPacket, RecordingPacket.id == RecordingUpload.packet_id)
            .where(
                RecordingUpload.workspace_id == ws,
                # A synthetic take proving the pipeline works is not something he
                # recorded, and it should not sit in his list looking like one.
                TopicCandidate.origin != ORIGIN_TECHNICAL_VALIDATION,
            )
            # id breaks the tie so two takes in the same second do not swap
            # places between one refresh and the next.
            .order_by(RecordingUpload.created_at.desc(), RecordingUpload.id.desc())
            .limit(limit)
        )
    ).all()
    items = []
    for upload, candidate, packet in rows:
        data = upload_json(upload)
        items.append(
            {
                "upload_id": data["id"],
                "candidate_id": str(candidate.id),
                "title": candidate.title,
                "recorded_at": data["created_at"],
                "duration_s": upload.duration_s,
                "status": upload.status,
                "status_detail": upload.status_detail,
                "video_url": data["video_url"],
                "edited_url": data["edited_url"],
                "captions_srt_url": data["captions_srt_url"]
                if data["captions_available"]
                else None,
                "has_transcript": data["has_transcript"],
                "google_doc_url": packet.google_doc_url if packet else None,
            }
        )
    return {"recordings": items, "count": len(items)}


@router.post("/recording-sessions", status_code=201)
async def create_recording_session_route(
    body: RecordingSessionCreate,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        row = await recording_sessions.create_session(
            db, ws, body.candidate_id, body.packet_id, device_meta=body.device_meta,
            continues_upload_id=body.continues_upload_id,
        )
    except recording_sessions.RecordingSessionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"session": await _recording_session_json(db, row)}


@router.get("/recording-sessions/{session_id}")
async def get_recording_session_route(
    session_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(RecordingSession).where(
                RecordingSession.id == session_id, RecordingSession.workspace_id == ws
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Recording session not found")
    return {"session": await _recording_session_json(db, row)}


@router.post("/recording-sessions/{session_id}/clips", status_code=201)
async def create_recording_clip_route(
    session_id: uuid.UUID,
    body: RecordingClipCreate,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        row = await recording_sessions.create_clip(
            db, ws, session_id, body.local_clip_id, body.mime_type, body.extension
        )
    except recording_sessions.RecordingSessionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"clip": _clip_json(row)}


@router.put("/recording-clips/{clip_id}/chunks/{sequence}", status_code=201)
async def upload_recording_chunk_route(
    clip_id: uuid.UUID,
    sequence: int,
    request: Request,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    digest = request.headers.get("x-chunk-sha256", "")
    data = await request.body()
    try:
        row = await recording_sessions.store_chunk(
            db, ws, clip_id, sequence, data, digest, _recording_root()
        )
    except recording_sessions.RecordingSessionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "chunk": {
            "id": str(row.id),
            "clip_id": str(row.clip_id),
            "sequence": row.sequence,
            "sha256": row.sha256,
            "size_bytes": row.size_bytes,
        }
    }


@router.post("/recording-clips/{clip_id}/finish")
async def finish_recording_clip_route(
    clip_id: uuid.UUID,
    body: RecordingClipFinish,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        row = await recording_sessions.finalize_clip(
            db,
            ws,
            clip_id,
            _recording_root(),
            active_duration_s=body.active_duration_s,
            take_markers=body.take_markers,
            phone=body.phone,
        )
    except recording_sessions.RecordingSessionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"clip": _clip_json(row)}


@router.post("/recording-sessions/{session_id}/finish")
async def finish_recording_session_route(
    session_id: uuid.UUID,
    body: RecordingSessionFinish,
    response: Response,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Claim the take set and build its video in the background (8-Oct, T-10568).

    Ziv: "show me a modal for three seconds about what is going to be done in the
    background and then move me to the next phase." Finish used to hold the phone
    on the thin top line for the whole build; it now answers 202 as soon as the
    build is claimed, and the page follows it on GET /recording-sessions/{id}. A
    second Finish while it builds answers 200 with started false, never an error.
    """
    try:
        row, upload, previous = await recording_sessions.claim_finalize(
            db, ws, session_id, body.selected_clip_ids
        )
    except recording_sessions.RecordingSessionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload = {
        "session": await _recording_session_json(db, row),
        "upload": upload_json(upload) if upload else None,
        "started": previous is not None,
    }
    await db.commit()
    if previous is not None:
        response.status_code = 202
        _spawn(_build_session_video(ws, session_id, list(body.selected_clip_ids), previous))
    return payload


async def _build_session_video(
    ws: uuid.UUID, session_id: uuid.UUID, clip_ids: list[uuid.UUID], previous: str
) -> None:
    """The build Finish claimed. Every failure lands on the take set, never only in a log."""
    try:
        async with session_factory()() as s:
            _, upload = await recording_sessions.finalize_session(
                s, ws, session_id, clip_ids, _recording_root()
            )
            await s.commit()  # the edit runs in the background and must see the new video
            if upload.status == "uploaded" and not upload.transcript:
                start_auto_edit(upload.id, ws)
    except Exception as exc:  # noqa: BLE001 - the reason goes on the row he reads
        reason = str(exc) if isinstance(exc, recording_sessions.RecordingSessionError) else (
            f"{type(exc).__name__}: {exc}"
        )
        async with session_factory()() as s:
            row = (
                await s.execute(
                    select(RecordingSession).where(
                        RecordingSession.id == session_id, RecordingSession.workspace_id == ws
                    )
                )
            ).scalar_one_or_none()
            if row is not None and row.status == "finalizing":
                row.status = previous
                row.error_detail = f"The video could not be put together: {reason}"[:1000]
                await s.commit()


# ---------------------------------------------------------------------------
# TCE edits by itself, on the subscription (25-Sep): "allow tce to do editing by
# itself on subscription". A finished session is transcribed, proofread, cut and
# rendered with no clicks; an editing request is carried out by the subscription
# worker. Every step writes what it is doing into status_detail (3-second rule),
# and every failure lands on the row, never only in a log.

AUTO_MARK = "auto-edit"


async def _step(upload_id: uuid.UUID, ws: uuid.UUID, status: str, detail: str, work) -> RecordingUpload:
    """Run one leased media step to completion and return the row as it ended."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        attempt = _claim(row, status, detail)
        await s.commit()
    await _run_leased(upload_id, ws, status, attempt, lambda: work(attempt))
    async with session_factory()() as s:
        return await _load(s, upload_id, ws)


async def _note(upload_id: uuid.UUID, ws: uuid.UUID, status: str | None, detail: str) -> None:
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        if status:
            row.status = status
        row.status_detail = detail[:500]
        await s.commit()


async def _script_context(s: AsyncSession, ws: uuid.UUID, row: RecordingUpload) -> str:
    packet = None
    if row.packet_id:
        packet = (
            await s.execute(
                select(RecordingPacket).where(
                    RecordingPacket.id == row.packet_id, RecordingPacket.workspace_id == ws
                )
            )
        ).scalar_one_or_none()
    title = None
    if row.candidate_id:
        cand = (
            await s.execute(
                select(TopicCandidate).where(
                    TopicCandidate.id == row.candidate_id, TopicCandidate.workspace_id == ws
                )
            )
        ).scalar_one_or_none()
        title = cand.title if cand else None
    context = autoedit.script_context(packet, title)
    if getattr(row, "source", None) == agent_talks.SOURCE:
        # 3-Oct: every job that reads an agent talk (the review, a request, a sitting's
        # notes) knows it is a conversation and who the other voice is.
        context += "\n\n" + autoedit.talk_context(row.agent_name or "the agent")
    elif (getattr(row, "continuation", None) or {}).get("state") == "joined_result":
        # 25-Nov: recorded in two parts and joined; the editor is told where and how.
        from tce.editorial import continuation

        context += "\n\n" + continuation.jennifer_context(row)
    elif getattr(row, "source", None) == agent_talks.SOLO_SOURCE:
        # 12-Oct: a take with no script. One voice, his; the cut is the usual one.
        context += (
            "\n\nHe recorded this with no script, speaking freely to camera. There is no "
            "script to follow: keep what he means to say and edit it like any other take."
        )
    return context


async def _ask(
    kind: str,
    prompt: str,
    system: str,
    schema: dict[str, Any],
    ws: uuid.UUID,
    key: str,
    *,
    wait_timeout_s: float | None = None,
    prompt_version: str = autoedit.PROMPT_VERSION,
    max_tokens: int = 2000,
    requeue_failed: bool = False,
):
    from tce.llm import LLMRequest
    from tce.llm import provider as llm

    request = LLMRequest(
        job_type=kind,
        agent_name=autoedit.AGENT_NAME,
        messages=[{"role": "user", "content": prompt}],
        system=system,
        output_schema=schema,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
        workspace_id=ws,
        idempotency_key=key,
    )
    return await llm.complete(
        request, sessionmaker=session_factory(), wait_timeout_s=wait_timeout_s, requeue_failed=requeue_failed
    )


# 28-Sep: the proofread was queued at 07:31 and the worker answered at 11:08; the edit
# had rendered unproofread at 07:52 and the late answer was never used. The review now
# waits REVIEW_FIRST_WAIT_S, the edit goes out on the rules if it must, and a waiter
# re-edits with the review when it lands.
REVIEW_FIRST_WAIT_S = 600.0
# A late review waiting for him to finish a sitting looks again this often.
SITTING_RECHECK_S = 30.0


_render_locks: dict[uuid.UUID, asyncio.Lock] = {}


def _rendered_since(row: RecordingUpload, before_ref: str | None) -> bool:
    """A new render of this video exists since the one stamped `before_ref`: the video
    says edited, or (3-Oct) Jennifer is holding the new file for something she found."""
    if row.render_ref == before_ref:
        return False
    return row.status == "edited" or library_service.qc_hold(row) is not None


def _render_lock(upload_id: uuid.UUID) -> asyncio.Lock:
    """One plan-and-render of a video at a time in this process (review, 28-Sep: a late
    review landing during another render started a second ffmpeg on the same files)."""
    lock = _render_locks.get(upload_id)
    if lock is None:
        lock = _render_locks[upload_id] = asyncio.Lock()
    return lock


def _review_request(
    words: list[dict[str, Any]],
    context: str,
    voices: agent_talks.Voices | None = None,
    rules: list[list[str]] | None = None,
    *,
    language: str = "en",
    persona: Any = None,
) -> tuple[str, str]:
    """The review's prompt and instructions. An agent talk (3-Oct) says who speaks each
    line and adds the conversation rules: the agent's lines are content. `rules` are the
    rules Jennifer learned from his notes ([[id, text], ...], editor_rules.prompt_rules),
    written after the skill file; none leaves the instructions as they were. `language`
    (4-Oct): "he" for a Hebrew workspace. `persona` (5-Oct): a client workspace."""
    system = autoedit.review_system(
        aside_names(persona), editor_rules.block(rules)[0], language=language,
        **({"persona": persona} if persona is not None else {}),
    )
    if voices is None:
        return autoedit.review_prompt(words, context, language=language), system
    speakers = voices.speaker_names() if voices.known else None
    system += "\n\n" + autoedit.conversation_rules(voices.agent, known=voices.known)
    return autoedit.review_prompt(words, context, speakers, language=language), system


def _review_key(upload_id: uuid.UUID, prompt: str, system: str) -> str:
    """Everything the job reads is in its key: a changed topic title, script or dog name
    asks afresh instead of colliding with the old job (the queue refuses a reused key
    with a different input, and "Edit it again" failed on every click)."""
    body = "\x1f".join([autoedit.REVIEW_PROMPT_VERSION, system, prompt])
    return f"edit-review:{upload_id}:{hashlib.sha256(body.encode()).hexdigest()[:24]}"


async def _save_review(upload_id: uuid.UUID, ws: uuid.UUID, review: dict[str, Any], detail: str | None) -> None:
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        plan = dict(row.edit_plan or {})
        plan["review"] = review
        row.edit_plan = plan
        if detail:
            row.status_detail = detail[:500]
        await s.commit()


async def _apply_review(
    upload_id: uuid.UUID,
    ws: uuid.UUID,
    words: list[dict[str, Any]],
    answer: Any,
    *,
    fix_words: bool = True,
    voices: agent_talks.Voices | None = None,
    rules: list[list[str]] | None = None,
) -> dict[str, Any]:
    """Store what the editor decided. Removals are kept as time ranges, so the word
    fixes applied beside them cannot shift what they point at. `fix_words` False keeps
    the transcript as it is (a posted video: its word indices must not move). In an
    agent talk (`voices`) no removal takes the agent's words. `rules` are the learned
    rules the review was given: one a removal names in its reason, like (R2), counts
    this video as one it was applied on."""
    out = answer.structured or {}
    removals, notes = autoedit.validate_removals(
        words,
        out.get("removals") or [],
        protected=voices.agent_words if voices is not None else None,
        protected_name=voices.agent if voices is not None else "the agent",
    )
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        current = list(row.transcript or [])
        applied: list[dict[str, Any]] = []
        if fix_words and [w.get("text") for w in current] == [w.get("text") for w in words]:
            fixed, applied = autoedit.apply_corrections(current, out.get("corrections") or [])
            row.transcript = fixed
        plan = dict(row.edit_plan or {})
        if fix_words:
            plan["proofread"] = [
                {"heard": c["heard"], "replacement": c["replacement"], "why": str(c.get("why") or "")[:200]}
                for c in applied
            ]
        review = {
            "state": "done" if removals is not None else "rules",
            "removals": removals or [],
            "notes": notes,
            "model": answer.model,
            "at": _utcnow().isoformat(),
        }
        rule_ids = editor_rules.block(rules)[1]
        if rule_ids and removals:
            named = rule_text.rules_named([str(r.get("why") or "") for r in removals], len(rule_ids))
            used = [rule_ids[n - 1] for n in named]
            if used:
                review["rules_used"] = used
                await editor_rules.mark_applied(s, ws, used, upload_id)
        plan["review"] = review
        row.edit_plan = plan
        took = len(removals or [])
        row.status_detail = (
            f"Jennifer marked {took} thing{'s' if took != 1 else ''} to take out and fixed "
            f"{len(applied)} misheard word{'s' if len(applied) != 1 else ''}"
            if removals is not None
            else f"Jennifer's review was not usable ({'; '.join(notes)[:200]}); cutting with the rules"
        )
        await s.commit()
    return review


async def _review(upload_id: uuid.UUID, ws: uuid.UUID, *, wait_timeout_s: float | None) -> str:
    """The editor's review on the subscription: misheard words, retakes (the complete
    take stays), talk to the dogs, recogniser junk. Returns its state."""
    from tce.llm import LLMUnavailable
    from tce.llm.queue import QueueError

    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        words = list(row.transcript or [])
        context = await _script_context(s, ws, row)
        voices = await talk_voices(row, words)
        # 3-Oct: the rules she learned from his notes on earlier videos.
        rules = await editor_rules.prompt_rules(s, ws)
        if words and is_word_level(words):
            row.status = "proofreading"
            row.status_detail = (
                f"Jennifer is reading {len(words)} words on the subscription: misheard words, "
                "lines said twice, talk to the dogs"
                + (f"; {voices.agent}'s lines stay as they are" if voices is not None else "")
            )
            await s.commit()
    if not words or not is_word_level(words):
        return "skipped"
    persona = await _persona(ws)
    prompt, system = _review_request(
        words, context, voices, rules, language=workspace_language(ws), persona=persona
    )
    key = _review_key(upload_id, prompt, system)
    try:
        answer = await _ask(
            autoedit.REVIEW_JOB, prompt, system, autoedit.REVIEW_SCHEMA, ws, key,
            wait_timeout_s=wait_timeout_s, prompt_version=autoedit.REVIEW_PROMPT_VERSION,
            max_tokens=4000,
        )
    except (LLMUnavailable, QueueError) as exc:
        waiting = isinstance(exc, LLMUnavailable) and exc.status in ("timeout", "waiting_capacity")
        why = getattr(exc, "status", exc.__class__.__name__)
        waiting_on: dict[str, Any] = {
            "state": "waiting" if waiting else "unavailable", "key": key,
            "since": _utcnow().isoformat(), "detail": str(exc)[:300],
        }
        if rules:
            # The rules this job was asked with: a rule learned while it waits must not
            # move its key and throw the answer away.
            waiting_on["rules"] = rules
        await _save_review(
            upload_id,
            ws,
            waiting_on,
            (
                "Jennifer has not answered yet, so this edit uses the rules; it re-edits "
                "by itself when her review lands"
                if waiting
                else f"Jennifer could not review this one ({why}); cutting with the rules"
            ),
        )
        return "waiting" if waiting else "unavailable"
    if rules:
        async with session_factory()() as s:
            in_force = {r[0] for r in await editor_rules.prompt_rules(s, ws)}
        if not {r[0] for r in rules} <= in_force:
            # 3-Oct review: he deleted a rule while this review read it, and a deleted
            # rule is never applied. The answer is not used; the review waits like a late
            # one, and the waiter asks again with the rules in force (_await_review).
            await _save_review(
                upload_id, ws,
                {"state": "waiting", "key": key, "since": _utcnow().isoformat(), "rules": rules,
                 "detail": "a rule it read was deleted while it read"},
                "You deleted one of Jennifer's rules while she was reading this video, so this edit "
                "is cut without her review for now; she reads it again without that rule",
            )
            return "waiting"
    await _apply_review(upload_id, ws, words, answer, voices=voices, rules=rules)
    return "done"


async def _await_review(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Keep waiting for a review the edit went out without, then re-edit with it.

    Restart-safe: the review's state, job key and start time live on the plan, and
    startup resumes every waiter until production_review_wait_h after the review was
    first asked for. It stops when he changed the words or the brief meanwhile (the
    review read something else), when another edit of the video is running (that one
    asks for its own review), and once a post of this video went out (the edit he
    posted stays the edit he sees). While it applies and renders, the video carries
    the auto-edit mark: posting waits, "Edit it again" waits, a restart resumes it.
    While he is giving notes on the video (a sitting in front of him) it keeps waiting,
    so the file never changes under his player.
    """
    from tce.llm import LLMUnavailable
    from tce.llm.queue import QueueError

    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        since = ((row.edit_plan or {}).get("review") or {}).get("since")
    try:
        started = datetime.fromisoformat(since) if since else _utcnow()
    except ValueError:
        started = _utcnow()
    deadline = started + timedelta(hours=settings.production_review_wait_h)
    while _utcnow() < deadline:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            review = dict((row.edit_plan or {}).get("review") or {})
            if review.get("state") != "waiting" or AUTO_MARK in (row.job_ids or []):
                return
            words = list(row.transcript or [])
            context = await _script_context(s, ws, row)
            voices = await talk_voices(row, words)
            in_force = await editor_rules.prompt_rules(s, ws)
        # The rules the waiting job was asked with, not the rules as they are now.
        rules = [list(r) for r in review.get("rules") or []]
        persona = await _persona(ws)
        if rules and not {r[0] for r in rules} <= {r[0] for r in in_force}:
            # 3-Oct review: he deleted a rule this job was asked with, so its answer may
            # follow it. A deleted rule is never applied: ask again with the rules in
            # force now (a new job); the old answer is never used.
            rules = in_force
            prompt, system = _review_request(
                words, context, voices, rules, language=workspace_language(ws), persona=persona
            )
            key = _review_key(upload_id, prompt, system)
            review = {**review, "key": key, "rules": rules, "asked_again": "a rule it read was deleted"}
            if not rules:
                review.pop("rules")
            await _save_review(upload_id, ws, review, None)
        prompt, system = _review_request(
            words, context, voices, rules, language=workspace_language(ws), persona=persona
        )
        key = _review_key(upload_id, prompt, system)
        if key != str(review.get("key") or ""):
            await _save_review(upload_id, ws, {**review, "state": "stale"}, None)
            return
        try:
            answer = await _ask(
                autoedit.REVIEW_JOB, prompt, system, autoedit.REVIEW_SCHEMA, ws, key,
                prompt_version=autoedit.REVIEW_PROMPT_VERSION, max_tokens=4000,
            )
        except LLMUnavailable as exc:
            if exc.status in ("timeout", "waiting_capacity"):
                await asyncio.sleep(30)
                continue
            await _save_review(upload_id, ws, {**review, "state": "unavailable", "detail": str(exc)[:300]}, None)
            return
        except QueueError as exc:
            await _save_review(upload_id, ws, {**review, "state": "unavailable", "detail": str(exc)[:300]}, None)
            return
        async with _render_lock(upload_id):
            async with session_factory()() as s:
                row = await _load(s, upload_id, ws)
                if ((row.edit_plan or {}).get("review") or {}).get("state") != "waiting":
                    return
                if AUTO_MARK in (row.job_ids or []) or row.status in BUSY_STATUSES:
                    return
                if [w.get("text") for w in row.transcript or []] != [w.get("text") for w in words]:
                    return
                if rules and not {r[0] for r in rules} <= {r[0] for r in await editor_rules.prompt_rules(s, ws)}:
                    # 3-Oct review: a rule this answer read was deleted while it was on
                    # its way. It is not used; the top of the loop asks again without it.
                    continue
                # 30-Sep: he is giving notes on this edit right now. Swapping the file
                # under his player would move every second he pins: keep waiting.
                in_front = await library_service.active_sitting(s, ws, upload_id) is not None
                if not in_front:
                    posted = any(
                        p.status in ("posting", "scheduled", "posted")
                        for p in (await _publications(s, ws, upload_id)).values()
                    )
                    snapshot = (list(row.transcript or []), dict(row.edit_plan or {}), row.status, row.status_detail)
                    if not posted:
                        row.job_ids = [j for j in row.job_ids or [] if j != AUTO_MARK] + [AUTO_MARK]
                    await s.commit()
            if not in_front:
                if posted:
                    await _apply_review(
                        upload_id, ws, words, answer, fix_words=False, voices=voices, rules=rules
                    )
                    await _note(
                        upload_id, ws, None,
                        "Jennifer's review arrived after this video was posted; the posted edit stays",
                    )
                    return
                try:
                    await _apply_review(upload_id, ws, words, answer, voices=voices, rules=rules)
                    await _plan_and_render_locked(upload_id, ws, restore_if_blocked=snapshot)
                finally:
                    async with session_factory()() as s:
                        row = await _load(s, upload_id, ws)
                        row.job_ids = [j for j in row.job_ids or [] if j != AUTO_MARK]
                        await s.commit()
                return
        await asyncio.sleep(SITTING_RECHECK_S)
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        review = dict((row.edit_plan or {}).get("review") or {})
    if review.get("state") == "waiting":
        await _save_review(upload_id, ws, {**review, "state": "unavailable",
                                           "detail": "no answer in time"}, None)


async def _plan_and_render(upload_id: uuid.UUID, ws: uuid.UUID) -> RecordingUpload:
    async with _render_lock(upload_id):
        return await _plan_and_render_locked(upload_id, ws)


_BLOCKED_SAYS = {
    "review": "Jennifer's review wants a cut that needs your eyes, so the edit you have stays: {reason}",
    "notes": "Your notes would make a cut that needs your eyes, so the edit you have stays: {reason}",
    "undo": "Going back to the version before your notes needs your eyes, so the edit you have "
    "stays: {reason}",
}


def _meaning_issue_key(issue: Any) -> tuple[str, str] | None:
    """The same issue across re-plans: its kind and its quoted words. Not its times (a
    cut before it moves "0:33" to "0:32") and not its unit numbers (a corrected word
    renumbers them), or a known issue reads as new and stops every note (26-Oct)."""
    if not isinstance(issue, dict):
        return None
    words = " ".join(_re.findall(r'"([^"]*)"', str(issue.get("detail") or ""))).lower()
    if not words:
        words = _re.sub(r"\d+:\d{2}(?:\.\d+)?", "", str(issue.get("detail") or "")).strip().lower()
    return (str(issue.get("kind") or ""), words)


def _carry_known_meaning_issues(row: RecordingUpload, before_plan: dict[str, Any]) -> None:
    """22-Oct: his notes re-plan the whole video, and the meaning check finds again what
    it found in the edit he already has (or what he already answered). Those are not his
    notes' doing: they must not stop every note he types. Only an issue the notes made
    new blocks the re-render; known ones ride along, as they do in the edit he has."""
    plan = dict(row.edit_plan or {})
    check = dict(plan.get("meaning_check") or {})
    if check.get("status") != "blocked":
        return
    before = dict(before_plan.get("meaning_check") or {})
    known = {
        k
        for i in list(before.get("issues") or []) + list((before.get("settled") or {}).get("issues") or [])
        if (k := _meaning_issue_key(i)) is not None
    }
    issues = [i for i in check.get("issues") or [] if isinstance(i, dict)]
    if not issues or any(_meaning_issue_key(i) not in known for i in issues):
        return
    plan["meaning_check"] = {**check, "status": "ok", "issues": [], "carried": issues}
    if before.get("settled"):
        plan["meaning_check"]["settled"] = before["settled"]
    row.edit_plan = plan
    row.status = "planned"
    row.status_detail = "Plan ready: your notes applied; the meaning check found nothing new."


async def _plan_and_render_locked(
    upload_id: uuid.UUID,
    ws: uuid.UUID,
    *,
    restore_if_blocked: tuple[list[dict[str, Any]], dict[str, Any], str, str | None] | None = None,
    blocked_by: Literal["review", "notes", "undo"] = "review",
) -> RecordingUpload:
    """Plan, then render unless the meaning check wants his eyes. With
    `restore_if_blocked` (a late review, a sitting's notes, an undo), a plan that needs
    his eyes does not replace the edit he already has: transcript, plan and status go
    back, so the card, the subtitles and the posts keep describing the video that
    exists. Only a blocked review is kept as "blocked" on the plan: marking the review
    blocked for someone else's change would stop its cuts from being used (30-Sep)."""
    await _find_laughs(upload_id, ws)  # instant once read (auto_edit starts it early)
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        await _compute_plan(s, ws, row)
        if (
            restore_if_blocked is not None
            and blocked_by in ("notes", "undo")
            and row.status == "needs_review"
            and row.edited_path
        ):
            _carry_known_meaning_issues(row, restore_if_blocked[1])
        if restore_if_blocked is not None and row.status != "planned" and row.edited_path:
            reason = row.status_detail or "the cut would change what you said"
            transcript, plan, status, detail = restore_if_blocked
            row.transcript = transcript
            if blocked_by == "review":
                review = (row.edit_plan or {}).get("review") or {}
                review = {**review, "state": "blocked", "detail": reason[:300]}
                row.edit_plan = {**plan, "review": review}
            else:
                row.edit_plan = dict(plan)
            row.status = status
            row.status_detail = _BLOCKED_SAYS[blocked_by].format(reason=reason)[:500]
        await s.commit()
        status = row.status
    if status != "planned":  # the meaning check wants his eyes: never render past it
        async with session_factory()() as s:
            return await _load(s, upload_id, ws)
    row = await _step(
        upload_id,
        ws,
        "rendering",
        "Cutting and burning in your captions",
        lambda attempt: _run_render(upload_id, ws, attempt, "cut"),
    )
    if row.status == "edited":
        # 3-Oct: Jennifer checks every edit, fixes what a cut can fix (one re-render),
        # and holds only what she cannot.
        row = await _check_render(upload_id, ws)
    return row


# ---------------------------------------------------------------------------
# Jennifer's check (3-Oct). "Jennifer is the editor and QCs every edit: gaps, dog
# asides, every word audible, captions present and matching, loudness; fixes what she
# can and re-renders; holds only what she cannot fix, with a one-line reason."
#
# It runs after every render, under the render lock that render held, and on demand
# (POST /uploads/{id}/check). The measuring and the decision are production/qc.py; here
# are the jobs, the statuses and the one re-render. While it runs the video says
# "checking" with what she is doing right now; it ends "edited" with "Checked by
# Jennifer" and its numbers, or "needs_review" with her one line.

QC_STATUS = "checking"
QC_MARK = "jennifer-check"  # on job_ids while a check runs, so a restart picks it up
QC_LISTEN_TIMEOUT_S = 900.0
QC_UNREADABLE = "Jennifer could not check this edit: the rendered file could not be read."


def _qc_mode() -> str:
    mode = str(settings.production_qc or "").strip().lower()
    return mode if mode in qc.MODES else "fix"


async def _qc_step(
    upload_id: uuid.UUID, ws: uuid.UUID, round_no: int, doing: str, fixed: list[str] | None = None
) -> None:
    """What she is doing right now, on the card (3-second rule)."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        if row.status != QC_STATUS:
            # The first step of a check: keep the render's own line to put back after.
            # `fixed` (the re-check) is what her one fix did, so a restart still knows.
            row.qc = {
                "state": "checking",
                "round": round_no,
                "render_ref": row.render_ref,
                "render_detail": row.status_detail,
                "fixed": list(fixed or []),
            }
            row.status = QC_STATUS
            row.job_ids = [j for j in row.job_ids or [] if j != QC_MARK] + [QC_MARK]
        again = "again, after her fix" if round_no else ""
        row.status_detail = f"Jennifer is checking this edit{' ' + again if again else ''}: {doing}"[:500]
        await s.commit()


async def _qc_listen(
    edited: Path, duration_s: float, ws: uuid.UUID | None = None
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """The render transcribed again by the local recogniser: the words a viewer's ear
    would get. (None, why) when it cannot be asked or does not answer; never a stop."""
    url = settings.production_transcribe_ws_url
    if not settings.production_qc_listen:
        return None, "listening again is switched off"
    if not url:
        return None, "no local recogniser is set up on this server"
    try:
        data = await media.transcribe_clip(
            edited, 0.0, duration_s, ws_url=url,
            language=_asr_language(ws),
            timeout_s=QC_LISTEN_TIMEOUT_S,
            **_asr_hints(ws),
        )
    except Exception as exc:  # noqa: BLE001 - the check goes on without the second listen
        return None, f"the recogniser did not answer ({exc.__class__.__name__})"
    heard = [
        {"text": str(w.get("word") or w.get("text") or ""), "start": w.get("start"), "end": w.get("end")}
        for w in data.get("words") or []
        if isinstance(w, dict)
    ]
    if not heard:
        return None, "the recogniser heard no words"
    return heard, None


def _asides_key(upload_id: uuid.UUID, prompt: str, system: str) -> str:
    """Everything the asides job reads is in its key, like _review_key."""
    body = "\x1f".join([qc.ASIDES_PROMPT_VERSION, system, prompt])
    return f"qc-asides:{upload_id}:{hashlib.sha256(body.encode()).hexdigest()[:24]}"


async def _qc_asides(
    upload_id: uuid.UUID,
    ws: uuid.UUID,
    kept: list[dict[str, Any]],
    context: str,
    voices: agent_talks.Voices | None,
    rules: list[list[str]],
) -> dict[str, Any]:
    """One subscription job over the words still in the video. A worker that is away
    leaves the check unmade (and said so on the card), never a hold."""
    from tce.llm import LLMUnavailable
    from tce.llm.queue import QueueError

    if not kept:
        return qc.skipped("this video has no word-by-word transcript to read")
    if voices is not None and not voices.known:
        return qc.skipped(f"who says each line of this talk with {voices.agent} could not be worked out")
    block, rule_ids = editor_rules.block(rules)
    persona = await _persona(ws)
    system = qc.asides_system(
        aside_names(persona),
        skill=autoedit.editor_skill(persona),
        rules=block,
        talk=autoedit.conversation_rules(voices.agent) if voices is not None else "",
        language=workspace_language(ws),
        **({"persona": persona} if persona is not None else {}),
    )
    prompt = qc.asides_prompt(kept, context, voices.speaker_names() if voices is not None else None)
    try:
        answer = await _ask(
            qc.ASIDES_JOB, prompt, system, qc.ASIDES_SCHEMA, ws, _asides_key(upload_id, prompt, system),
            wait_timeout_s=settings.production_qc_asides_wait_s,
            prompt_version=qc.ASIDES_PROMPT_VERSION, max_tokens=1500,
        )
    except (LLMUnavailable, QueueError) as exc:
        why = getattr(exc, "status", exc.__class__.__name__)
        return qc.skipped(f"Jennifer's reading of the words did not come back ({why})")
    if rule_ids:
        async with session_factory()() as s:
            in_force = {r[0] for r in await editor_rules.prompt_rules(s, ws)}
        if not set(rule_ids) <= in_force:
            # 3-Oct review: a deleted rule is never applied, not even by a reading that
            # was asked before he deleted it.
            return qc.skipped("a rule she read was deleted while she read, so that reading is not used")
    found = qc.check_asides(
        kept, answer.structured or {}, protected=voices.agent_words if voices is not None else None
    )
    if rule_ids and found.get("problems"):
        named = rule_text.rules_named([str(p.get("why") or "") for p in found["problems"]], len(rule_ids))
        used = [rule_ids[n - 1] for n in named]
        if used:
            async with session_factory()() as s:
                await editor_rules.mark_applied(s, ws, used, upload_id)
                await s.commit()
            found["rules_used"] = used
    return found


async def _qc_render_listens(edited: Path, diagnostic: Path, duration: float, ws):
    """A voice-only stem diagnoses cuts. Only the published mix can prove caption agreement."""
    if edited == diagnostic:
        heard = await _qc_listen(edited, duration, ws)
        return heard, heard
    stem, mix = await asyncio.gather(_qc_listen(diagnostic, duration, ws), _qc_listen(edited, duration, ws))
    return stem, mix


def _all_at_once(doing: list[str]) -> str:
    """What she does at once, as one line for the card."""
    if len(doing) < 2:
        return doing[0] if doing else "reading the finished video"
    return f"{', '.join(doing[:-1])} and {doing[-1]}, all at once"


async def _qc_together(slow: dict[str, Any], still_reading: Any) -> dict[str, Any]:
    """23-Nov (wait-less F12): run her slow readings at once and hand back each answer by
    name. When only her reading of the words is left, the card says so (still_reading).
    The first one that breaks stops the rest, as it did when they ran one after another."""
    tasks = {name: asyncio.ensure_future(start()) for name, start in slow.items()}
    try:
        others = [t for name, t in tasks.items() if name != "asides"]
        if others:
            done, _ = await asyncio.wait(others, return_when=asyncio.FIRST_EXCEPTION)
            for t in done:
                if not t.cancelled() and t.exception() is not None:
                    await t  # raises it; the finally below stops the rest
        if "asides" in tasks and not tasks["asides"].done():
            await still_reading()
        return {name: await t for name, t in tasks.items()}
    finally:
        left = [t for t in tasks.values() if not t.done()]
        for t in left:
            t.cancel()
        if left:
            # Nothing of this check keeps running after it has ended.
            await asyncio.wait(left, timeout=5)
        for t in tasks.values():
            if t.done() and not t.cancelled():
                t.exception()  # looked at, so a second failure is not logged as lost


async def _qc_measure(
    upload_id: uuid.UUID, ws: uuid.UUID, round_no: int, fixed: list[str] | None = None
) -> dict[str, dict[str, Any]] | None:
    """Every check on the render he would be watching. None when that file cannot be
    read at all (then nothing is claimed about it, and nothing else is asked)."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        edited = Path(row.edited_path) if row.edited_path else None
        render_version = row.render_ref
        keep = [list(r) for r in row.rendered_keep or []]
    ff = media.ffmpeg_path()
    if not ff or edited is None or not edited.exists() or not keep:
        return None
    sidecar = _read_render_sidecar(edited)
    if sidecar.get("render_ref"):
        try:
            identity = edited.stat()
        except OSError:
            return None
        if (sidecar["render_ref"] != render_version or sidecar.get("keep") != keep
                or sidecar.get("file_size") != identity.st_size
                or sidecar.get("file_mtime_ns") != identity.st_mtime_ns):
            return None
    elif sidecar.get("keep") != keep:
        sidecar = {}  # A legacy sidecar has only its keep ranges as provenance.
    listen_to = qc_listen_source(edited, sidecar)
    try:
        levels = await tightcut.measure_levels(str(listen_to), ff)
    except RuntimeError:
        levels = []
    if not levels:
        return None
    await _qc_step(upload_id, ws, round_no, "reading the finished video", fixed)
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        src = row.storage_path
        words = list(row.transcript or [])
        plan = dict(row.edit_plan or {})
        context = await _script_context(s, ws, row)
        voices = await talk_voices(row, words)
        rules = await editor_rules.prompt_rules(s, ws)
    duration = len(levels) * tightcut.HOP_S
    uncut = sidecar.get("mode") == "uncut"
    # The words in the file: the plan's, only while the plan is still what made it.
    plan_words = library_service.watched_plan_words(plan, keep)
    kept = qc.kept_on_edit(plan_words, keep) if plan_words and not uncut else []
    caption_words = (sidecar.get("captions") or {}).get("words") or kept
    checks: dict[str, dict[str, Any]] = {}

    # 23-Nov (wait-less F12): the slow readings run at once, not one after another: the
    # second listen, the loudness, the caption frames, the word marks and her reading of the
    # words on the subscription. None of them writes this video's row; the card says them all
    # in one line, and then the one still running when the others are done.
    slow: dict[str, Any] = {}
    doing: list[str] = []
    if kept:
        slow["listens"] = lambda: _qc_render_listens(edited, listen_to, duration, ws)
        doing.append(f"listening to it again on this server ({len(kept)} words to hear)")
    slow["loudness"] = lambda: qc.measure_loudness(str(edited), ff)
    doing.append("measuring how loud it is")
    if sidecar.get("render_ref"):
        slow["frames"] = lambda: qc.sample_caption_frames(edited, sidecar.get("captions"), workspace_language(ws))
        doing.append("reading caption frames in the delivered video")
    if kept:
        slow["marks"] = lambda: word_marks_for(src, words, keep)
        doing.append("checking that every word is heard whole")
    if not uncut:
        slow["asides"] = lambda: _qc_asides(upload_id, ws, kept, context, voices, rules)
        doing.append("reading the words still in it for talk to the dogs or off the topic, on the subscription")
    await _qc_step(upload_id, ws, round_no, _all_at_once(doing))
    got = await _qc_together(slow, lambda: _qc_step(upload_id, ws, round_no, doing[-1]))

    # The second witness for two checks: the render transcribed again.
    heard: list[dict[str, Any]] | None = None
    delivered_words = None
    why: str | None = "nothing was cut from this one" if uncut else "this video has no word-by-word transcript"
    if kept:
        (heard, why), (delivered_words, _) = got["listens"]

        # The next note-completion pass can reuse this independent listen only
        # when it checked the published MP4 itself, on the same version.
        if delivered_words and sidecar.get("render_ref"):
            current = _read_render_sidecar(edited)
            if current.get("render_ref") == sidecar["render_ref"]:
                _write_render_sidecar(edited, {**current, "delivered_audio_words": delivered_words})

    checks["gaps"] = (
        qc.skipped("nothing was cut from this one, so its pauses are his own")
        if uncut
        else qc.check_gaps(
            levels, caption_words, max_gap_s=settings.production_pause_threshold_s, keep=keep, heard=heard,
            laughs=qc.laughs_on_edit(laugh_rules.spans(plan), keep),
        )
    )

    checks["loudness"] = qc.check_loudness(got["loudness"], duration)

    # What the edit keeps, from the plan (not from the caption data it is checked against).
    expected = (
        [
            {"text": str(w["text"]), "start": edit_join(float(w["start"]), keep)}
            for w in plan_words
            if str(w.get("text") or "") != "[sound]"
        ]
        if plan_words and not uncut
        else None
    )
    checks["captions"] = qc.check_captions(sidecar.get("captions"), expected, workspace_language(ws))
    playback = qc.caption_playback(sidecar.get("captions"), delivered_words, workspace_language(ws))
    checks["captions"]["playback_state"] = playback["state"]
    if playback.get("why"):
        checks["captions"]["playback_why"] = playback["why"]
    if sidecar.get("render_ref"):
        frames = got["frames"]
        checks["captions"]["frames"] = frames
        checks["captions"]["problems"].extend(frames["problems"])
    if playback["problems"]:
        checks["captions"]["problems"].extend(playback["problems"])
    if checks["captions"]["problems"]:
        checks["captions"]["state"] = "fail"

    if kept:
        marks = got["marks"]
        # The cut list goes to the first check only (30-Oct): there a word at a cut heard as
        # less than was kept gets its cut opened; on the re-check it is the recogniser's.
        checks["audibility"] = qc.check_audibility(
            kept, marks, heard, levels, why_not_heard=why, keep=keep if round_no == 0 else None
        )
    else:
        checks["audibility"] = qc.skipped(why or "this video has no word-by-word transcript")

    if uncut:
        checks["asides"] = qc.skipped("nothing was cut from this one")
    else:
        checks["asides"] = got["asides"]
    second = plan.get("second_listen") or {}
    if not uncut and second.get("restart_flags"):
        checks["retakes"] = relisten.check_restart_flags(second, keep)
    return checks


async def _qc_record(
    upload_id: uuid.UUID, ws: uuid.UUID, verdict: dict[str, Any], *, final: bool
) -> RecordingUpload:
    """Store one check. `final` ends the check: the video says edited (with her line)
    or needs_review (held, with her one line)."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        before = dict(row.qc or {})
        result = {
            **verdict,
            "render_ref": row.render_ref,
            "render_detail": before.get("render_detail") or (row.status_detail if row.status == "edited" else None),
            "at": _utcnow().isoformat(),
        }
        if row.edited_path and row.render_ref:
            sidecar = _read_render_sidecar(row.edited_path)
            stamp = sidecar.get("generated_cut")
            if isinstance(stamp, dict) and sidecar.get("render_ref") == row.render_ref:
                try:
                    artifact = Path(row.edited_path).stat()
                except OSError:
                    artifact = None
                if (artifact and artifact.st_size == sidecar.get("file_size")
                        and artifact.st_mtime_ns == sidecar.get("file_mtime_ns")):
                    result["generated_cut"] = stamp
        s.add(
            RenderCheck(
                workspace_id=ws,
                upload_id=upload_id,
                render_ref=row.render_ref,
                round=int(verdict.get("round") or 0),
                state=str(verdict["state"]),
                line=str(verdict.get("line") or "")[:500],
                result={
                    k: v for k, v in result.items() if k not in ("line", "state", "round", "render_detail")
                },
            )
        )
        if final:
            row.qc = result
            row.job_ids = [j for j in row.job_ids or [] if j != QC_MARK]
            prior = before.get("prior") or {}
            if verdict["state"] == "held":
                row.status = "needs_review"
                row.status_detail = str(verdict["line"])[:500]
            elif verdict["state"] == "unchecked" and prior.get("state") == "held":
                # A check on demand that could not read the file: her hold stands.
                row.qc = prior
                row.status = "needs_review"
                row.status_detail = str(prior.get("line") or "")[:500]
            elif row.status == QC_STATUS:
                row.status = "edited"
                row.status_detail = before.get("render_detail") or "Edited and ready."
        else:
            row.qc = {**before, **result, "state": "checking", "render_detail": before.get("render_detail")}
        await s.commit()
        return row


async def _qc_fix(upload_id: uuid.UUID, ws: uuid.UUID, fixes: dict[str, list[Any]]) -> str | None:
    """Her one fix: the overrides his own notes write (a cut for a leftover aside, a
    hold for a clipped word, a trim for dead air), then ONE re-render. None when the new
    file is there; otherwise why not, with the edit he had put back as it was."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        plan_before = dict(row.edit_plan or {})
        detail_before = (row.qc or {}).get("render_detail")
        plan = dict(plan_before)
        plan["overrides"] = autoedit.merge_overrides(
            plan.get("overrides"), fixes.get("cut") or [], [], fixes.get("hold"), fixes.get("trim")
        )
        row.edit_plan = plan
        await _compute_plan(s, ws, row)
        if row.status == "needs_review" and row.edited_path:
            # 26-Oct: an issue already in the edit he has is not her cut's doing.
            _carry_known_meaning_issues(row, plan_before)
        if row.status != "planned":
            # The meaning check wants his eyes on her cut: the edit he has stays.
            reason = (row.status_detail or "the cut would change what you said").rstrip(". ")
            row.edit_plan = plan_before
            row.status, row.status_detail = QC_STATUS, detail_before
            await s.commit()
            return f"a cut she wanted to make needs your eyes ({reason})"
        after_overrides = (row.edit_plan or {}).get("overrides")
        await s.commit()
    row = await _step(
        upload_id,
        ws,
        "rendering",
        "Jennifer is rendering once more with her fixes: cutting and burning in your captions",
        lambda attempt: _run_render(upload_id, ws, attempt, "cut", qc_retry=True),
    )
    async with session_factory()() as s:
        if row.status != "edited":
            stopped = (row.status_detail or "the render stopped").rstrip(". ")
            row = await _load(s, upload_id, ws)
            row.edit_plan = plan_before
            row.status, row.status_detail = QC_STATUS, detail_before
            await s.commit()
            return f"the render with her fixes stopped ({stopped})"
        # A sitting whose notes made this version: going back from it compares the
        # overrides its batch wrote, and her fix is part of that version.
        sitting = await library_service.working_sitting(s, ws, upload_id)
        if sitting is not None and sitting.before:
            sitting.before = {**sitting.before, "after_overrides": after_overrides}
            await s.commit()
    return None


async def _check_render(
    upload_id: uuid.UUID, ws: uuid.UUID, *, fix: bool = True, start_round: int = 0,
    fixed: list[str] | None = None,
) -> RecordingUpload:
    """Check the render he would be watching; fix what a cut can fix with ONE re-render
    and one re-check; hold what is still wrong. The caller holds the render lock.

    `fix` False (he rendered it by hand, or the setting says report) only measures and
    says. A render that cannot be read is left exactly as it was, marked unchecked.
    """
    mode = _qc_mode()
    if mode == "off":
        async with session_factory()() as s:
            return await _load(s, upload_id, ws)
    if not fix:
        mode = "report"
    fixed = list(fixed or [])
    round_no = start_round
    while True:
        checks = await _qc_measure(upload_id, ws, round_no, fixed)
        if checks is None:
            return await _qc_record(
                upload_id, ws,
                {"version": qc.QC_VERSION, "state": "unchecked", "round": round_no, "line": QC_UNREADABLE},
                final=True,
            )
        verdict = qc.decide(checks, round_no=round_no, mode=mode, fixed=fixed)
        if verdict["state"] != "fixing":
            return await _qc_record(upload_id, ws, verdict, final=True)
        fixed = qc.fix_sentences([p for c in checks.values() for p in c.get("problems") or []])
        verdict["fixed"] = fixed
        await _qc_record(upload_id, ws, verdict, final=False)
        stopped = await _qc_fix(upload_id, ws, verdict["fixes"])
        if stopped is not None:
            held = {
                **verdict,
                "state": "held",
                "fixes": {},
                "line": qc.plain(f"Jennifer is holding this video: {stopped}.")[:500],
            }
            return await _qc_record(upload_id, ws, held, final=True)
        round_no = 1


async def _check_now(upload_id: uuid.UUID, ws: uuid.UUID, *, fix: bool, resume: bool = False) -> None:
    """A check on demand, or (`resume`) one a restart cut short: under the render lock,
    then the posts when the video ends edited. A resumed check that finds the video no
    longer waiting for it (another step re-rendered and checked it meanwhile) does nothing."""
    try:
        async with _render_lock(upload_id):
            async with session_factory()() as s:
                row = await _load(s, upload_id, ws)
                resumed = dict(row.qc or {}) if row.status == QC_STATUS else {}
                if resume and row.status != QC_STATUS:
                    return
                if not row.edited_path or row.status not in ("edited", "needs_review", QC_STATUS):
                    # Something else has the video now (a render a restart cut short).
                    row.job_ids = [j for j in row.job_ids or [] if j != QC_MARK]
                    await s.commit()
                    return
            row = await _check_render(
                upload_id, ws, fix=fix,
                start_round=int(resumed.get("round") or 0), fixed=resumed.get("fixed"),
            )
        if row.status == "edited":
            start_draft_posts(upload_id, ws)
    except Exception as exc:  # noqa: BLE001 - lands on the row, never only in a log
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            row.job_ids = [j for j in row.job_ids or [] if j != QC_MARK]
            if row.status == QC_STATUS:
                row.status = "edited"
                row.status_detail = (row.qc or {}).get("render_detail") or row.status_detail
            row.qc = {
                "version": qc.QC_VERSION, "state": "unchecked", "render_ref": row.render_ref,
                "line": qc.plain(f"Jennifer's check stopped with an error: {str(exc)[:200]}. The edit is as it was."),
                "at": _utcnow().isoformat(),
            }
            await s.commit()


async def _render_then_check(upload_id: uuid.UUID, ws: uuid.UUID, attempt: str, mode: str) -> None:
    """A render he started by hand, then her check of it: she measures and says, and
    changes nothing (he chose this render himself)."""
    await _run_leased(upload_id, ws, "rendering", attempt, lambda: _run_render(upload_id, ws, attempt, mode))
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        done = row.status == "edited"
    if done and _qc_mode() != "off":
        async with _render_lock(upload_id):
            await _check_render(upload_id, ws, fix=False)


@router.post("/uploads/{upload_id}/check", status_code=202)
async def check_upload(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """Jennifer checks this edit again, now. She fixes what a cut can fix (one
    re-render) and holds what she cannot. Refused while the video is being edited or he
    is giving notes on it."""
    await reconcile_interrupted_uploads(db, ws)
    row = await _upload(db, ws, upload_id)
    if not row.edited_path or not Path(row.edited_path).exists():
        raise HTTPException(status_code=409, detail="There is no edit of this video to check yet")
    if _qc_mode() == "off":
        raise HTTPException(status_code=409, detail="Jennifer's check is switched off on this server")
    busy = upload_busy(row)
    if busy or row.status == QC_STATUS:
        raise HTTPException(status_code=409, detail=busy or "Jennifer is already checking this edit")
    if row.status != "edited" and not library_service.qc_hold(row):
        # A cut the meaning check blocked waits for his eyes: a pass of the old file
        # must not mark the video ready over it.
        raise HTTPException(
            status_code=409,
            detail=library_service.edit_waits_for_him(row) or "This video is not ready for a check right now",
        )
    await _refuse_while_sitting(db, ws, row.id)
    row.qc = {
        "state": "checking", "round": 0, "render_ref": row.render_ref,
        "render_detail": (
            row.status_detail if row.status == "edited" else (row.qc or {}).get("render_detail")
        ),
        # Her hold, when this is a second look at a video she is holding.
        "prior": dict(row.qc) if library_service.qc_hold(row) else None,
    }
    row.status = QC_STATUS
    row.status_detail = "Jennifer is checking this edit: starting"
    row.job_ids = [j for j in row.job_ids or [] if j != QC_MARK] + [QC_MARK]
    await db.commit()
    await db.refresh(row)
    _spawn(_check_now(row.id, ws, fix=True))
    return upload_json(row)


@router.post("/uploads/{upload_id}/check/release")
async def release_hold(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """He looked at what Jennifer held and it is fine as it is: the video is ready, and
    its record says he let it through."""
    row = await _upload(db, ws, upload_id)
    reason = library_service.qc_hold(row)
    if reason is None:
        raise HTTPException(status_code=409, detail="Jennifer is not holding this video")
    # A release accepts only the held source joins in this rendered version. A cut
    # elsewhere on the video does not revive them; changing the disputed joins can.
    accepted = [p["restart_key"] for p in (row.qc or {}).get("problems", [])
                if p.get("kind") == "restart_uncertain" and p.get("restart_key")]
    if accepted:
        plan = dict(row.edit_plan or {})
        second = dict(plan.get("second_listen") or {})
        second["accepted_restart_flags"] = sorted(set(second.get("accepted_restart_flags") or []) | set(accepted))
        row.edit_plan = {**plan, "second_listen": second}
    row.qc = {
        **(row.qc or {}),
        "state": "released",
        "held_line": reason,
        "line": (
            "You let this one through. Jennifer had held it: "
            + reason.removeprefix("Jennifer is holding this video: ")
        )[:500],
        "released_at": _utcnow().isoformat(),
    }
    row.status = "edited"
    row.status_detail = (row.qc or {}).get("render_detail") or "Edited and ready. You let it through Jennifer's check."
    db.add(
        RenderCheck(
            workspace_id=ws, upload_id=row.id, render_ref=row.render_ref, round=int((row.qc or {}).get("round") or 0),
            state="released", line=str(row.qc["line"])[:500], result={"held_line": reason},
        )
    )
    await db.commit()
    await db.refresh(row)
    start_draft_posts(row.id, ws)
    return upload_json(row)


# ---------------------------------------------------------------------------
# Jennifer's rules (3-Oct): "Every note to Jennifer becomes a rule applied to every next
# video; a Jennifer's rules page lists each rule with its source video; he can delete
# any rule."


@router.get("/editor-rules")
async def list_editor_rules(
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    return await editor_rules.list_rules(db, ws)


@router.delete("/editor-rules/{rule_id}")
async def delete_editor_rule(
    rule_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """Delete on the rules page: the rule is no longer applied. The row is kept."""
    row = await editor_rules.deactivate(db, ws, rule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="That rule is not here")
    await db.commit()
    return {"id": str(row.id), "active": False, "text": row.text}


async def _second_listen(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Hear again the stretches the first transcription may have got wrong (29-Sep).

    "and then that question, and then that question" came out once, Hebrew to the dogs
    came out as an English "A", and a false start vanished inside "Bring": the editor
    cannot remove what the transcript does not hold. Once per transcript; the words it
    changes are listed on the plan. A worker that does not answer leaves the transcript
    as it was (the edit goes on)."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        words = list(row.transcript or [])
        done = ((row.edit_plan or {}).get("second_listen") or {}).get("state") == "done"
        single_speaker = row.source != "agent_talk"
        src = row.storage_path
    url = settings.production_transcribe_ws_url
    if done or not url or not words or not is_word_level(words) or not src or not Path(src).exists():
        return
    main_language = _main_language(ws, words)
    wins = relisten.windows(words)
    heard: list[dict[str, Any] | None] = []
    failures = 0

    def said(res: dict[str, Any]) -> str:
        return " ".join(str(w.get("word") or "") for w in res.get("words") or []).strip()

    for n, win in enumerate(wins, 1):
        await _note(
            upload_id, ws, "proofreading",
            relisten.note_misheard(n, len(wins)),
        )
        if failures >= 3:
            heard.append(None)  # the worker is not answering: leave the rest as heard
            continue
        try:
            res = await media.transcribe_clip(
                src, win.start, win.end, ws_url=url, **_clip_language(ws), **_asr_hints(ws)
            )
            if relisten.checks_language(main_language) and not relisten.heard_in(res, main_language):
                he = await media.transcribe_clip(src, win.start, win.end, ws_url=url, language="he")
                res["hebrew"] = said(he)
                if len(win.utts) > 1:
                    # One verdict for the stretch would take English lines with the aside.
                    parts: list[dict[str, Any] | None] = []
                    for k, (a, b) in enumerate(relisten.utterance_clips(words, win), 1):
                        await _note(
                            upload_id, ws, "proofreading",
                            relisten.note_language(n, k, len(win.utts)),
                        )
                        try:
                            part = await media.transcribe_clip(src, a, b, ws_url=url)
                            if not relisten.heard_in(part, main_language):
                                part["hebrew"] = said(
                                    await media.transcribe_clip(src, a, b, ws_url=url, language="he")
                                )
                            parts.append(part)
                        except Exception:  # noqa: BLE001 - that line stays as first heard
                            failures += 1
                            parts.append(None)
                    res["parts"] = parts
            heard.append(res)
        except Exception:  # noqa: BLE001 - a second listen is a bonus, never a stop
            failures += 1
            heard.append(None)
    activity = await _speech_activity(src)
    new_words, report = relisten.merge(
        words, wins, heard, main_language=main_language,
        regions=activity.regions if activity is not None else None,
    )
    sounds: list[dict[str, Any]] = []
    restart_flags = []
    if activity is not None and main_language == "en":
        restarts = relisten.restart_windows(new_words, activity.regions) if single_speaker else []
        pairs = []
        for n, win in enumerate(restarts, 1):
            await _note(upload_id, ws, "proofreading",
                        relisten.note_restart(win.split_s, n, len(restarts)))
            pair = []
            for a, b in ((win.start, win.split_s), (win.split_s, win.end)):
                result = None
                if failures < 3:
                    try:
                        result = await media.transcribe_clip(src, a, b, ws_url=url, language="en")
                    except Exception:  # an unheard take never changes the transcript
                        failures += 1
                pair.append(result)
            pairs.append((pair[0], pair[1]))
        new_words, recovered = relisten.merge_restarts(new_words, restarts, pairs, activity.regions)
        report.extend(row for row in recovered if row["result"] == "more words")
        restart_flags = [row for row in recovered if row["result"] == "restart needs review"]
        leads = relisten.lead_candidates(
            new_words, activity.levels, activity.low_db, activity.high_db, activity.regions
        )

        async def hear(a: float, b: float, why: str) -> dict[str, Any] | None:
            nonlocal failures
            await _note(upload_id, ws, "proofreading", why)
            if failures >= 3:
                return None
            try:
                return await media.transcribe_clip(src, a, b, ws_url=url, language="en")
            except Exception:  # noqa: BLE001 - a second listen is a bonus, never a stop
                failures += 1
                return None

        cuts = await relisten.find_cuts(new_words, leads, hear)
        new_words, sounds = relisten.split_leading_sounds(new_words, cuts)
    changes = [r for r in report if r.get("result") != "same"]
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        if [w.get("text") for w in row.transcript or []] != [w.get("text") for w in words]:
            return  # he changed the words meanwhile; his version stands
        row.transcript = new_words
        plan = dict(row.edit_plan or {})
        # A worker that heard nothing leaves it to be tried again on the next edit.
        plan["second_listen"] = {
            "state": "done" if not wins or any(heard) else "unheard",
            "windows": len(wins), "heard": sum(1 for h in heard if h),
            "changes": changes, "sounds": sounds, "at": _utcnow().isoformat(),
            "restart_flags": restart_flags,
        }
        row.edit_plan = plan
        row.status_detail = (
            f"Listened again to {sum(1 for h in heard if h)} of {len(wins)} stretches: "
            f"{sum(1 for c in changes if c['result'] == 'more words')} came back with words the "
            f"first pass dropped, {sum(1 for c in changes if c['result'] == 'not English')} were not "
            f"English, {len(sounds)} sound{'s' if len(sounds) != 1 else ''} split off"
        )[:500]
        await s.commit()


async def _hear_to_the_end(upload_id: uuid.UUID, ws: uuid.UUID) -> int:
    """Hear the rest of the original when the transcript stopped short of it (27-Nov).

    A walk's transcript ended at 0:07 after its first line while the original ran on;
    every edit then kept 7 seconds, and Jennifer asked him to upload the walk again
    though it was on this server. The original's speech after the last word is heard
    in stretches (tail.unheard_stretches) and the words are added at their place.
    Returns how many words came back; 0 leaves the transcript and the card as they were.
    Never stops an edit: it runs inside every automatic edit and before every note, so a
    failure here (the audio unreadable, the database busy) is logged, the card is put back
    as it was and the edit goes on with the words it had."""
    before: tuple[str | None, str | None] | None = None
    try:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            before = (row.status, row.status_detail)
        return await _hear_to_the_end_once(upload_id, ws)
    except Exception:  # noqa: BLE001 - the edit goes on with the transcript it had
        import structlog

        structlog.get_logger().warning("production.hear_to_the_end_failed", upload=str(upload_id), exc_info=True)
        try:
            if before is not None:
                async with session_factory()() as s:
                    row = await _load(s, upload_id, ws)
                    if row.status == "proofreading" and (row.status, row.status_detail) != before:
                        row.status, row.status_detail = before
                        await s.commit()
        except Exception:  # noqa: BLE001 - the next step writes the card anyway
            pass
        return 0


async def _hear_to_the_end_once(upload_id: uuid.UUID, ws: uuid.UUID) -> int:
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        words = list(row.transcript or [])
        src, duration = row.storage_path, row.duration_s
        before = (row.status, row.status_detail)
        through = float(((row.edit_plan or {}).get("heard_to_end") or {}).get("through_s") or 0.0)
    url = settings.production_transcribe_ws_url
    if not url or not words or not src or not Path(src).exists():
        return 0
    activity = await _speech_activity(src)
    if activity is None:
        return 0
    stretches = tail.unheard_stretches(words, activity.regions, duration, through)
    if not stretches:
        return 0
    until = qc.clock(tail.heard_until(words))
    heard: list[tuple[float, float, dict[str, Any] | None]] = []
    failures = 0
    for n, (a, b) in enumerate(stretches, 1):
        if failures >= 3:
            break  # the worker is not answering: the next edit tries again
        await _note(
            upload_id, ws, "proofreading",
            f"The transcript stopped at {until}, before the end of the original. "
            f"Listening to the rest of the original recording ({n} of {len(stretches)})",
        )
        try:
            heard.append((a, b, await media.transcribe_clip(
                src, a, b, ws_url=url, **_clip_language(ws), **_asr_hints(ws)
            )))
        except Exception:  # noqa: BLE001 - an unheard stretch leaves the words as they were
            failures += 1
    added = tail.place(words, heard)
    fp = library_service.transcript_fingerprint
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        if fp(row.transcript) != fp(words):
            return 0  # he changed the words meanwhile; his version stands
        plan = dict(row.edit_plan or {})
        if heard:
            # Heard to here: these stretches are not heard again on the next edit.
            plan["heard_to_end"] = {
                **(plan.get("heard_to_end") or {}),
                "through_s": max(through, max(b for _a, b, _r in heard)),
                "heard_until": round(tail.heard_until(words), 3), "added": len(added),
                "stretches": len(stretches), "heard": len(heard), "at": _utcnow().isoformat(),
            }
            row.edit_plan = plan
        if not added:
            if row.status == "proofreading" and (row.status, row.status_detail) != before:
                row.status, row.status_detail = before  # nothing came back: as it was
            await s.commit()
            return 0
        row.transcript = words + added
        row.edit_plan = plan
        row.status_detail = (
            f"The first transcript stopped at {until}. Heard the rest of the original "
            f"recording: {len(added)} more words, to {qc.clock(tail.heard_until(added))}."
        )[:500]
        await s.commit()
    return len(added)


# 4-Oct review: one automatic edit per video at a time in this process. A second start of
# the same video (a tap racing the finish's own start, or a restart's resume) finds the
# first running and leaves it alone: one transcription, one review, one render.
_auto_editing: set[uuid.UUID] = set()


async def auto_edit(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Transcribe -> the editor's review -> plan -> render, for a session he just finished."""
    if upload_id in _auto_editing:
        return
    _auto_editing.add(upload_id)
    review_state = "skipped"
    cut_short = False
    try:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            row.job_ids = [j for j in row.job_ids or [] if j != AUTO_MARK] + [AUTO_MARK]
            has_words = bool(row.transcript)
            await s.commit()
        if not has_words:
            row = await _step(
                upload_id,
                ws,
                "transcribing",
                "Editing it for you: transcribing on this server",
                lambda attempt: _run_transcription(upload_id, ws, attempt),
            )
            if row.status != "transcribed":
                return  # failed / unavailable: the row already says why
        # 29-Oct: the laugh detector reads the recording while the second listen and the
        # review run, so the plan finds the answer waiting.
        _start_laughs(upload_id, ws)
        # 27-Nov: a transcript that stopped before the original did is heard to the end
        # first, so the edit is made from the whole recording.
        await _hear_to_the_end(upload_id, ws)
        await _second_listen(upload_id, ws)
        review_state = await _review(upload_id, ws, wait_timeout_s=REVIEW_FIRST_WAIT_S)
        row = await _plan_and_render(upload_id, ws)
        if row.status == "edited":
            start_draft_posts(upload_id, ws)
    except Exception as exc:  # noqa: BLE001 - lands on the row
        await _note(upload_id, ws, "failed", f"Automatic edit stopped: {str(exc)[:300]}. The recording is safe.")
    except asyncio.CancelledError:
        # 16-Dec (T-29665): a release restart cancels this edit on its way down. The
        # mark stays so the restart's resume carries the edit on; clearing it here left
        # a just-recorded take with no words, and it was offered for recording again.
        cut_short = True
        raise
    finally:
        # Let go of the video in this process before its mark is cleared: a start that
        # finds no mark then never finds this edit still holding it (it would skip, and
        # leave the mark it just wrote with nothing running).
        _auto_editing.discard(upload_id)
        if not cut_short:
            async with session_factory()() as s:
                row = await _load(s, upload_id, ws)
                row.job_ids = [j for j in row.job_ids or [] if j != AUTO_MARK]
                await s.commit()
    if review_state == "waiting":
        _spawn(_await_review(upload_id, ws))


def start_auto_edit(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    if settings.production_auto_edit:
        _spawn(auto_edit(upload_id, ws))


EDIT_REQUEST_ROUNDS = 2  # the words changed while it read: read once more, then ask him
REQUEST_JOINED = (
    "Added to your notes on this video: it is made with them, in one re-render, when you say make it."
)
REQUEST_WAITS_FOR_NOTES = (
    "Waiting: your notes on this video are being made into a new version first. "
    "This request is read after that, on the new version."
)
REQUEST_WORDS_MOVED = (
    "The words of this video changed twice while Jennifer was reading this request, "
    "so nothing was changed. Send it again."
)
REQUEST_NOTES_TOOK_TOO_LONG = (
    "Your notes on this video were still being made, so this request was not carried out. "
    "Send it again once the new version is ready."
)


def edit_request_key(request_id: uuid.UUID, prompt: str, system: str) -> str:
    """Everything the request's job reads is in its key, like _review_key: words that
    changed while it read are read again as a new job (1-Oct review), and a changed
    skill file or history is no longer refused by the queue as a reused key."""
    body = "\x1f".join([autoedit.EDIT_REQUEST_PROMPT_VERSION, system, prompt])
    return f"edit-request:{request_id}:{hashlib.sha256(body.encode()).hexdigest()[:24]}"


async def _load_request(s: AsyncSession, request_id: uuid.UUID, ws: uuid.UUID):
    from tce.models.editorial_workspace import EditingRequest

    query = select(EditingRequest).where(EditingRequest.id == request_id, EditingRequest.workspace_id == ws)
    return (await s.execute(query)).scalar_one_or_none()


async def _join_his_notes(s: AsyncSession, ws: uuid.UUID, req: Any) -> bool:
    """He is giving notes on this video: the request becomes one more of them (made with
    the others in one re-render) instead of re-rendering under his player."""
    sitting = await library_service.joinable_sitting(s, ws, req.upload_id)
    if sitting is None:
        return False
    await library_service.join_sitting(s, req, sitting)
    req.result = {"status": REQUEST_JOINED}
    await s.commit()
    return True


async def _request_gate(request_id: uuid.UUID, ws: uuid.UUID, upload_id: uuid.UUID, settle) -> str:
    """Before the request is read: "go"; "joined" when it became a note of the sitting he
    is giving notes in; "gone" when it is no longer to be carried out. While a sitting's
    notes are being made it waits for them (its words would be read before the batch
    changes them), then reads the video as it is after."""
    deadline = _utcnow() + timedelta(hours=settings.production_review_wait_h)
    said_waiting = False
    while True:
        async with session_factory()() as s:
            req = await _load_request(s, request_id, ws)
            if req is None or req.state not in ("open", "in_progress"):
                return "gone"
            if await library_service.working_sitting(s, ws, upload_id) is None:
                return "joined" if await _join_his_notes(s, ws, req) else "go"
        if _utcnow() >= deadline:
            await settle("needs_you", {"question": REQUEST_NOTES_TOOK_TOO_LONG})
            return "gone"
        if not said_waiting:
            await settle("in_progress", {"status": REQUEST_WAITS_FOR_NOTES})
            said_waiting = True
        await _sitting_recheck()


async def _sitting_recheck() -> None:
    """The pause between two looks at a sitting whose notes are being made."""
    await asyncio.sleep(SITTING_RECHECK_S)


async def _request_inputs(request_id: uuid.UUID, ws: uuid.UUID) -> dict[str, Any] | None:
    """What the request's job reads, in one snapshot."""
    from tce.models.editorial_workspace import EditingRequest

    async with session_factory()() as s:
        req = await _load_request(s, request_id, ws)
        if req is None or req.state not in ("open", "in_progress"):
            return None
        row = await _load(s, req.upload_id, ws)
        # One conversation per video (30-Sep: six notes about one "cou", each read as
        # new, got the same question back six times).
        earlier = (
            await s.execute(
                select(EditingRequest)
                .where(
                    EditingRequest.upload_id == row.id,
                    EditingRequest.workspace_id == ws,
                    EditingRequest.id != request_id,
                    EditingRequest.created_at <= req.created_at,
                    # 1-Oct review: a note given in a sitting that was never made (taken
                    # back, or still waiting for "make it") is not something he asked
                    # for; the voice test call drops one on a video every run.
                    EditingRequest.session_id.is_(None)
                    | EditingRequest.state.not_in(SITTING_NOTES_NEVER_MADE),
                )
                .order_by(EditingRequest.created_at)
            )
        ).scalars().all()
        return {
            "words": list(row.transcript or []),
            "keep": [list(r) for r in (row.edit_plan or {}).get("keep") or []],
            "kept": list((row.edit_plan or {}).get("words") or []),
            "laughs": laugh_rules.spans(row.edit_plan),
            "denoise": ((row.edit_plan or {}).get("overrides") or {}).get("denoise"),
            "top_caption": ((row.edit_plan or {}).get("overrides") or {}).get("top_caption"),
            "caption_gap_s": ((row.edit_plan or {}).get("overrides") or {}).get("caption_gap_s"),
            "speed": autoedit.speed_of((row.edit_plan or {}).get("overrides")),
            "context": await _script_context(s, ws, row),
            "speakers": await _speakers(row),
            "text": req.request,
            "scope": req.scope,
            "start_s": req.start_s,
            "end_s": req.end_s,
            "src": row.storage_path,
            "history": [
                {
                    "request": str(e.request),
                    "reply": str((e.result or {}).get("reply") or ""),
                    "question": str((e.result or {}).get("question") or ""),
                }
                for e in earlier[-12:]
            ],
        }


async def _apply_request(
    request_id: uuid.UUID,
    ws: uuid.UUID,
    upload_id: uuid.UUID,
    words: list[dict[str, Any]],
    change: tuple[list[dict[str, Any]], list[Any], list[Any], list[Any], list[Any], str | None, str | None],
    settle,
    result: dict[str, Any] | None = None,
) -> RecordingUpload | str:
    """Write what the request changes and render once, under the render lock. Returns
    the video as it ended, or "joined" (he is giving notes: it joined them), "gate" (a
    sitting's notes started being made: wait for them), "changed" (the words moved
    while it read: read them again).

    `result` (21-Oct): what the request will say when done, kept on it as "applied" the
    moment the change is written, so a restart during the render resumes the render
    instead of reading the note again (resume_applied_request)."""
    fixed, cut, restore, hold, trim, denoise, top = change
    fp = library_service.transcript_fingerprint
    async with _render_lock(upload_id):
        async with session_factory()() as s:
            if await library_service.working_sitting(s, ws, upload_id) is not None:
                return "gate"
            req = await _load_request(s, request_id, ws)
            if req is not None and await _join_his_notes(s, ws, req):
                return "joined"
            row = await _load(s, upload_id, ws)
            if fp(row.transcript) != fp(words):
                return "changed"
            if result is not None:
                result["before_render_ref"] = row.render_ref
            row.transcript = fixed
            plan = dict(row.edit_plan or {})
            plan["overrides"] = autoedit.merge_overrides(
                plan.get("overrides"), cut, restore, hold, trim, denoise, top,
                (result or {}).get("caption_gap_s"), (result or {}).get("caption_anchors"),
                speed=(result or {}).get("speed"),
            )
            row.edit_plan = plan
            if result is not None and req is not None:
                # The snapshot must survive a crash as one transaction with the changed plan.
                req.state = "in_progress"
                req.result = {"applied": result, "status": "Applying your changes and re-rendering"}
                req.updated_at = _utcnow()
            await s.commit()
        await settle(
            "in_progress",
            {"status": "Applying your changes and re-rendering", **({"applied": result} if result else {})},
        )
        return await _plan_and_render_locked(upload_id, ws)


# A request whose change was written but whose render a restart cut short (21-Oct).
RESUME_WAIT_S = LEASE_TTL_S + 60  # the dead render's lease runs out within LEASE_TTL_S
RESUME_POLL_S = 10.0


async def _render_applied(upload_id: uuid.UUID, ws: uuid.UUID) -> RecordingUpload:
    """Render the saved plan again once the dead render has let go of the video.

    At startup the killed render still holds a fresh lease, so the video reads
    "rendering" until the lease runs out and the sweep marks it interrupted; wait for
    that (checking ourselves), then plan and render under the render lock."""
    waited = 0.0
    while True:
        async with session_factory()() as s:
            await reconcile_interrupted_uploads(s, ws)
            row = await _load(s, upload_id, ws)
            busy = row.status in BUSY_STATUSES
        if not busy or waited >= RESUME_WAIT_S:
            break
        await asyncio.sleep(RESUME_POLL_S)
        waited += RESUME_POLL_S
    async with _render_lock(upload_id):
        return await _plan_and_render_locked(upload_id, ws)


async def run_edit_request(request_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Carry out one editing request on the subscription, or ask one question.

    1-Oct review: a request read the words, waited on the worker, then wrote back words
    fixed from that old copy (undoing a batch's fixes made meanwhile) and rendered under
    a sitting. Now: while he is giving notes on the video it joins them as one more note;
    while a sitting's notes are being made it waits, then reads the new words; and it
    writes only under the render lock, only over the words it read (changed: it reads
    them again as a new job). While it runs, notes cannot be opened (upload_busy).
    """
    from tce.llm import LLMUnavailable

    upload_id: uuid.UUID | None = None

    async def settle(state: str, result: dict[str, Any]) -> None:
        async with session_factory()() as s:
            req = await _load_request(s, request_id, ws)
            if req is None:
                return
            req.state = state
            req.result = result
            req.updated_at = _utcnow()
            if state in ("done", "needs_you", "rejected"):
                req.resolved_at = _utcnow()
            await s.commit()
        if upload_id is not None and state == "in_progress" and result.get("status"):
            _request_running(upload_id, request_id, str(result["status"]))

    try:
        async with session_factory()() as s:
            req = await _load_request(s, request_id, ws)
            if req is None or req.state not in ("open", "in_progress"):
                return
            upload_id = req.upload_id
            applied = (req.result or {}).get("applied") if req.state == "in_progress" else None
        if isinstance(applied, dict):
            # 21-Oct: the change was written and a restart cut its render short. Reading
            # the note again would find the change already there and call it done with
            # no new video; render it, and answer with what it said the first time.
            _request_running(upload_id, request_id, "Re-rendering your change after a restart")
            await settle("in_progress", {"status": "Re-rendering your change after a restart", "applied": applied})
            row = await _render_applied(upload_id, ws)
            await _finish_request(request_id, ws, upload_id, row, applied, settle)
            return
        _request_running(upload_id, request_id, "Reading your request on the subscription")
        moved = 0
        heard_whole = False
        while True:
            if await _request_gate(request_id, ws, upload_id, settle) != "go":
                return
            got = await _request_inputs(request_id, ws)
            if got is None:
                return
            words, keep = got["words"], got["keep"]
            if not words or not keep:
                await settle("open", {"status": "Waiting: this recording is not edited yet."})
                return
            if not heard_whole:
                # 27-Nov: "edit the original again, we need the full video" was answered
                # with "upload it again": her transcript stopped at 0:07, the original
                # did not. The rest is heard from the original on this server and the
                # whole video edited, then the note is read against all of it.
                heard_whole = True
                if await _hear_to_the_end(upload_id, ws):
                    status = ("The transcript had stopped early: heard the rest of the original "
                              "recording, editing the whole video, then reading your request")
                    _request_running(upload_id, request_id, status)
                    await settle("in_progress", {"status": status})
                    await auto_edit(upload_id, ws)
                    continue
            await settle("in_progress", {"status": "Reading your request on the subscription"})
            marks = await word_marks_for(got["src"], words, keep)
            prompt = autoedit.edit_request_prompt(
                words, keep, got["context"], got["text"], scope=got["scope"], start_s=got["start_s"],
                end_s=got["end_s"], kept=got["kept"], marks=marks, history=got["history"],
                speakers=got.get("speakers"), denoise_now=got.get("denoise"),
                top_caption_now=got.get("top_caption"), laughs=got.get("laughs"),
                speed_now=got.get("speed"),
            )
            system = autoedit.edit_request_system(await _persona(ws))
            try:
                answer = await _ask(
                    autoedit.EDIT_REQUEST_JOB, prompt, system, autoedit.EDIT_REQUEST_SCHEMA, ws,
                    edit_request_key(request_id, prompt, system),
                    prompt_version=autoedit.EDIT_REQUEST_PROMPT_VERSION,
                )
            except LLMUnavailable as exc:
                await settle("in_progress", {"status": f"Waiting for the subscription worker ({exc.status})"})
                return
            out = answer.structured or {}
            if out.get("needs_you"):
                await settle(
                    "needs_you",
                    {"reply": str(out.get("reply") or ""), "question": str(out.get("question") or "")},
                )
                return
            fixed, applied = autoedit.apply_corrections(words, out.get("corrections") or [])
            cut = autoedit.word_ranges(words, out.get("cut") or [])
            restore = autoedit.word_ranges(words, out.get("restore") or [])
            hold = autoedit.word_holds(words, out.get("hold") or [])
            trim, _bad_trim = autoedit.word_trims(words, out.get("trim") or [], keep, got["kept"])
            denoise = autoedit.noise_change(got.get("denoise"), out.get("denoise"))
            top = autoedit.top_caption_change(got.get("top_caption"), out.get("top_caption"))
            gap = autoedit.caption_gap_change(got.get("caption_gap_s"), out.get("caption_gap"))
            speed = autoedit.speed_change(got.get("speed"), out.get("speed"))
            if gap is not None and not is_word_level(words):
                await settle("needs_you", {"question": autoedit.CAPTION_WORD_TIMES_NEEDED})
                return
            anchors, bad_anchors = autoedit.caption_anchor_changes(words, out.get("caption_anchor"), keep, got["kept"])
            if bad_anchors:
                await settle("needs_you", {"question": ". ".join(bad_anchors)})
                return
            looks = top is not None or gap is not None or bool(anchors) or speed is not None
            if not (applied or cut or restore or hold or trim or denoise or looks) and str(out.get("reply") or "").strip():
                # An answer, not a change (30-Sep: "the phone cut the 's' off 'course'; no
                # cut can bring it back" is the whole answer, not a question back to him).
                state, response = _reply_without_change(got["text"], str(out["reply"]), answer.model)
                if state == "needs_you":
                    async with session_factory()() as s:
                        current = await _load(s, upload_id, ws)
                        at = got.get("start_s") if got.get("start_s") is not None else delivery.request_moment(got["text"])
                        response["delivery"] = _unmade_receipt(current, at, response["question"])
                await settle(state, response)
                return
            if not (applied or cut or restore or hold or trim or denoise or looks):
                await settle(
                    "needs_you",
                    {
                        "reply": str(out.get("reply") or ""),
                        "question": "I could not turn that into a change to the video. "
                        "What exactly should change, and roughly where?",
                    },
                )
                return
            result = {
                "reply": str(out.get("reply") or "Done."),
                "corrections": [{"heard": c["heard"], "replacement": c["replacement"]} for c in applied],
                "cut": cut,
                "restore": restore,
                "hold": hold,
                "trim": trim,
                "denoise": denoise,
                "top_caption": top,
                "caption_gap_s": gap,
                "caption_anchors": anchors,
                "speed": speed,
                "file": f"/api/v1/production/uploads/{upload_id}/edited",
                "correction_targets": delivery.correction_targets(words, applied),
                "restore_words": delivery.restored_words(words, restore),
                "edit_s": got.get("start_s") if got.get("start_s") is not None else delivery.request_moment(got["text"]),
                "caption_only": delivery.caption_only(got["text"]),
                "model": answer.model,
            }
            row = await _apply_request(
                request_id, ws, upload_id, words, (fixed, cut, restore, hold, trim, denoise, top), settle,
                result,
            )
            if row == "joined":
                return
            if row == "gate":
                continue  # a sitting's notes are being made: wait for them, then read again
            if row == "changed":
                moved += 1
                if moved >= EDIT_REQUEST_ROUNDS:
                    await settle("needs_you", {"reply": str(out.get("reply") or ""), "question": REQUEST_WORDS_MOVED})
                    return
                continue
            break
        await _finish_request(request_id, ws, upload_id, row, result, settle)
    except Exception as exc:  # noqa: BLE001 - lands on the request
        # A change already written stays marked, so the retry renders it (21-Oct).
        async with session_factory()() as s:
            req = await _load_request(s, request_id, ws)
            kept = (req.result or {}).get("applied") if req is not None else None
        await settle(
            "in_progress",
            {"status": f"Stopped with an error; it retries on restart: {str(exc)[:300]}",
             **({"applied": kept} if isinstance(kept, dict) else {})},
        )
    finally:
        _request_stopped(request_id)


def _reply_without_change(request: str, reply: str, model: str | None):
    result = {"reply": reply, "changed": False, "model": model}
    if delivery.requires_change(request):
        detail = " ".join(request.split())[:125]
        return "needs_you", {**result, "question": f"I could not apply “{detail}”. Which part should change?"}
    return "done", result


def _unmade_receipt(row, edit_s, question):
    playable = bool(row.edited_path and Path(row.edited_path).is_file())
    duration = sum(b - a for a, b in row.rendered_keep or []) if playable else None
    return delivery.unresolved(question, row.render_ref, delivery.clip(edit_s, duration))


async def _delivery_evidence(row, ws, *, outcomes):
    """Read the published MP4, joined to its rendering data by version and file identity."""
    file = Path(row.edited_path) if row.edited_path else None
    if file is None or not file.is_file():
        return {}
    try:
        stamp = file.stat()
        data = _read_render_sidecar(file)
        if (not row.render_ref or row.render_ref != data.get("render_ref")
                or data.get("keep") != row.rendered_keep or stamp.st_size != data.get("file_size")
                or stamp.st_mtime_ns != data.get("file_mtime_ns")):
            return {}
        duration = await media.probe_duration(file)
        if not duration:
            return {}
        heard = data.get("delivered_audio_words")
        if not heard and any(_speech_needed(o) for o in outcomes):
            heard, _ = await _qc_listen(file, duration, ws)
        evidence = {**data, "duration": duration, "heard": heard}
        if any(o.get("cut") for o in outcomes) and media.ffmpeg_path():
            evidence["levels"] = await tightcut.measure_levels(str(file), media.ffmpeg_path())
        evidence["visible"] = await delivery.read_samples(file, evidence, outcomes, workspace_language(ws))
        after = file.stat()
        if (after.st_ino, after.st_size, after.st_mtime_ns) != (stamp.st_ino, stamp.st_size, stamp.st_mtime_ns):
            return {}
        return evidence
    except (OSError, RuntimeError, ValueError):
        return {}


def _speech_needed(outcome):
    return bool(outcome.get("corrections") and not outcome.get("caption_only")) or any(
        outcome.get(k) for k in ("restore", "cut", "trim", "hold")
    )


async def _finish_request(
    request_id: uuid.UUID, ws: uuid.UUID, upload_id: uuid.UUID, row: RecordingUpload,
    result: dict[str, Any], settle,
) -> None:
    """Close a changed note only with evidence from its newly delivered MP4."""
    held = library_service.qc_hold(row)
    if row.status == "edited" or held:
        evidence = await _delivery_evidence(row, ws, outcomes=[result])
        receipt = delivery.verify(
            result, evidence, before_ref=result.get("before_render_ref"), source_s=None, edit_s=result.get("edit_s"),
        )
        if "before_render_ref" not in result:
            receipt = _unmade_receipt(row, result.get("edit_s"), "I could not verify which version preceded this change. Does this edit contain your correction?")
        if receipt["state"] != "verified" and not receipt.get("render_ref"):
            receipt = _unmade_receipt(row, result.get("edit_s"), receipt["question"])
        final = {**result, "delivery": receipt}
        if held:
            final["held"] = held
        if receipt["state"] == "verified":
            await settle("done", final)
            start_rule_learning(ws, upload_id, [request_id])
        else:
            await settle("needs_you", {**final, "question": receipt["question"]})
    else:
        await settle("needs_you", {**result, "question": f"The re-render stopped: {row.status_detail}"})


def start_edit_request(request_id: uuid.UUID, ws: uuid.UUID, upload_id: uuid.UUID | None = None) -> None:
    """Carry the request out now. With `upload_id` the video counts as busy from this
    moment, before the task first runs, so notes cannot open in between."""
    if settings.production_auto_edit:
        if upload_id is not None:
            _request_running(upload_id, request_id, "Reading your request on the subscription")
        _spawn(run_edit_request(request_id, ws))


# ---------------------------------------------------------------------------
# Talk to the editor (30-Sep): a sitting's notes in one job, then one render.
# "Collect all notes, one re-render at the end." The sitting's state is its lock on
# the video: thinking and rendering hold the gates that stop other renders, so every
# path out of them ends in done, needs_you, failed, or back to open with the notes kept.

TALK_ASK_WAIT_S = 60.0  # one wait on the worker before the sitting says where it stands
TALK_WORKER_RETRY_S = 30.0  # the worker is away: ask again this often
TALK_MAX_ASKS = 2  # the words changed while it read: read once more, then hand the notes back


def talk_key(session_id: uuid.UUID, prompt: str, system: str, attempt: int = 0) -> str:
    """Everything the batch reads is in its key, like _review_key: a changed skill file,
    note or transcript is a new job instead of the queue refusing a reused key.

    `attempt` counts his "make it" taps on the sitting (1-Oct review): after a failed job
    (an expired worker login is never re-queued) the same notes tapped again are a new
    job, not the failed one for ever. The worker-away wait and a restart keep the key."""
    parts = [autoedit.EDIT_BATCH_PROMPT_VERSION, system, prompt]
    if attempt > 1:
        parts.append(f"attempt {attempt}")
    body = "\x1f".join(parts)
    return f"edit-batch:{session_id}:{hashlib.sha256(body.encode()).hexdigest()[:24]}"


def talk_tokens(count: int) -> int:
    """Room for every note's answer: the request job's 2000 is sized for one."""
    return min(8000, 1500 + 600 * count)


async def _load_sitting(s: AsyncSession, session_id: uuid.UUID, ws: uuid.UUID):
    from tce.models.editorial_workspace import EditSession

    query = select(EditSession).where(EditSession.id == session_id, EditSession.workspace_id == ws)
    return (await s.execute(query)).scalar_one_or_none()


async def _talk_status(session_id: uuid.UUID, ws: uuid.UUID, status: str, **fields: Any) -> None:
    """What the batch is doing right now, on the sitting the sheet polls (3-second rule)."""
    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None:
            return
        sitting.result = {**(sitting.result or {}), "status": status[:500]}
        for name, value in fields.items():
            setattr(sitting, name, value)
        await s.commit()


async def _hand_back(session_id: uuid.UUID, ws: uuid.UUID, status: str) -> None:
    """Nothing was changed: the sitting takes notes again with every note as it was."""
    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or sitting.state != "thinking":
            return
        sitting.state = "open"
        sitting.submitted_at = None
        sitting.result = {**(sitting.result or {}), "status": status[:500]}
        await s.commit()


def _talk_note(note: Any) -> dict[str, Any]:
    """One note as the batch prompt reads it."""
    where = None
    if note.scope == "timestamp" and note.start_s is not None and note.end_s is not None:
        where = f"{library_service.clock(note.start_s)} to {library_service.clock(note.end_s)} in the edit"
    elif note.scope == "section" and note.section_ref:
        where = str(note.section_ref)
    return {
        "said": note.request or "",
        "understood": note.understood or "",
        "edit_s": note.start_s if note.scope == "moment" else None,
        "where": where,
        "source_s": note.source_s,
    }


def _history_row(req: Any) -> dict[str, Any]:
    result = req.result or {}
    where = None
    if req.scope == "moment" and req.start_s is not None:
        where = f"At {library_service.clock(req.start_s)}"
    return {
        "request": (req.request or "").strip() or (req.understood or ""),
        "where": where,
        "reply": str(result.get("reply") or ""),
        "question": str(result.get("question") or ""),
        "undone": bool(result.get("undone_at")),
    }


async def _talk_inputs(session_id: uuid.UUID, ws: uuid.UUID) -> dict[str, Any] | None:
    """What the batch reads, in one snapshot: the notes he heard read back, in his order,
    the transcript and plan, the script, and what came of earlier notes on the video."""
    from tce.models.editorial_workspace import EditingRequest

    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or sitting.state != "thinking":
            return None
        row = await _load(s, sitting.upload_id, ws)
        heard_ids = [str(i) for i in (sitting.result or {}).get("notes") or []]
        by_id = {
            str(r.id): r
            for r in (
                await s.execute(
                    select(EditingRequest).where(
                        EditingRequest.workspace_id == ws, EditingRequest.session_id == sitting.id
                    )
                )
            ).scalars()
        }
        waiting = library_service.WAITING_NOTE_STATES
        notes = [by_id[i] for i in heard_ids if i in by_id and by_id[i].state in waiting]
        earlier = (
            await s.execute(
                select(EditingRequest)
                .where(
                    EditingRequest.workspace_id == ws,
                    EditingRequest.upload_id == row.id,
                    EditingRequest.state.in_(("done", "needs_you")),
                )
                .order_by(EditingRequest.created_at)
            )
        ).scalars().all()
        plan = row.edit_plan or {}
        # 1-Oct review: the notes were given on the file he watched, so the editor reads
        # them against that file's keep, never a plan that moved on since (an uncut
        # render, a blocked re-plan, a failed render). The plan's word times only while
        # the plan is still that edit, the same rule as the moment.
        watched = [list(r) for r in sitting.keep_snapshot or []]
        plan_keep = [list(r) for r in plan.get("keep") or []]
        keep = watched or plan_keep
        kept = library_service.watched_plan_words(plan, keep)
        return {
            "upload_id": row.id,
            "words": list(row.transcript or []),
            "keep": keep,
            "kept": kept or [],
            "laughs": laugh_rules.spans(plan),
            "denoise": (plan.get("overrides") or {}).get("denoise"),
            "top_caption": (plan.get("overrides") or {}).get("top_caption"),
            "speed": autoedit.speed_of(plan.get("overrides")),
            "plan_moved": bool(watched) and bool(plan_keep) and kept is None,
            "context": await _script_context(s, ws, row),
            "speakers": await _speakers(row),
            "src": row.storage_path,
            "note_ids": [n.id for n in notes],
            "notes": [_talk_note(n) for n in notes],
            "history": [_history_row(e) for e in earlier if e.session_id != sitting.id][-12:],
            "submitted_at": sitting.submitted_at,
            "attempt": int((sitting.result or {}).get("attempt") or 0),
            # An earlier re-edit's cut waits for his eyes: a re-plan would stop on it again.
            "waits": library_service.edit_waits_for_him(row),
        }


async def _ask_for_notes(
    session_id: uuid.UUID, ws: uuid.UUID, got: dict[str, Any], prompt: str, system: str, key: str
):
    """The one Opus job. While the worker is away the sitting says so and asks again
    (the queued job is reused, never asked twice) until production_review_wait_h after
    he said make it. Any other refusal hands the notes back unchanged. None when the
    notes were handed back."""
    from tce.llm import LLMUnavailable
    from tce.llm.queue import QueueError

    count = len(got["notes"])
    reading = f"Reading your {count} note{'s' if count != 1 else ''} on the subscription"
    deadline = (got["submitted_at"] or _utcnow()) + timedelta(hours=settings.production_review_wait_h)
    while True:
        try:
            return await _ask(
                autoedit.EDIT_BATCH_JOB, prompt, system, autoedit.EDIT_BATCH_SCHEMA, ws, key,
                wait_timeout_s=TALK_ASK_WAIT_S, prompt_version=autoedit.EDIT_BATCH_PROMPT_VERSION,
                max_tokens=talk_tokens(count), requeue_failed=True,
            )
        except LLMUnavailable as exc:
            if exc.status in ("timeout", "waiting_capacity") and _utcnow() < deadline:
                # A worker holding the job is reading it; otherwise nobody has picked it up.
                leased = "still leased" in str(exc.detail or "")
                away = f"Waiting for the subscription worker ({exc.status})"
                await _talk_status(session_id, ws, reading if leased else away)
                await asyncio.sleep(TALK_WORKER_RETRY_S)
                continue
            waited = exc.status in ("timeout", "waiting_capacity")
            await _hand_back(
                session_id,
                ws,
                (
                    f"Jennifer did not answer within {settings.production_review_wait_h:.0f} hours"
                    if waited
                    else f"Jennifer could not read the notes ({exc.status})"
                )
                + ". Your notes are kept and nothing was changed; make the new version again.",
            )
            return None
        except QueueError as exc:
            await _hand_back(
                session_id,
                ws,
                f"Jennifer could not read the notes ({exc.__class__.__name__}). Your notes are kept "
                "and nothing was changed; make the new version again.",
            )
            return None


async def _apply_notes(
    session_id: uuid.UUID, ws: uuid.UUID, got: dict[str, Any], answer: Any
) -> tuple[list[dict[str, Any]], dict[str, Any], str, str | None] | bool | None:
    """Write what the answer changes, under the render lock. Returns the edit as it was
    (for restore_if_blocked) when there is something to render, False when there is
    nothing to render, None when the words changed while the editor read (ask again)."""
    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or sitting.state != "thinking":
            return False
        row = await _load(s, got["upload_id"], ws)
        if library_service.transcript_fingerprint(row.transcript) != library_service.transcript_fingerprint(
            got["words"]
        ):
            return None
        plan = dict(row.edit_plan or {})
        batch = autoedit.apply_batch(
            got["words"], plan.get("overrides"), answer.structured or {}, len(got["notes"]),
            keep=got.get("keep"), kept=got.get("kept"),
        )
        if any(backdrop_config.local.background_request(n.get("said", "")) for n in got["notes"]):
            watched = _read_render_sidecar(row.edited_path) if row.edited_path else {}
            matching = watched.get("render_ref") == sitting.render_ref == row.render_ref
            backdrop_config.local.apply_scene_notes(batch, got["notes"], (watched.get("backdrop") or {}) if matching else {})
        outcomes = [
            {**o, "id": str(nid), "caption_only": delivery.caption_only(note["said"])}
            for o, nid, note in zip(batch["notes"], got["note_ids"], got["notes"], strict=True)
        ]
        result = {
            **(sitting.result or {}),
            "outcomes": outcomes,
            "model": answer.model,
            "batch_summary": batch["summary"],
        }
        snapshot = None
        if batch["changed"]:
            snapshot = (list(row.transcript or []), dict(row.edit_plan or {}), row.status, row.status_detail)
            # For undo: the edit as it was, and a fingerprint of what this batch wrote, so
            # going back never undoes a later change.
            sitting.before = {
                "transcript": snapshot[0],
                "overrides": plan.get("overrides"),
                "plan": snapshot[1],
                "render_ref": row.render_ref,
                "status": row.status,
                "status_detail": row.status_detail,
                "after": library_service.transcript_fingerprint(batch["words"]),
                "after_overrides": batch["overrides"],
                "at": _utcnow().isoformat(),
            }
            row.transcript = batch["words"]
            plan["overrides"] = batch["overrides"]
            row.edit_plan = plan
            sitting.state = "rendering"
            result["status"] = "Applying your notes, then cutting and burning in your captions"
        sitting.result = result
        await s.commit()
    return snapshot if snapshot is not None else False


def _note_outcome(
    o: dict[str, Any], stop: str | None, file_url: str | None, model: str | None
) -> tuple[str, dict[str, Any]]:
    """A note's final state and result, from what the batch did with it."""
    base: dict[str, Any] = {"note": o.get("note"), "reply": str(o.get("reply") or ""), "model": model}
    if o.get("skipped"):
        base["skipped"] = list(o["skipped"])
    kind = o.get("outcome")
    if kind == "change":
        res = {
            **base,
            "reply": base["reply"] or "Done.",
            "corrections": o.get("corrections") or [],
            "cut": o.get("cut") or [],
            "restore": o.get("restore") or [],
            "hold": o.get("hold") or [],
            "trim": o.get("trim") or [],
            "denoise": o.get("denoise"),
            "top_caption": o.get("top_caption"),
            "caption_gap_s": o.get("caption_gap_s"),
            "caption_anchors": o.get("caption_anchors") or [],
            "speed": o.get("speed"),
            **({"backdrop_scene": o["backdrop_scene"]} if o.get("backdrop_scene") else {}),
            "file": file_url,
        }
        if stop:
            return "needs_you", {**res, "question": f"The re-render stopped: {stop}"}
        return "done", res
    if kind == "answer":
        return "done", {**base, "changed": False}
    return "needs_you", {**base, "question": str(o.get("question") or autoedit.UNCLEAR_QUESTION)}


async def _settle_talk(session_id: uuid.UUID, ws: uuid.UUID, *, stopped: str | None = None) -> None:
    """Every note of the batch ends done or needs_you, and the sitting ends with the
    render he now has. `stopped` says why the render never ran (an error)."""
    from tce.models.editorial_workspace import EditingRequest

    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or sitting.state not in library_service.SITTING_WORKING_STATES:
            return
        row = await _load(s, sitting.upload_id, ws)
        result = dict(sitting.result or {})
        outcomes = list(result.get("outcomes") or [])
        before = dict(sitting.before or {})
        fp = library_service.transcript_fingerprint
        new_render = _rendered_since(row, before.get("render_ref"))
        rendered = bool(before) and stopped is None and new_render
        # 3-Oct: the new version exists, and Jennifer is holding it for something her
        # check found. His notes were made; her line says what she is holding it for.
        held = library_service.qc_hold(row) if rendered else None
        stop = None
        if before and not rendered:
            stop = stopped or row.status_detail or "the render did not finish"
            put_back = fp(row.transcript) == fp(before.get("transcript"))
            if put_back and (row.edit_plan or {}).get("overrides") == before.get("overrides"):
                sitting.before = None  # the edit he had was put back: nothing to undo
        file_url = library_service.edit_file_url(row, row.render_ref)
        notes = {
            str(n.id): n
            for n in (
                await s.execute(
                    select(EditingRequest).where(
                        EditingRequest.workspace_id == ws, EditingRequest.session_id == sitting.id
                    )
                )
            ).scalars()
        }
        changes = [o for o in outcomes if o.get("outcome") == "change"]
        evidence = {}
        if rendered and changes:
            await s.commit()  # The media check can outlast a database idle-transaction timeout.
            evidence = await _delivery_evidence(row, ws, outcomes=changes)
        now = _utcnow()
        needs = 0
        applied: list[uuid.UUID] = []  # notes that changed the video: what she learns from
        for o in outcomes:
            note = notes.get(str(o.get("id")))
            if note is None:
                continue
            state, res = _note_outcome(o, stop, file_url, result.get("model"))
            if o.get("outcome") == "change" and not stop:
                receipt = delivery.verify(o, evidence, before_ref=before.get("render_ref"),
                                          source_s=note.source_s, edit_s=note.start_s)
                if not receipt.get("render_ref"):
                    at = note.start_s if note.start_s is not None else delivery.request_moment(note.request)
                    receipt = _unmade_receipt(row, at, receipt["question"])
                res["delivery"] = receipt
                if receipt["state"] == "verified" and o.get("backdrop_range"):
                    a, b = o["backdrop_range"]
                    res["reply"] = f"Replaced the background from {a:g}s to {b:g}s."
                if receipt["state"] != "verified":
                    state = "needs_you"
                    res["question"] = receipt["question"]
            elif o.get("outcome") == "answer":
                state, reply = _reply_without_change(note.request or "", res["reply"], result.get("model"))
                res.update(reply)
                if state == "needs_you":
                    at = note.start_s if note.start_s is not None else delivery.request_moment(note.request)
                    res["delivery"] = _unmade_receipt(row, at, res["question"])
            note.state, note.result = state, res
            note.updated_at = note.resolved_at = now
            needs += state == "needs_you"
            if state == "done" and rendered and o.get("outcome") == "change":
                applied.append(note.id)
        notes_said = f"{len(outcomes)} note{'s' if len(outcomes) != 1 else ''}"
        waiting = f" {needs} of them need{'s' if needs == 1 else ''} you." if needs else ""
        if stop:
            status = f"The re-render stopped: {stop}"
        elif rendered:
            status = f"New version made from your {notes_said}.{waiting}" + (f" {held}" if held else "")
        else:
            status = f"Nothing in the video needed changing for your {notes_said}.{waiting}"
        if rendered:
            sitting.render_ref = row.render_ref
            sitting.keep_snapshot = [list(r) for r in row.rendered_keep or []]
        result["read_back"] = result.get("read_back") or sitting.summary
        result["status"] = status[:500]
        result["render_ref"] = row.render_ref
        sitting.summary = status if needs else result.get("batch_summary") or status
        sitting.result = result
        sitting.state = "needs_you" if needs else "done"
        sitting.finished_at = now
        upload_id = sitting.upload_id
        await s.commit()
    if applied:
        # 3-Oct: every note that was applied teaches Jennifer, or is only about this video.
        start_rule_learning(ws, upload_id, applied)


async def _render_notes_locked(session_id: uuid.UUID, ws: uuid.UUID, upload_id: uuid.UUID) -> None:
    """The one render of a batch whose notes are written (the render lock held). After a
    restart the render may have finished already: then only the notes are settled."""
    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or sitting.state != "rendering":
            return
        before = dict(sitting.before or {})
        row = await _load(s, upload_id, ws)
        finished = _rendered_since(row, before.get("render_ref"))
    if before and not finished:
        await _talk_status(session_id, ws, "Cutting and burning in your captions")
        await _plan_and_render_locked(
            upload_id,
            ws,
            restore_if_blocked=(
                list(before.get("transcript") or []),
                dict(before.get("plan") or {}),
                str(before.get("status") or "edited"),
                before.get("status_detail"),
            ),
            blocked_by="notes",
        )
    await _settle_talk(session_id, ws)


async def run_talk_session(session_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Every note of a sitting in one job, then one render (talk to the editor, step 4).

    One Opus job on the subscription reads every note against one transcript snapshot;
    under the render lock the words are compared with that snapshot (changed: ask once
    more with a new key), then everything the notes change is written and the video is
    planned and rendered ONCE. A plan the meaning check blocks leaves the edit he has.
    Every note then ends done or needs_you, and the sitting ends with the new render.
    Restart-safe: a thinking sitting asks again (the same key reuses the job), a
    rendering one only renders and settles.
    """
    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        state = sitting.state if sitting is not None else None
        upload_id = sitting.upload_id if sitting is not None else None
    if state not in library_service.SITTING_WORKING_STATES or upload_id is None:
        return
    try:
        if state == "rendering":
            async with _render_lock(upload_id):
                await _render_notes_locked(session_id, ws, upload_id)
            return
        if not await _first_edit_for_notes(session_id, ws, upload_id):
            return
        for _ask_round in range(TALK_MAX_ASKS):
            got = await _talk_inputs(session_id, ws)
            if got is None:
                return
            if not got["notes"]:
                await _hand_back(session_id, ws, "None of these notes has words yet. Nothing was changed.")
                return
            if got["waits"]:
                # 1-Oct final review: re-planned with an earlier re-edit's blocked cut still
                # in, the batch stopped on that cut, threw the notes' changes away and
                # blamed his notes. Handed back before any job is spent, saying whose cut.
                await _hand_back(session_id, ws, got["waits"])
                return
            if not got["words"] or not got["keep"]:
                await _hand_back(
                    session_id,
                    ws,
                    "This video has no edit to change right now. Your notes are kept and nothing was changed.",
                )
                return
            local_redo = all(backdrop_config.local.simple_redo(n.get("said", "")) for n in got["notes"])
            if local_redo:
                from types import SimpleNamespace

                answer = SimpleNamespace(model="local-new-places", structured={"notes": [
                    {"note": i, "reply": "Checking the background at your pinned moment."}
                    for i in range(1, len(got["notes"]) + 1)]})
            else:
                marks = await word_marks_for(got["src"], got["words"], got["keep"])
                prompt = autoedit.edit_batch_prompt(
                    got["words"], got["keep"], got["context"], got["notes"],
                    kept=got["kept"], marks=marks, history=got["history"], plan_moved=got["plan_moved"],
                    speakers=got.get("speakers"), denoise_now=got.get("denoise"),
                    top_caption_now=got.get("top_caption"), laughs=got.get("laughs"),
                    speed_now=got.get("speed"),
                )
                system = autoedit.edit_batch_system(await _persona(ws))
                key = talk_key(session_id, prompt, system, got["attempt"])
                count = len(got["notes"])
                reading = f"Reading your {count} note{'s' if count != 1 else ''} on the subscription"
                await _talk_status(session_id, ws, reading, llm_key=key)
                answer = await _ask_for_notes(session_id, ws, got, prompt, system, key)
                if answer is None:
                    return
            async with _render_lock(upload_id):
                applied = await _apply_notes(session_id, ws, got, answer)
                if applied is None:
                    continue  # he or another step changed the words while it read
                if applied:
                    await _render_notes_locked(session_id, ws, upload_id)
                else:
                    await _settle_talk(session_id, ws)
            return
        await _hand_back(
            session_id,
            ws,
            "The words of this video changed twice while Jennifer was reading your notes. "
            "Your notes are kept and nothing was changed; make the new version again.",
        )
    except Exception as exc:  # noqa: BLE001 - lands on the sitting, never only in a log
        async with session_factory()() as s:
            sitting = await _load_sitting(s, session_id, ws)
            state = sitting.state if sitting is not None else None
        if state == "thinking":
            await _hand_back(
                session_id,
                ws,
                f"Stopped with an error before anything changed: {str(exc)[:300]}. Your notes are kept; "
                "make the new version again.",
            )
        elif state == "rendering":
            await _settle_talk(session_id, ws, stopped=f"Stopped with an error: {str(exc)[:300]}")


TALK_FIRST_EDIT = library_service.FIRST_EDIT_FOR_NOTES


async def _first_edit_for_notes(session_id: uuid.UUID, ws: uuid.UUID, upload_id: uuid.UUID) -> bool:
    """19-Oct: notes given over the original of a video with no edit yet. Jennifer makes
    her normal first edit (transcript, review, tight cut, captions, her check), then the
    sitting moves onto it the way a sitting moves onto any new render: every note keeps
    its second on the recording. True when there is an edit to read the notes against;
    False when the notes were handed back, unchanged, with the reason."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        if row.edited_path:
            return True
        row.archived_at = None  # an edit is on its way: it belongs in Still to do
        await s.commit()
    await _talk_status(session_id, ws, TALK_FIRST_EDIT)
    await auto_edit(upload_id, ws)
    while upload_id in _auto_editing:
        # After a restart the resumed edit may already hold the video: wait for it.
        await _sitting_recheck()
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        ref, keep = library_service.watched_render(row)
        made = row.status == "edited" or library_service.qc_hold(row)
        if not row.edited_path or not made or not keep:
            said = row.status_detail or "the first edit did not finish"
            await s.commit()
            await _hand_back(
                session_id, ws, f"The first edit stopped: {said}. Your notes are kept; make the new version again."
            )
            return False
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or sitting.state != "thinking":
            return False
        await library_service.move_to_render(s, ws, sitting, ref, keep)
        await s.commit()
    return True


def start_talk_session(session_id: uuid.UUID, ws: uuid.UUID) -> None:
    """He said yes to the read-back: the one batch job for the sitting."""
    _spawn(run_talk_session(session_id, ws))


# ---------------------------------------------------------------------------
# Jennifer learns from his notes (3-Oct). "Every note to Jennifer becomes a rule applied
# to every next video." When a note he gave has been applied (a sitting's note that
# changed the video, a typed request carried out), one subscription job reads it and
# says: a rule for every next video, or only about this video. The note's own result
# records which (`learned`), and a rule becomes an editor_rules row.

RULE_ASK_WAIT_S = 120.0  # one wait on the worker before looking at the clock again
RULE_RETRY_S = 60.0


def rule_key(upload_id: uuid.UUID, prompt: str, system: str) -> str:
    """Everything the job reads is in its key, like _review_key."""
    body = "\x1f".join([rule_text.DISTILL_PROMPT_VERSION, system, prompt])
    return f"rule-distill:{upload_id}:{hashlib.sha256(body.encode()).hexdigest()[:24]}"


async def _set_learned(ws: uuid.UUID, note_ids: list[uuid.UUID], learned: dict[str, Any]) -> None:
    from tce.models.editorial_workspace import EditingRequest

    async with session_factory()() as s:
        rows = (
            await s.execute(
                select(EditingRequest).where(EditingRequest.workspace_id == ws, EditingRequest.id.in_(note_ids))
            )
        ).scalars()
        for note in rows:
            note.result = {**(note.result or {}), "learned": {**learned, "at": _utcnow().isoformat()}}
        await s.commit()


async def learn_from_notes(ws: uuid.UUID, upload_id: uuid.UUID, note_ids: list[uuid.UUID]) -> None:
    """Distill applied notes into rules, or record that they are only about this video.

    Restart-safe: a note being asked about says so (`learned.state` asking, with when it
    began), startup asks again with the same key (the queued job is reused), and a note
    already decided is never asked about twice. A note he undid teaches nothing.
    """
    import structlog

    from tce.llm import LLMUnavailable
    from tce.llm.queue import QueueError
    from tce.models.editorial_workspace import EditingRequest

    try:
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            found = (
                await s.execute(
                    select(EditingRequest)
                    .where(EditingRequest.workspace_id == ws, EditingRequest.id.in_(note_ids))
                    .order_by(EditingRequest.created_at)
                )
            ).scalars().all()
            notes = [
                n for n in found
                if n.state == "done"
                and not (n.result or {}).get("undone_at")
                and ((n.result or {}).get("learned") or {}).get("state") in (None, "asking")
            ]
            if not notes:
                return
            context = await _script_context(s, ws, row)
            # The rules she reads, capped like every prompt that lists them: a long list
            # never blows up this job (3-Oct review).
            have = editor_rules.in_block(await editor_rules.prompt_rules(s, ws))
            now = _utcnow()
            began = now
            for n in notes:
                since = ((n.result or {}).get("learned") or {}).get("since")
                try:
                    began = min(began, datetime.fromisoformat(since)) if since else began
                except ValueError:
                    pass
                n.result = {**(n.result or {}), "learned": {"state": "asking", "since": since or now.isoformat()}}
            ids = [n.id for n in notes]
            items = [
                {
                    "said": n.request,
                    "understood": n.understood,
                    "where": library_service.edit_request_to_json(n)["where"],
                    "reply": (n.result or {}).get("reply"),
                }
                for n in notes
            ]
            await s.commit()
        texts = [r[1] for r in have]
        prompt = rule_text.distill_prompt(context, items, texts)
        distill_system = rule_text.distill_system(await _persona(ws))
        key = rule_key(upload_id, prompt, distill_system)
        deadline = began + timedelta(hours=settings.production_review_wait_h)
        while True:
            try:
                answer = await _ask(
                    rule_text.DISTILL_JOB, prompt, distill_system, rule_text.DISTILL_SCHEMA, ws, key,
                    wait_timeout_s=RULE_ASK_WAIT_S, prompt_version=rule_text.DISTILL_PROMPT_VERSION,
                    max_tokens=min(4000, 500 + 250 * len(items)), requeue_failed=True,
                )
                break
            except LLMUnavailable as exc:
                if exc.status in ("timeout", "waiting_capacity") and _utcnow() < deadline:
                    await asyncio.sleep(RULE_RETRY_S)
                    continue
                await _set_learned(ws, ids, {"state": "unavailable", "why": str(exc.status)})
                return
            except QueueError as exc:
                await _set_learned(ws, ids, {"state": "unavailable", "why": exc.__class__.__name__})
                return
        decided = rule_text.read_distill(answer.structured or {}, len(items), texts)
        async with session_factory()() as s:
            by_id = {
                n.id: n
                for n in (
                    await s.execute(
                        select(EditingRequest).where(EditingRequest.workspace_id == ws, EditingRequest.id.in_(ids))
                    )
                ).scalars()
            }
            for note_id, d in zip(ids, decided, strict=True):
                note = by_id.get(note_id)
                if note is None or (note.result or {}).get("undone_at"):
                    continue
                if ((note.result or {}).get("learned") or {}).get("state") != "asking":
                    continue  # another run of this decided it already
                # What she decided is recorded with her reason, whichever it was: a note
                # never turns into a rule for every video without the record saying so.
                if d["kind"] == "rule":
                    rule = await editor_rules.add_rule(s, ws, d["rule"], upload_id=upload_id, note_id=note_id)
                    learned = {"state": "rule", "rule_id": str(rule.id), "text": rule.text, "why": d["why"]}
                elif d["kind"] == "covered":
                    learned = {"state": "covered", "rule_id": have[d["covered_by"]][0], "text": d["rule"],
                               "why": d["why"]}
                elif d["kind"] == "unread":
                    learned = {"state": "unread"}
                else:
                    learned = {"state": "this_video", "why": d["why"]}
                note.result = {**(note.result or {}), "learned": {**learned, "at": _utcnow().isoformat()}}
            await s.commit()
    except Exception:  # noqa: BLE001 - learning never stops an edit; the log says why
        structlog.get_logger().warning("production.rule_learning_failed", upload=str(upload_id), exc_info=True)


def start_rule_learning(ws: uuid.UUID, upload_id: uuid.UUID, note_ids: list[uuid.UUID]) -> None:
    """After his notes were applied: Jennifer learns from them, in the background."""
    if settings.production_learn_rules and note_ids:
        _spawn(learn_from_notes(ws, upload_id, list(note_ids)))


async def run_talk_undo(session_id: uuid.UUID, ws: uuid.UUID) -> None:
    """Put back the version from before a sitting's notes, then one re-render.

    Only while the transcript and the cuts are still what the batch wrote: going back
    over a later change would undo that too. Restart-safe: an undo whose words were put
    back before a restart only renders again.
    """
    from tce.models.editorial_workspace import EditingRequest

    fp = library_service.transcript_fingerprint

    async def say(undo: dict[str, Any]) -> None:
        async with session_factory()() as s:
            sitting = await _load_sitting(s, session_id, ws)
            if sitting is not None:
                sitting.result = {**(sitting.result or {}), "undo": {**undo, "at": _utcnow().isoformat()}}
                await s.commit()

    async with session_factory()() as s:
        sitting = await _load_sitting(s, session_id, ws)
        if sitting is None or not sitting.before:
            return
        if ((sitting.result or {}).get("undo") or {}).get("state") not in ("queued", "rendering"):
            return
        upload_id = sitting.upload_id
    try:
        async with _render_lock(upload_id):
            async with session_factory()() as s:
                sitting = await _load_sitting(s, session_id, ws)
                # 1-Oct review: two taps at once start two of these. The one that waited
                # for the lock finds the undo done (or stopped) by the other: nothing to
                # do, and nothing to overwrite with "the video was changed".
                undo_state = ((sitting.result or {}).get("undo") or {}).get("state")
                if not sitting.before or undo_state not in ("queued", "rendering"):
                    return
                before = dict(sitting.before or {})
                row = await _load(s, upload_id, ws)
                overrides = (row.edit_plan or {}).get("overrides")
                snapshot = None
                ref = row.render_ref
                now_words = fp(row.transcript)
                if now_words == before.get("after") and overrides == before.get("after_overrides"):
                    snapshot = (
                        list(row.transcript or []), dict(row.edit_plan or {}), row.status, row.status_detail
                    )
                    plan = dict(row.edit_plan or {})
                    if before.get("overrides") is None:
                        plan.pop("overrides", None)
                    else:
                        plan["overrides"] = before["overrides"]
                    row.transcript = list(before.get("transcript") or [])
                    row.edit_plan = plan
                elif not (now_words == fp(before.get("transcript")) and overrides == before.get("overrides")):
                    # Neither what the batch wrote nor the version from before: changed since.
                    await s.rollback()
                    await say({"state": "refused", "status": library_service.UNDO_CHANGED})
                    return
                sitting.result = {
                    **(sitting.result or {}),
                    "undo": {
                        "state": "rendering",
                        "status": "Putting back the version from before your notes: cutting and "
                        "burning in your captions",
                        "at": _utcnow().isoformat(),
                    },
                }
                await s.commit()
            row = await _plan_and_render_locked(upload_id, ws, restore_if_blocked=snapshot, blocked_by="undo")
            async with session_factory()() as s:
                sitting = await _load_sitting(s, session_id, ws)
                now = _utcnow()
                if _rendered_since(row, ref):
                    sitting.before = None
                    sitting.result = {
                        **(sitting.result or {}),
                        "undo": {
                            "state": "done",
                            "status": "The version from before your notes is back.",
                            "render_ref": row.render_ref,
                            "at": now.isoformat(),
                        },
                    }
                    # Later notes on this video read these as undone, not as the edit he has.
                    for note in (
                        await s.execute(
                            select(EditingRequest).where(
                                EditingRequest.workspace_id == ws,
                                EditingRequest.session_id == sitting.id,
                                EditingRequest.state == "done",
                            )
                        )
                    ).scalars():
                        note.result = {**(note.result or {}), "undone_at": now.isoformat()}
                else:
                    sitting.result = {
                        **(sitting.result or {}),
                        "undo": {
                            "state": "stopped",
                            "status": f"Going back stopped: {row.status_detail}"[:500],
                            "at": now.isoformat(),
                        },
                    }
                await s.commit()
    except Exception as exc:  # noqa: BLE001 - lands on the sitting
        await say({"state": "stopped", "status": f"Going back stopped with an error: {str(exc)[:300]}"})


def start_talk_undo(session_id: uuid.UUID, ws: uuid.UUID) -> None:
    _spawn(run_talk_undo(session_id, ws))


async def resume_auto_work() -> None:
    """After a restart: finish automatic edits and requests that were mid-way."""
    import structlog

    from tce.models.editorial_workspace import EditingRequest, EditSession

    log = structlog.get_logger()
    # 30-Sep: a sitting he said "make it" to is his tap, like a post: it resumes whether
    # or not automatic editing is on, and a thinking or rendering sitting left alone
    # would hold the video's gates shut until the next restart.
    try:
        async with session_factory()() as s:
            working = (
                await s.execute(
                    select(EditSession).where(EditSession.state.in_(library_service.SITTING_WORKING_STATES))
                )
            ).scalars().all()
            sittings = [(r.id, r.workspace_id) for r in working]
            finished = (
                await s.execute(select(EditSession).where(EditSession.state.in_(("done", "needs_you", "failed"))))
            ).scalars().all()
            undos = [
                (r.id, r.workspace_id)
                for r in finished
                if ((r.result or {}).get("undo") or {}).get("state") in ("queued", "rendering")
            ]
        for session_id, ws in sittings:
            _spawn(run_talk_session(session_id, ws))
        for session_id, ws in undos:
            _spawn(run_talk_undo(session_id, ws))
        if sittings or undos:
            log.info("production.talk_resumed", sittings=len(sittings), undos=len(undos))
    except Exception:
        log.warning("production.talk_resume_failed", exc_info=True)
    # 3-Oct: a check of Jennifer's that a restart cut short carries on (the edit it was
    # checking is on disk), and so does learning from notes that were being read. A
    # video an automatic edit still holds is left to that edit, which checks its own render.
    try:
        async with session_factory()() as s:
            checking = (
                await s.execute(select(RecordingUpload).where(RecordingUpload.status == QC_STATUS))
            ).scalars().all()
            checks = [
                (r.id, r.workspace_id) for r in checking if AUTO_MARK not in (r.job_ids or [])
            ]
            learning: dict[tuple[uuid.UUID, uuid.UUID], list[uuid.UUID]] = {}
            if settings.production_learn_rules:
                recent = _utcnow() - timedelta(hours=settings.production_review_wait_h)
                for note in (
                    await s.execute(
                        select(EditingRequest).where(
                            EditingRequest.state == "done", EditingRequest.updated_at >= recent
                        )
                    )
                ).scalars():
                    if ((note.result or {}).get("learned") or {}).get("state") == "asking":
                        learning.setdefault((note.workspace_id, note.upload_id), []).append(note.id)
        for upload_id, ws in checks:
            _spawn(_check_now(upload_id, ws, fix=True, resume=True))
        for (ws, upload_id), note_ids in learning.items():
            _spawn(learn_from_notes(ws, upload_id, note_ids))
        if checks or learning:
            log.info("production.jennifer_resumed", checks=len(checks), learning=len(learning))
    except Exception:
        log.warning("production.jennifer_resume_failed", exc_info=True)
    # 3-Oct review: an agent talk whose finish never came (the relay died with the call)
    # is finished here once it has been idle for hours, so it still becomes a video.
    try:
        from tce.api.routers import agent_talks as agent_talk_routes

        async with session_factory()() as s:
            idle_talks = await agent_talk_routes._idle_talks(s, None)
        if idle_talks:
            _spawn(agent_talk_routes.finish_idle_talks())
            log.info("production.idle_talks_finishing", talks=len(idle_talks))
    except Exception:
        log.warning("production.idle_talks_failed", exc_info=True)
    # 23-Nov (wait-less B9): a finish answered 202 before its join, cut short by the
    # restart, is joined now from what its claim wrote on the talk.
    try:
        from tce.api.routers import agent_talks as agent_talk_routes

        claimed_talks = await agent_talk_routes.resume_claimed_talks()
        if claimed_talks:
            log.info("production.claimed_talks_resumed", talks=len(claimed_talks))
    except Exception:
        log.warning("production.claimed_talks_failed", exc_info=True)
    if not settings.production_auto_edit:
        return
    try:
        async with session_factory()() as s:
            rows = (await s.execute(select(RecordingUpload))).scalars().all()
            marked = [(r.id, r.workspace_id) for r in rows if AUTO_MARK in (r.job_ids or [])]
            late = [
                (r.id, r.workspace_id)
                for r in rows
                if AUTO_MARK not in (r.job_ids or [])
                and ((r.edit_plan or {}).get("review") or {}).get("state") == "waiting"
            ]
            reqs = (
                await s.execute(select(EditingRequest).where(EditingRequest.state == "in_progress"))
            ).scalars().all()
            pending = [(r.id, r.workspace_id) for r in reqs]
        for upload_id, ws in marked:
            _spawn(auto_edit(upload_id, ws))
        for upload_id, ws in late:
            _spawn(_await_review(upload_id, ws))
        for request_id, ws in pending:
            _spawn(run_edit_request(request_id, ws))
        # 27-Sep: a deploy restarted TCE a minute after he tapped Post, and all four posts
        # sat on "posting" forever. A post that never reached its platform (still making
        # the upload copy, or queued) is finished now - his tap stands. One that was
        # mid-upload might be live already, so it waits for him instead of posting twice.
        async with session_factory()() as s:
            stuck = (
                await s.execute(select(VideoPublication).where(VideoPublication.status == "posting"))
            ).scalars().all()
            # 30-Oct: a scheduled tap resumes with its own time. Resuming with none posted
            # "If the leads are cheap..." on all four at once, a day before he chose.
            resume: dict[tuple[uuid.UUID, uuid.UUID, datetime | None], list[str]] = {}
            for pub in stuck:
                if hootsuite.message_id(pub.external_id):
                    # 9-Dec (T-28067): Hootsuite gave it a message id: it is booked there.
                    pub.status, pub.detail = "scheduled", "Scheduled in Hootsuite"
                elif pub.detail == HOOTSUITE_BOOKING:
                    pub.status = "failed"
                    pub.detail = (
                        "A restart stopped this while it was being booked in Hootsuite. Look in Hootsuite's "
                        "planner before scheduling it again; it may be there already."
                    )
                elif (pub.detail or "").endswith(" now"):
                    pub.status = "failed"
                    pub.detail = (
                        "A restart stopped this while it was uploading. Check the platform before "
                        "posting again; it may already be live."
                    )
                else:
                    # A time already (nearly) here is too close to book; it goes out now.
                    at = pub.scheduled_for
                    if at is not None and at < _utcnow() + timedelta(minutes=15):
                        at = None
                    resume.setdefault((pub.upload_id, pub.workspace_id, at), []).append(pub.platform)
            await s.commit()
        for (upload_id, ws, at), platforms in resume.items():
            _spawn(publish_video(upload_id, ws, platforms, at))
            log.info("production.publish_resumed", upload=str(upload_id), platforms=platforms)
        if marked or pending or late:
            log.info("production.auto_resumed", uploads=len(marked), requests=len(pending), reviews=len(late))
    except Exception:
        log.warning("production.auto_resume_failed", exc_info=True)



# ---------------------------------------------------------------------------
# Publishing (26-Sep): "I want tce to be able to do the full publishing and to show
# me the post in the library". Copy is written on the subscription; his tap posts it
# through the schedule-* skills on this server; the Library shows the live links.


CLIENT_POSTING_DETAIL = publishing.CLIENT_POSTING_DETAIL


def client_posting_detail(ws: uuid.UUID) -> str:
    """What a client reads instead of a Post button: in his own language."""
    return publishing.client_posting_detail(workspace_language(ws))


def _posts_from_tce(ws: uuid.UUID, persona: Any = None) -> bool:
    """False for a client workspace (publishing.is_client_workspace): the schedule-*
    skills post to the owner's accounts."""
    return not publishing.is_client_workspace(ws, persona)


async def _hootsuite_routes(ws: uuid.UUID, db: AsyncSession | None = None) -> dict[str, dict[str, str]]:
    """9-Dec (T-28067): a client's posts that go into ITS OWN Hootsuite (confirmed profile,
    switched on), {platform: {profile_id, label}}. {} for everyone else, and whenever it
    cannot be read: then the card stays on Download and Copy, exactly as before."""
    if not hootsuite.enabled(ws):
        return {}
    try:
        if db is not None:
            return await hootsuite.routes(db, ws)
        async with session_factory()() as s:
            return await hootsuite.routes(s, ws)
    except Exception:  # noqa: BLE001 - not read is not routed
        _log.warning("hootsuite routes for %s could not be read", ws, exc_info=True)
        return {}


def _hootsuite_off(ws: uuid.UUID, off: list[str]) -> str:
    names = " and ".join(publishing.LABELS.get(p, p) for p in off)
    one = len(off) == 1
    return (f"{names} {'is' if one else 'are'} not set up to go through your Hootsuite. Download the video and "
            f"copy {'its' if one else 'their'} post instead.")


def _no_owner_writer(ws: uuid.UUID, persona: Any) -> str | None:
    """Why a client's posts cannot be written now, or None. Its posts are written only
    by its own writer (copy_system(persona)); with no persona (no profile rows of its
    own) the owner's writer (COPY_SYSTEM, his name and rules) would run, so it never does."""
    if persona is not None and getattr(persona, "placeholder", False):
        persona = None  # 14-Dec (T-29120): no profile yet, so no voice to write posts in
    if persona is not None or not publishing.is_client_workspace(ws, None):
        return None
    if workspace_language(ws) == "he":
        return "הפוסטים נכתבים רק בקול שלך, והפרופיל שלך עוד לא נקרא. נסו שוב בעוד רגע."
    return (
        "Posts here are written only in this workspace's own voice, and its profile "
        "could not be read"
    )


def _publication_json(row: VideoPublication) -> dict[str, Any]:
    return {
        "platform": row.platform,
        "label": publishing.LABELS.get(row.platform, row.platform),
        "status": row.status,
        "copy": row.copy or {},
        "scheduled_for": _iso(row.scheduled_for),
        "url": row.url,
        "detail": row.detail,
        "posted_at": _iso(row.posted_at),
    }


async def _publications(s: AsyncSession, ws: uuid.UUID, upload_id: uuid.UUID) -> dict[str, VideoPublication]:
    rows = (
        await s.execute(
            select(VideoPublication).where(
                VideoPublication.workspace_id == ws, VideoPublication.upload_id == upload_id
            )
        )
    ).scalars().all()
    return {r.platform: r for r in rows}


def _media_token(upload_id: uuid.UUID) -> str:
    key = settings.private_access_key.get_secret_value() if settings.private_access_key else ""
    return hashlib.sha256(f"social-media|{upload_id}|{key}".encode()).hexdigest()[:40]


async def _talk_for_posts(
    row: RecordingUpload, words: list[dict[str, Any]], keep: list[list[float]],
    kept: list[dict[str, Any]] | None, persona: Any,
) -> tuple[str, str] | None:
    """30-Nov: a filmed talk with an agent is written up as the conversation it is:
    (its lines by speaker, its brief) for the post writer. None for any other video,
    and for a filmed book session (a listening session, not a talk with an agent)."""
    if getattr(row, "source", None) != agent_talks.SOURCE:
        return None
    if agent_talks.book_episode(row.agent_name) is not None:
        return None
    agent = agent_talks.display_name(row.agent_name)
    host = (getattr(persona, "name", None) or "Ziv") if persona is not None else "Ziv"
    try:
        voices = await talk_voices(row, words)
    except Exception:  # noqa: BLE001 - the posts are still written, as one voice
        voices = None
    speakers = dict(voices.labels) if voices is not None and voices.known else None
    spoken = publishing.spoken_dialogue(words, keep, kept, speakers, agent, host)
    return spoken, publishing.talk_brief(agent, host, known=speakers is not None)


async def draft_posts(upload_id: uuid.UUID, ws: uuid.UUID, *, rewrite: bool = False) -> None:
    """Write the four posts from what he says in the edit. Never touches a post that
    is already out, going out, or scheduled."""
    from tce.llm import LLMUnavailable

    # 5-Oct: a client workspace gets his own four platforms, in his voice and language.
    persona = await _persona(ws)
    if _no_owner_writer(ws, persona):
        return  # a client's posts are never written by the owner's writer
    platforms = publishing.platforms_for(persona)
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        existing = await _publications(s, ws, upload_id)
        if not rewrite and len(existing) == len(platforms):
            publishing.clear_write(upload_id)
            return
        words = list(row.transcript or [])
        keep = [list(r) for r in (row.edit_plan or {}).get("keep") or []]
        if not words or not keep:
            if rewrite:
                publishing.note_write(upload_id, "failed", publishing.write_failed_detail(
                    "failed", "", workspace_language(ws), owner=False,
                ))
            return
        title, script_posts = "", {}
        if row.candidate_id:
            cand = await s.get(TopicCandidate, row.candidate_id)
            title = cand.title if cand else ""
        if row.packet_id:
            packet = await s.get(RecordingPacket, row.packet_id)
            if packet is not None:
                script_posts = {"facebook": packet.facebook_post or "", "linkedin": packet.linkedin_post or ""}
        candidate_id = row.candidate_id
        spoken = publishing.spoken_text(words, keep, (row.edit_plan or {}).get("words"))
        talk = await _talk_for_posts(row, words, keep, (row.edit_plan or {}).get("words"), persona)
        if talk is not None:
            spoken, brief = talk
        else:
            brief = None
        from tce.editorial import lineup as lineup_service

        rules = await lineup_service.post_rules(s, ws)
    if persona is None:
        system, schema, key = (
            publishing.COPY_SYSTEM,
            publishing.COPY_SCHEMA,
            f"post-copy:{upload_id}:{hashlib.sha256((spoken + rules).encode()).hexdigest()[:12]}",
        )
        extra: dict[str, Any] = {}
    else:
        system, schema = publishing.copy_system(persona), publishing.copy_schema(persona)
        key = f"post-copy-client:{upload_id}:{hashlib.sha256((spoken + rules + system).encode()).hexdigest()[:12]}"
        extra = {"prompt_version": publishing.CLIENT_PROMPT_VERSION}
    try:
        answer = await _ask(
            publishing.COPY_JOB,
            publishing.copy_prompt(title, spoken, rules, script_posts, talk=brief),
            system,
            schema,
            ws,
            key,
            # 9-Nov: a tap is him asking again, so a write that failed before (4-Nov: a
            # passing login error, 3 of 3) runs again instead of being refused for good
            # under the same key. The queue still runs a failed job again only once.
            requeue_failed=rewrite,
            **extra,
        )
    except LLMUnavailable as gone:
        # The card offers "Write the posts" again, now under the reason it did not.
        state = "waiting" if gone.status in ("timeout", "waiting_capacity") else "failed"
        publishing.note_write(upload_id, state, publishing.write_failed_detail(
            gone.status, gone.detail, workspace_language(ws), owner=persona is None,
        ))
        return
    if persona is None:
        copies, problems = publishing.clean_copy(answer.structured or {}), {}
    else:
        copies = publishing.clean_client_copy(answer.structured or {})
        problems = publishing.copy_problems(copies)
    async with session_factory()() as s:
        existing = await _publications(s, ws, upload_id)
        for platform in platforms:
            pub = existing.get(platform)
            if pub is None:
                s.add(
                    VideoPublication(
                        workspace_id=ws, upload_id=upload_id, candidate_id=candidate_id,
                        platform=platform, status="draft", copy=copies[platform],
                        **({"detail": problems[platform]} if platform in problems else {}),
                    )
                )
            elif pub.status in ("draft", "failed"):
                pub.copy = copies[platform]
                pub.status, pub.detail = "draft", problems.get(platform)
        await s.commit()
    publishing.clear_write(upload_id)  # the posts themselves are on the card now


async def _draft_posts_said(upload_id: uuid.UUID, ws: uuid.UUID, *, rewrite: bool) -> None:
    """draft_posts in the background, where an error used to vanish with the task."""
    # 23-Nov (wait-less B10): the edit just ended ready (her check passed, or he let it
    # through), so its upload copy is made now, beside the posts being written.
    _spawn(_pre_encode_social(upload_id, ws))
    try:
        await draft_posts(upload_id, ws, rewrite=rewrite)
    except Exception as broke:
        import structlog

        structlog.get_logger().warning("production.draft_posts_failed", upload=str(upload_id), exc_info=True)
        publishing.note_write(upload_id, "failed", publishing.write_failed_detail(
            "failed", f"{type(broke).__name__}: {broke}", workspace_language(ws),
            owner=not publishing.is_client_workspace(ws, None),
        ))


def start_draft_posts(upload_id: uuid.UUID, ws: uuid.UUID, *, rewrite: bool = False) -> None:
    # 5-Oct (merged): a lane workspace's posts are written by its OWN Hebrew writer
    # (draft_posts picks copy_system(persona), and writes nothing for a client with no
    # persona), so its finished edits get posts to copy, never posts sent.
    _spawn(_draft_posts_said(upload_id, ws, rewrite=rewrite))


async def revise_posts(upload_id: uuid.UUID, ws: uuid.UUID, request: str) -> None:
    """26-Sep: "I need a way to request a change to the posts". His words go to the
    subscription with the posts as they are; posts already out are never touched."""
    from tce.editorial import lineup as lineup_service
    from tce.llm import LLMUnavailable

    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        pubs = await _publications(s, ws, upload_id)
        words = list(row.transcript or [])
        keep = [list(r) for r in (row.edit_plan or {}).get("keep") or []]
        kept_words = (row.edit_plan or {}).get("words")
        title = ""
        if row.candidate_id:
            cand = await s.get(TopicCandidate, row.candidate_id)
            title = cand.title if cand else ""
        rules = await lineup_service.post_rules(s, ws)
        current = {p: dict(pub.copy or {}) for p, pub in pubs.items()}
        locked = [p for p, pub in pubs.items() if pub.status in ("posted", "scheduled", "posting")]
    spoken = publishing.spoken_text(words, keep, kept_words)
    persona = await _persona(ws)
    talk = await _talk_for_posts(row, words, keep, kept_words, persona)
    brief = None
    if talk is not None:
        spoken, brief = talk

    async def finish(detail: str | None, copies: dict[str, dict[str, Any]] | None) -> None:
        async with session_factory()() as s:
            for p, pub in (await _publications(s, ws, upload_id)).items():
                if pub.status != "revising":
                    continue
                if copies is not None:
                    pub.copy = copies[p]
                pub.status, pub.detail = "draft", detail
            await s.commit()

    refused = _no_owner_writer(ws, persona)
    if refused:
        await finish(refused, None)
        return
    try:
        answer = await _ask(
            publishing.REVISE_JOB,
            publishing.revise_prompt(title, spoken, rules, current, locked, request, talk=brief),
            publishing.revise_system(persona),
            publishing.copy_schema(persona),
            ws,
            f"post-revise:{upload_id}:{hashlib.sha256((request + repr(current)).encode()).hexdigest()[:16]}",
            **({} if persona is None else {"prompt_version": publishing.CLIENT_PROMPT_VERSION}),
        )
    except LLMUnavailable as exc:
        await finish(f"The change did not run ({exc.status}); ask again", None)
        return
    except Exception as exc:  # noqa: BLE001 - lands on the card
        await finish(f"The change stopped: {str(exc)[:200]}", None)
        return
    clean = publishing.clean_copy if persona is None else publishing.clean_client_copy
    await finish(f"Changed as you asked: {request.strip()[:200]}", clean(answer.structured or {}))


# 23-Nov (wait-less B10): the upload copy is made in the background right after an edit
# passes Jennifer's check (_pre_encode_social), as a hidden ".<stem>-social.ready.mp4" beside
# the edit with a stamp naming the exact edit it was made from (its sha256 and size) and the
# encode. The tap takes it only while the stamp names the edit on disk now; a copy that is
# missing, stale, partial or failed is never used, and the tap encodes the old way.
_social_locks: dict[uuid.UUID, asyncio.Lock] = {}


def _social_lock(upload_id: uuid.UUID) -> asyncio.Lock:
    """One maker of a video's upload copy at a time: a tap during the background encode
    waits for it instead of encoding the same file twice."""
    lock = _social_locks.get(upload_id)
    if lock is None:
        lock = _social_locks[upload_id] = asyncio.Lock()
    return lock


def _social_ready(edited: Path) -> tuple[Path, Path]:
    ready = edited.with_name(f".{edited.stem}-social.ready.mp4")
    return ready, ready.with_name(ready.name + ".json")


def _social_print(edited: Path) -> dict[str, Any]:
    """What names this edit for its upload copy: its bytes, and the encode made of them."""
    digest = hashlib.sha256()
    with open(edited, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    speed = _read_render_sidecar(edited).get("speed")
    encode = " ".join(publishing.social_encode_args(Path("in"), Path("out"), speed))
    return {"edit_sha256": digest.hexdigest(), "edit_size": size,
            "encode": hashlib.sha256(encode.encode()).hexdigest()[:16]}


def _ready_stamp(edited: Path) -> dict[str, Any] | None:
    ready, stamp = _social_ready(edited)
    try:
        told = json.loads(stamp.read_text(encoding="utf-8"))
        size = ready.stat().st_size
    except (OSError, ValueError):
        return None
    if not isinstance(told, dict) or not size or told.get("size") != size:
        return None  # a partial or replaced copy is not the one the stamp names
    return told


async def _take_ready_copy(edited: Path, out: Path) -> bool:
    """Put the copy made ahead of the tap in place, only when it was made from this very
    edit. False sends the tap down the old path."""
    told = _ready_stamp(edited)
    if told is None:
        return False
    if told.get("made_from") != await asyncio.to_thread(_social_print, edited):
        return False  # made from an earlier edit: never posted for this one
    ready, stamp = _social_ready(edited)
    os.replace(ready, out)
    stamp.unlink(missing_ok=True)
    return True


async def _pre_encode_social(upload_id: uuid.UUID, ws: uuid.UUID) -> None:
    """The upload copy, made while he is still looking at the edit. Never a stop and never a
    claim: whatever goes wrong here, his tap makes the copy the old way."""
    try:
        if not settings.production_social_preencode:
            return
        if not _posts_from_tce(ws, await _persona(ws)) and not await _hootsuite_routes(ws):
            return  # a client posts by hand: no copy is needed (one with Hootsuite does)
        ff = media.ffmpeg_path()
        async with session_factory()() as s:
            row = await _load(s, upload_id, ws)
            edited = Path(row.edited_path) if row.edited_path else None
            status = row.status
        if not ff or edited is None or status != "edited" or not edited.exists():
            return
        async with _social_lock(upload_id):
            ready, stamp = _social_ready(edited)
            made_from = await asyncio.to_thread(_social_print, edited)
            told = _ready_stamp(edited)
            if told is not None and told.get("made_from") == made_from:
                return  # already made from this very edit
            stamp.unlink(missing_ok=True)  # whatever copy is there is no longer this edit's
            part = ready.with_name(f"{ready.name}.{os.getpid()}-{uuid.uuid4().hex[:8]}.part.mp4")
            argv = [ff, *publishing.social_encode_args(edited, part, _read_render_sidecar(edited).get("speed"))]
            nice = shutil.which("nice")
            proc = await asyncio.create_subprocess_exec(
                *([nice, "-n", "10", *argv] if nice else argv),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            _o, err = await proc.communicate()
            if proc.returncode != 0 or not part.exists():
                part.unlink(missing_ok=True)
                _log.warning("social pre-encode for %s did not finish: %s", upload_id,
                             err.decode(errors="replace")[-200:])
                return
            if await asyncio.to_thread(_social_print, edited) != made_from:
                part.unlink(missing_ok=True)  # the edit changed while it was encoded
                return
            os.replace(part, ready)
            told_part = stamp.with_name(f"{stamp.name}.{uuid.uuid4().hex[:8]}.part")
            told_part.write_text(json.dumps({
                "made_from": made_from, "size": ready.stat().st_size,
                "upload_id": str(upload_id), "at": _utcnow().isoformat(),
            }), encoding="utf-8")
            os.replace(told_part, stamp)  # the stamp lands last: until then the copy is not used
    except Exception:  # noqa: BLE001 - the tap encodes it the old way
        _log.warning("social pre-encode for %s stopped", upload_id, exc_info=True)


async def _social_copy(upload_id: uuid.UUID, ws: uuid.UUID) -> Path:
    """The upload-sized encode every platform gets (made once)."""
    async with session_factory()() as s:
        row = await _load(s, upload_id, ws)
        edited = Path(row.edited_path or "")
    if not edited.exists():
        raise RuntimeError("the edited video is not on the server")
    out = edited.with_name(f"{edited.stem}-social.mp4")
    async with _social_lock(upload_id):
        if await _take_ready_copy(edited, out):
            return out
        if out.exists() and out.stat().st_mtime >= edited.stat().st_mtime:
            return out
        ff = media.ffmpeg_path()
        if not ff:
            raise RuntimeError("ffmpeg is not installed")
        tmp = out.with_name(f".{out.name}.part.mp4")
        proc = await asyncio.create_subprocess_exec(
            ff, *publishing.social_encode_args(edited, tmp, _read_render_sidecar(edited).get("speed")),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _o, err = await proc.communicate()
        if proc.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"could not make the upload copy: {err.decode(errors='replace')[-200:]}")
        os.replace(tmp, out)
        return out


def _linkedin_env() -> dict[str, str]:
    env = dict(os.environ)
    path = Path(settings.production_linkedin_env_file)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip().removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    return env


async def run_platform(platform: str, argv: list[str]) -> tuple[int, str]:
    """Run one schedule-* skill from its own folder (its .env is read from there)."""
    cwd = Path(settings.production_skills_dir) / publishing.SKILLS[platform]
    env = _linkedin_env() if platform == "linkedin" else dict(os.environ)
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=str(cwd), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=1500)
    except TimeoutError:
        proc.kill()
        return 124, "timed out after 25 minutes"
    return proc.returncode or 0, out.decode(errors="replace")


async def _instagram_permalink(media_id: str) -> str | None:
    """The public link of an Instagram post (read-only Graph lookup, skill's own token)."""
    env_file = Path(settings.production_skills_dir) / publishing.SKILLS["instagram"] / ".env"
    token = None
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("META_PAGE_ACCESS_TOKEN="):
                token = line.split("=", 1)[1].strip().strip('"')
    if not token:
        return None
    import httpx

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(
                f"https://graph.facebook.com/v19.0/{media_id}",
                params={"fields": "permalink", "access_token": token},
            )
            return r.json().get("permalink")
    except Exception:  # noqa: BLE001 - a missing link is shown as "posted" without it
        return None


# 23-Nov (wait-less B10): a platform this process is posting right now is never started a
# second time: a second run waits until the first lets it go, then reads its row again.
_posting_now: dict[tuple[uuid.UUID, str], asyncio.Event] = {}


async def publish_video(
    upload_id: uuid.UUID, ws: uuid.UUID, platforms: list[str], at: datetime | None
) -> None:
    """Post (or schedule) the edited video on each chosen platform.

    23-Nov (wait-less B10): the platforms go out side by side, no longer one after another.
    Each keeps its own row and every guard it had: it goes out only while its row still says
    "posting" and no other post of it is running here, its "... now" line is written before
    its skill starts (so a restart never posts it blind), and one platform failing or
    breaking never touches another. The rows are written one at a time, each in its own
    session, while the uploads themselves run together."""
    rows = asyncio.Lock()

    async def mark(platform: str, **fields: Any) -> None:
        async with rows:
            async with session_factory()() as s:
                pub = (await _publications(s, ws, upload_id))[platform]
                sent_ref = fields.pop("_submitted_render", None)
                for k, v in fields.items():
                    setattr(pub, k, v)
                if sent_ref:
                    # Pin at scheduler handoff, before a later edit can replace render_ref.
                    # A scheduled row contributes nothing until a public permalink is confirmed.
                    from tce.hooks.studio_outcomes import pin
                    current = (await s.execute(select(RecordingUpload).where(
                        RecordingUpload.workspace_id == ws, RecordingUpload.id == upload_id
                    ).with_for_update())).scalar_one_or_none()
                    if current is not None and current.render_ref == sent_ref:
                        pin(current, pub, sent_ref)
                await s.commit()

    # Review 5-Oct: the schedule-* skills post to the owner's accounts. A client's post
    # left on "posting" (the restart resume path) never goes out through them.
    # 9-Dec (T-28067): a client's post goes into ITS OWN Hootsuite only on a confirmed,
    # switched-on profile; every other one stays as before. A row already scheduled in
    # Hootsuite is never marked failed by this.
    routed: dict[str, dict[str, str]] = {}
    if not _posts_from_tce(ws, await _persona(ws)):
        routed = await _hootsuite_routes(ws)
        for platform in [p for p in platforms if p not in routed]:
            async with rows:
                async with session_factory()() as s:
                    pub = (await _publications(s, ws, upload_id)).get(platform)
                    if pub is not None and pub.status == "posting":
                        pub.status, pub.detail = "failed", client_posting_detail(ws)
                        await s.commit()
        platforms = [p for p in platforms if p in routed]
        if not platforms:
            return

    # Each platform once. One this process is posting already is waited for, then its row
    # is read again like every other: only what is still "posting" goes out.
    wanted = list(dict.fromkeys(platforms))
    while busy := [_posting_now[(upload_id, p)] for p in wanted if (upload_id, p) in _posting_now]:
        for held in busy:
            await held.wait()
    mine = {p: asyncio.Event() for p in wanted}
    _posting_now.update({(upload_id, p): done for p, done in mine.items()})

    def let_go(platform: str) -> None:
        if _posting_now.get((upload_id, platform)) is mine[platform]:
            del _posting_now[(upload_id, platform)]
        mine[platform].set()

    try:
        async with session_factory()() as s:
            found = await _publications(s, ws, upload_id)
        live = [p for p in wanted if p in found and found[p].status == "posting"]
        for platform in wanted:
            if platform not in live:
                let_go(platform)  # out already, or stopped: nothing to post
        if live and routed:
            await _publish_hootsuite(upload_id, ws, live, at, mark, rows, routed)
        elif live:
            await _publish_side_by_side(upload_id, ws, live, at, mark, rows, let_go)
    finally:
        for platform in wanted:
            let_go(platform)


async def _publish_side_by_side(
    upload_id: uuid.UUID, ws: uuid.UUID, platforms: list[str], at: datetime | None,
    mark: Any, rows: asyncio.Lock, let_go: Any,
) -> None:
    """The body of publish_video once its platforms are claimed: the upload copy, then
    every platform at once."""
    try:
        for platform in platforms:
            await mark(platform, status="posting", detail="Making the upload copy of the video")
        # The post is only attributed if its version stays the same from social encoding to the receipt.
        from tce.hooks.studio_outcomes import revision
        async with session_factory()() as db:
            source_upload = await _load(db, upload_id, ws)
            opening_sent = revision(source_upload, source_upload.render_ref)
        social = await _social_copy(upload_id, ws)
    except Exception as exc:  # noqa: BLE001
        for platform in platforms:
            await mark(platform, status="failed", detail=str(exc)[:500])
        return
    media_url = (
        f"{settings.production_self_url}/api/v1/production/social-media/{upload_id}/"
        f"{_media_token(upload_id)}.mp4"
    )
    at_iso = at.replace(microsecond=0).isoformat() + "Z" if at else None

    async def post(platform: str) -> None:
        async with rows:
            async with session_factory()() as s:
                pub = (await _publications(s, ws, upload_id))[platform]
                if pub.status != "posting":
                    return  # out already, or stopped meanwhile: never sent twice
                copy, candidate_id = dict(pub.copy or {}), pub.candidate_id
        argv = publishing.command(platform, copy, media_path=str(social), media_url=media_url, at_iso=at_iso)
        await mark(platform, detail=f"{'Scheduling' if at else 'Posting'} on {publishing.LABELS[platform]} now")
        code, out = await run_platform(platform, argv)
        result = publishing.read_result(platform, out)
        if code == 0 and platform == "linkedin" and not at:
            await mark(platform, status="scheduled", scheduled_for=_utcnow(), external_id=result["row_id"],
                       detail="Queued on LinkedIn: kmboards posts it within about 5 minutes")
            return
        if code != 0 or (not at and not result["post_id"] and platform != "linkedin"):
            tail = " ".join(out.strip().splitlines()[-3:])[-400:]
            await mark(platform, status="failed", detail=f"Did not go out: {tail}")
            return
        if at:
            await mark(platform, status="scheduled", scheduled_for=at, external_id=result["row_id"],
                       # LinkedIn retrieves a mutable URL asynchronously. Without a file
                       # acknowledgement the upload cannot be credited to a particular cut.
                       _submitted_render=opening_sent["render_ref"] if opening_sent and platform != "linkedin" else None,
                       detail=f"Scheduled for {at_iso}")
            return
        url = result["url"]
        if platform == "instagram" and result["post_id"]:
            url = await _instagram_permalink(result["post_id"])
        await mark(platform, status="posted", external_id=result["post_id"] or result["row_id"],
                   url=url, posted_at=_utcnow(), detail=None)
        if candidate_id and result["post_id"]:
            async with rows:
                async with session_factory()() as s:
                    receipt_opening = None
                    if opening_sent:
                        current = await _load(s, upload_id, ws)
                        if current.render_ref == opening_sent["render_ref"]:
                            receipt_opening = {"studio_opening": opening_sent}
                    s.add(
                        PublicationReceipt(
                            outcome=receipt_opening,
                            workspace_id=ws, candidate_id=candidate_id, platform=platform,
                            external_post_id=str(result["post_id"])[:300], url=url,
                            published_at=_utcnow(),
                            final_text=copy.get("caption") or copy.get("message") or copy.get("description"),
                            recorded_by="tce-publish",
                        )
                    )
                    try:
                        await s.commit()
                    except Exception:  # noqa: BLE001 - a duplicate receipt is not a failed post
                        await s.rollback()

    async def one(platform: str) -> None:
        try:
            await post(platform)
        except Exception:  # noqa: BLE001 - its row keeps its last line; the restart rule reads it
            _log.warning("posting %s on %s stopped", upload_id, platform, exc_info=True)
        finally:
            let_go(platform)  # a tap after this one may post it again (the route decides)

    await asyncio.gather(*(one(p) for p in platforms))


HOOTSUITE_BOOKING = "Booking it in Hootsuite now"  # ends in " now": the restart rule reads it


async def _publish_hootsuite(
    upload_id: uuid.UUID, ws: uuid.UUID, platforms: list[str], at: datetime | None,
    mark: Any, rows: asyncio.Lock, routed: dict[str, dict[str, str]],
) -> None:
    """9-Dec (T-28067): a client with its own Hootsuite connected. Each ticked post is
    booked in HIS Hootsuite at the time he picked, on the profile confirmed for this person
    and platform, and Hootsuite posts it then. One platform failing never touches another.

    Never twice (design review point 6): a row holding a Hootsuite message id is booked
    already and is never sent again; the id is written before the row says scheduled."""
    if at is None:
        for platform in platforms:
            await mark(platform, status="failed", detail=(
                "Hootsuite posts go out at a time you pick, and this one had none (or its time passed during "
                "a restart). Pick a time and schedule it again."))
        return
    async with rows:
        async with session_factory()() as s:
            found = await _publications(s, ws, upload_id)
            held = {p: hootsuite.message_id(found[p].external_id) for p in platforms if p in found}
    todo = []
    for platform in platforms:
        if held.get(platform):
            await mark(platform, status="scheduled", scheduled_for=at,
                       detail=f"Scheduled in Hootsuite on {routed[platform]['label']}")
        else:
            todo.append(platform)
    if not todo:
        return
    try:
        for platform in todo:
            await mark(platform, detail="Making the upload copy of the video")
        social = await _social_copy(upload_id, ws)
    except Exception as exc:  # noqa: BLE001
        for platform in todo:
            await mark(platform, status="failed", detail=str(exc)[:500])
        return

    async def book(platform: str) -> None:
        async with rows:
            async with session_factory()() as s:
                pub = (await _publications(s, ws, upload_id))[platform]
                if pub.status != "posting" or hootsuite.message_id(pub.external_id):
                    return  # out already, booked already, or stopped meanwhile
                copy = dict(pub.copy or {})
        route = routed[platform]
        await mark(platform, detail=f"Uploading the video to Hootsuite for {publishing.LABELS[platform]}")

        async def booking() -> None:
            await mark(platform, detail=HOOTSUITE_BOOKING)

        try:
            async with session_factory()() as s:
                message = await hootsuite.schedule_video(
                    s, ws, video=social, text=hootsuite.message_text(platform, copy),
                    profile_id=route["profile_id"], at=at, before_booking=booking,
                )
        except hootsuite.HootsuiteError as exc:
            await mark(platform, status="failed", detail=f"Did not go into Hootsuite: {exc}"[:1000])
            hootsuite.tell_agent(
                f"{hootsuite.person_name(ws)}'s {publishing.LABELS[platform]} post did not go into Hootsuite: {exc}. "
                "It shows as Did not go out on the video card in TCE."
            )
            return
        # The id first: from here on this row is never booked again, whatever happens next.
        await mark(platform, external_id=hootsuite.MESSAGE_PREFIX + message)
        await mark(platform, status="scheduled", scheduled_for=at,
                   detail=f"Scheduled in Hootsuite on {route['label']}")

    async def one(platform: str) -> None:
        try:
            await book(platform)
        except Exception:  # noqa: BLE001 - its row keeps its last line; the restart rule reads it
            _log.warning("booking %s on %s in Hootsuite stopped", upload_id, platform, exc_info=True)

    await asyncio.gather(*(one(p) for p in todo))


class PublishBody(BaseModel):
    platforms: list[str] = Field(min_length=1)
    at: datetime | None = None


class CopyBody(BaseModel):
    fields: dict[str, Any]


class ReviseBody(BaseModel):
    request: str = Field(min_length=2, max_length=2000)


async def reconcile_linkedin(ws: uuid.UUID, upload_id: uuid.UUID) -> None:
    """A LinkedIn post kmboards was handed stays 'scheduled' here until kmboards says
    otherwise (23-Oct: five videos sat unposted for two weeks under 'Queued'). Ask the
    row it holds and show Posted, Failed, or how long it has been waiting."""
    async with session_factory()() as s:
        pub = (await _publications(s, ws, upload_id)).get("linkedin")
        if pub is None or pub.status != "scheduled" or not pub.external_id:
            return
        row_id, since = pub.external_id, pub.scheduled_for
    try:
        code, out = await asyncio.wait_for(run_platform("linkedin", ["node", "dist/cli.js", "status", row_id]), 25)
    except (TimeoutError, OSError):
        return
    state = publishing.read_linkedin_state(out) if code == 0 else None
    if state is None:
        return
    if state["state"] == "posted":
        fields: dict[str, Any] = dict(status="posted", url=state["url"], posted_at=_utcnow(), detail=None)
    elif state["state"] == "failed":
        why = state["reason"] or "kmboards could not post it, and did not say why"
        fields = dict(status="failed", detail=f"Did not go out on LinkedIn: {why}")
    elif since and since <= _utcnow() and _utcnow() - since > timedelta(minutes=publishing.LI_STALE_MINUTES):
        mins = int((_utcnow() - since).total_seconds() // 60)
        fields = dict(detail=f"Not posted yet: kmboards has held it for {mins} minutes and has not picked it up")
    else:
        return
    async with session_factory()() as s:
        pub = (await _publications(s, ws, upload_id))["linkedin"]
        if pub.status != "scheduled":
            return
        for k, v in fields.items():
            setattr(pub, k, v)
        await s.commit()


@router.get("/uploads/{upload_id}/publishing")
async def get_publishing(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    await _upload(db, ws, upload_id)
    await reconcile_linkedin(ws, upload_id)
    async with session_factory()() as s:
        from tce.editorial.library import settle_due_schedules

        await settle_due_schedules(s, ws)
    await db.rollback()  # the reconcile wrote in its own session; read the rows fresh
    pubs = await _publications(db, ws, upload_id)
    persona = await _persona(ws, db)
    out: dict[str, Any] = {
        "upload_id": str(upload_id),
        "platforms": [
            _publication_json(pubs[p]) if p in pubs
            else {"platform": p, "label": publishing.LABELS[p], "status": "none", "copy": {}}
            for p in publishing.platforms_for(persona)
        ],
    }
    if not _posts_from_tce(ws, persona):
        out["post_by_hand"] = client_posting_detail(ws)
        routed = await _hootsuite_routes(ws, db)
        if routed:
            out["hootsuite"] = {p: r["label"] for p, r in routed.items()}
    return out


@router.post("/uploads/{upload_id}/publishing/draft", status_code=202)
async def write_posts(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    row = await _upload(db, ws, upload_id)
    # A client's posts are written by its own writer (allowed); never by the owner's.
    refused = _no_owner_writer(ws, await _persona(ws, db))
    if refused:
        raise HTTPException(status_code=409, detail=refused)
    if not row.edited_path:
        raise HTTPException(status_code=409, detail="Edit the video first; the posts are written from the edit")
    # Said before the writer starts, so the card reads "Writing" even if he leaves the
    # Library and comes straight back (9-Nov).
    publishing.note_write(upload_id, "writing")
    start_draft_posts(upload_id, ws, rewrite=True)
    return {"status": "writing"}


@router.post("/uploads/{upload_id}/publishing/revise", status_code=202)
async def revise_posts_route(
    upload_id: uuid.UUID,
    body: ReviseBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    refused = _no_owner_writer(ws, await _persona(ws, db))
    if refused:
        raise HTTPException(status_code=409, detail=refused)
    pubs = await _publications(db, ws, upload_id)
    open_ones = [pub for pub in pubs.values() if pub.status in ("draft", "failed")]
    if not open_ones:
        raise HTTPException(status_code=409, detail="There is no post left to change: they are all out")
    for pub in open_ones:
        pub.status, pub.detail = "revising", f"Changing: {body.request.strip()[:200]}"
    await db.commit()
    _spawn(revise_posts(upload_id, ws, body.request))
    return {"status": "revising"}


@router.put("/uploads/{upload_id}/publishing/{platform}")
async def save_post_copy(
    upload_id: uuid.UUID,
    platform: str,
    body: CopyBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    persona = await _persona(ws, db)
    # His own edits to his own copy are allowed; the owner's cleaner never decides a
    # client's fields.
    refused = _no_owner_writer(ws, persona)
    if refused:
        raise HTTPException(status_code=409, detail=refused)
    if platform not in publishing.platforms_for(persona):
        raise HTTPException(status_code=404, detail="Unknown platform")
    pub = (await _publications(db, ws, upload_id)).get(platform)
    if pub is None:
        raise HTTPException(status_code=404, detail="No post written for this platform yet")
    if pub.status in ("posting", "posted", "scheduled", "revising"):
        raise HTTPException(status_code=409, detail="This post is already out or being changed; it cannot be edited now")
    clean = publishing.clean_copy if persona is None else publishing.clean_client_copy
    pub.copy = clean({platform: body.fields})[platform]
    await db.commit()
    return _publication_json(pub)


@router.post("/uploads/{upload_id}/publishing/publish", status_code=202)
async def publish_route(
    upload_id: uuid.UUID,
    body: PublishBody,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    # 5-Oct: the schedule-* skills on this server post to the owner's own accounts. A
    # lane workspace is refused before any lookup (the one guard); any other client
    # workspace (a persona or its own language) right after its video is found.
    refuse_lane_workspace(ws, "Posting", "פרסום")
    row = await _upload(db, ws, upload_id)
    # 9-Dec (T-28067): a client posts through TCE only into its own Hootsuite, only on a
    # confirmed, switched-on profile, and only at a time it picks; anything else is refused
    # exactly as before.
    routed: dict[str, dict[str, str]] = {}
    if not _posts_from_tce(ws, await _persona(ws, db)):
        routed = await _hootsuite_routes(ws, db)
        if not routed:
            raise HTTPException(status_code=409, detail=client_posting_detail(ws))
        off = [p for p in dict.fromkeys(body.platforms) if p not in routed]
        if off:
            raise HTTPException(status_code=409, detail=_hootsuite_off(ws, off))
        if body.at is None:
            raise HTTPException(status_code=409, detail=(
                "Hootsuite posts go out at the time you pick. Choose a time at least 20 minutes ahead."))
    if not row.edited_path:
        raise HTTPException(status_code=409, detail="There is no edited video to post")
    if (row.edit_plan or {}).get("studio_revisions"):
        ready, detail = studio_verdict(row)
        if not ready:
            raise HTTPException(409, detail)
    # 28-Sep review: a post tapped while the video is being edited again would upload
    # the edit that is about to be replaced.
    if AUTO_MARK in (row.job_ids or []) or row.status in ("proofreading", "planned", "rendering", QC_STATUS):
        raise HTTPException(
            status_code=409,
            detail="This video is being edited again. Post it when the new edit is ready.",
        )
    # 3-Oct: a video Jennifer is holding does not go out until he has looked: a note
    # that fixes it, or "It is fine, let it through" on the card.
    held = library_service.qc_hold(row)
    if held:
        raise HTTPException(
            status_code=409,
            detail=f"{held} Give her a note, or let it through on the card, then post it.",
        )
    unknown = [p for p in body.platforms if p not in publishing.PLATFORMS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {', '.join(unknown)}")
    if body.at is not None:
        at = body.at.astimezone(UTC).replace(tzinfo=None) if body.at.tzinfo else body.at
        if routed and at < _utcnow() + hootsuite.TAP_LEAD:
            raise HTTPException(status_code=400, detail=(
                "Schedule at least 20 minutes ahead: Hootsuite needs 15 minutes for a video, and it takes a few "
                "minutes to upload."))
        if at < _utcnow() + timedelta(minutes=15):
            raise HTTPException(status_code=400, detail="Schedule at least 15 minutes ahead")
    else:
        at = None
    pubs = await _publications(db, ws, upload_id)
    for platform in body.platforms:
        pub = pubs.get(platform)
        if pub is None:
            raise HTTPException(status_code=409, detail=f"No {publishing.LABELS[platform]} post written yet")
        if pub.status in ("posting", "posted", "scheduled", "revising"):
            raise HTTPException(status_code=409, detail=f"{publishing.LABELS[platform]} is {pub.status} right now")
        reason = publishing.missing(platform, pub.copy or {})
        if reason:
            raise HTTPException(status_code=409, detail=reason)
        # 30-Oct: the time is kept from the tap, so a restart mid-way still schedules it.
        pub.status, pub.detail, pub.scheduled_for = "posting", "Queued", at
    await db.commit()
    _spawn(publish_video(upload_id, ws, list(body.platforms), at))
    return {"status": "posting", "platforms": body.platforms}


class CoverRequest(BaseModel):
    style: str | None = None  # a named style; empty draws the next one


async def _cover_inputs(db: AsyncSession, ws: uuid.UUID, upload_id: uuid.UUID):
    """The edit, the topic it is about, his color and the workspace language."""
    from tce.hooks import library as hook_library

    row = await _upload(db, ws, upload_id)
    edited = Path(row.edited_path) if row.edited_path else None
    if edited is None or not edited.exists():
        raise HTTPException(status_code=409, detail="A cover is made from the edit. Make the edit first.")
    title = ""
    if row.candidate_id:
        topic = await db.get(TopicCandidate, row.candidate_id)
        title = topic.title if topic is not None and topic.workspace_id == ws else ""
    title = title or (row.original_filename or "").rsplit(".", 1)[0]
    return edited, title, hook_library.style(ws).get("accent"), workspace_language(ws)


def _cover_json(ws: uuid.UUID, upload_id: uuid.UUID, made: dict[str, Any], title: str) -> dict[str, Any]:
    from tce.production import covers

    stamp = (made.get("made_at") or "").replace(":", "").replace("-", "")
    return {
        "style": made.get("style"), "name": made.get("name"), "made_at": made.get("made_at"),
        "styles": made.get("styles") or [{"key": k, "name": covers.STYLE_NAMES[k]} for k in covers.styles_for(title)],
        "url": f"production/uploads/{upload_id}/cover.jpg?v={stamp}",
    }


@router.get("/uploads/{upload_id}/cover")
async def get_cover(
    upload_id: uuid.UUID,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """15-Dec QC (Ziv): every video's cover shows its topic hook. The first read draws it,
    in a style the workspace's last covers did not use (production.covers)."""
    from tce.production import covers

    edited, title, accent, lang = await _cover_inputs(db, ws, upload_id)
    made = covers.current(ws, upload_id)
    if made is None:
        made = await asyncio.to_thread(covers.make, ws, upload_id, title, edited, accent=accent, lang=lang)
    return _cover_json(ws, upload_id, made, title)


@router.post("/uploads/{upload_id}/cover")
async def remake_cover(
    upload_id: uuid.UUID,
    body: CoverRequest,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    """Another style for this video's cover (17-Dec: "they need to vary"), or a named one."""
    from tce.production import covers

    edited, title, accent, lang = await _cover_inputs(db, ws, upload_id)
    try:
        made = await asyncio.to_thread(covers.make, ws, upload_id, title, edited, accent=accent, lang=lang,
                                       again=not body.style, style=body.style)
    except covers.CoverError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from None
    return _cover_json(ws, upload_id, made, title)


@router.get("/uploads/{upload_id}/cover.jpg")
async def cover_file(
    upload_id: uuid.UUID,
    download: bool = False,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    from tce.production import covers

    await _upload(db, ws, upload_id)
    path = covers.path_for(ws, upload_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="This video has no cover yet")
    headers = {"Cache-Control": "private, max-age=3600"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="cover-{upload_id}.jpg"'
    return FileResponse(path, media_type="image/jpeg", headers=headers)


@router.get("/social-media/{upload_id}/{token}.mp4", include_in_schema=False)
async def social_media_file(upload_id: uuid.UUID, token: str):
    """The upload copy, for LinkedIn's fetcher on this box. No workspace key: the token
    is a secret derived from the private key, and the file is only what he chose to post."""
    if token != _media_token(upload_id):
        raise HTTPException(status_code=404, detail="Not found")
    async with session_factory()() as s:
        row = await s.get(RecordingUpload, upload_id)
        edited = Path(row.edited_path) if row and row.edited_path else None
    social = edited.with_name(f"{edited.stem}-social.mp4") if edited else None
    if social is None or not social.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(social, media_type="video/mp4")


# ---------------------------------------------------------------------------
# Activity

_RECEIPT_KEYS = (
    "auth_method",
    "api_provider",
    "api_key_source",
    "cli_version",
    "duration_ms",
    "worker_host",
)


def _receipt_summary(receipt: dict[str, Any] | None) -> dict[str, Any] | None:
    if not receipt:
        return None
    out = {
        k: receipt[k] for k in _RECEIPT_KEYS if k in receipt and not isinstance(receipt[k], dict)
    }
    models = receipt.get("models")
    if models is None and isinstance(receipt.get("modelUsage"), dict):
        models = sorted(receipt["modelUsage"].keys())
    if models is not None:
        out["models"] = models if isinstance(models, list) else [str(models)]
    return out


def job_activity(job: LLMJob, now: datetime) -> str:
    label = job.job_type.replace("_", " ")
    attempt = f"attempt {job.attempt_count} of {job.max_attempts}"
    if job.status == "waiting_capacity":
        when = f"retry at {job.retry_at:%H:%M} UTC" if job.retry_at else "retry time not set"
        return f"Waiting for subscription capacity: {label}, {when} ({attempt})"
    if job.status == "leased":
        owner = job.lease_owner or "a worker"
        return f"Running on {owner}: {label} ({attempt})"
    if job.status == "queued":
        return f"Queued for the subscription worker: {label}"
    if job.status == "failed":
        return f"Failed: {label} ({job.error_code or 'error'})"
    return f"{job.status.capitalize()}: {label}"


@router.get("/activity")
async def activity(
    limit: int = 20,
    ws: uuid.UUID = Depends(require_private_workspace),
    db: AsyncSession = Depends(get_db),
):
    limit = max(1, min(limit, 100))
    await reconcile_interrupted_uploads(db, ws)
    now = _utcnow()
    jobs = (
        (
            await db.execute(
                select(LLMJob)
                .where(LLMJob.workspace_id == ws)
                .order_by(LLMJob.updated_at.desc(), LLMJob.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    runs = (
        (
            await db.execute(
                select(EvidenceCollectionRun)
                .where(EvidenceCollectionRun.workspace_id == ws)
                .order_by(EvidenceCollectionRun.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    uploads = (
        (
            await db.execute(
                select(RecordingUpload)
                .where(RecordingUpload.workspace_id == ws)
                .order_by(RecordingUpload.updated_at.desc(), RecordingUpload.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "now": now.isoformat() + "Z",
        "llm_jobs": [
            {
                "id": str(j.id),
                "status": j.status,
                "job_type": j.job_type,
                "agent_name": j.agent_name,
                "attempt": j.attempt_count,
                "max_attempts": j.max_attempts,
                "retry_at": _iso(j.retry_at),
                "leased_until": _iso(j.leased_until),
                "error_code": j.error_code,
                "receipt": _receipt_summary(j.receipt_json),
                "current_activity": job_activity(j, now),
                "updated_at": _iso(j.updated_at),
            }
            for j in jobs
        ],
        "collection_runs": [
            {
                "id": str(r.id),
                "source_kind": r.source_kind,
                "status": r.status,
                "counts": r.counts or {},
                "complete": r.complete,
                "current_activity": r.current_activity,
                "window_start": _iso(r.window_start),
                "window_end": _iso(r.window_end),
                "started_at": _iso(r.started_at),
                "finished_at": _iso(r.finished_at),
            }
            for r in runs
        ],
        "uploads": [
            {
                "id": str(u.id),
                "candidate_id": str(u.candidate_id),
                "original_filename": u.original_filename,
                "status": u.status,
                "status_detail": u.status_detail,
                "current_activity": u.status_detail,
                "updated_at": _iso(u.updated_at),
            }
            for u in uploads
        ],
    }
