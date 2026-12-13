"""Append-only mobile recording sessions and recoverable chunk assembly."""

from __future__ import annotations

import asyncio
import hashlib
import struct
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tce.models.editorial import RecordingPacket, RecordingUpload, TopicCandidate
from tce.models.recording_session import RecordingChunk, RecordingClip, RecordingSession
from tce.production.media import StepUnavailableError, ffmpeg_path, probe_media

MAX_CHUNK_BYTES = 32 * 1024 * 1024
ALLOWED_EXTENSIONS = {"webm", "mp4", "mov", "m4a"}
# The week's "script ready" (lineup._script_state): the only versions the recording
# list and Today offer to record.
RECORDABLE_PACKET_STATUSES = ("ready", "exported")


class RecordingSessionError(ValueError):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def create_session(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    candidate_id: uuid.UUID,
    packet_id: uuid.UUID,
    *,
    device_meta: dict[str, Any] | None = None,
    continues_upload_id: uuid.UUID | None = None,
) -> RecordingSession:
    continuing: RecordingUpload | None = None
    if continues_upload_id is not None:
        # 25-Nov: the rest of a video he stopped partway through. It records the
        # script that video was recorded from, even if a newer version came since.
        continuing = (
            await db.execute(
                select(RecordingUpload).where(
                    RecordingUpload.id == continues_upload_id,
                    RecordingUpload.workspace_id == workspace_id,
                )
            )
        ).scalar_one_or_none()
        state = str(((continuing.continuation if continuing else None) or {}).get("state") or "")
        if continuing is None or state not in ("waiting", "recording"):
            raise RecordingSessionError("that video is not waiting to be finished")
        if continuing.candidate_id != candidate_id or continuing.packet_id != packet_id:
            raise RecordingSessionError("the rest must be recorded from the same script")
    packet = (
        await db.execute(
            select(RecordingPacket).where(
                RecordingPacket.id == packet_id,
                RecordingPacket.workspace_id == workspace_id,
                RecordingPacket.candidate_id == candidate_id,
            )
        )
    ).scalar_one_or_none()
    candidate = (
        await db.execute(
            select(TopicCandidate).where(
                TopicCandidate.id == candidate_id,
                TopicCandidate.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if packet is None or candidate is None:
        raise RecordingSessionError("packet and candidate must belong to this workspace")
    # A take set records the script as this version has it. A chosen opening is now
    # scanned, so a choice can turn a ready script into a draft, and the studio
    # opened a take set on that draft and he recorded the flagged line (28-Sep
    # review). Only a version the recording list would offer is recorded, whichever
    # page asks.
    if continuing is None and packet.status == "superseded":
        raise RecordingSessionError(
            f"script version {packet.version} was replaced by a newer version; "
            "record the current version"
        )
    if continuing is None and packet.status not in RECORDABLE_PACKET_STATUSES:
        raise RecordingSessionError(
            f"script version {packet.version} is not ready to record: its safety check "
            "flagged a line. Fix the line or choose another opening first"
        )
    # An empty draft for this exact packet IS this take set. Opening the studio
    # twice (a second tap, a reload, the hook step handing over to the script) used
    # to read the same max retake index twice and collide on the unique key, which
    # reached him as a failure to start recording.
    empty_draft = (
        await db.execute(
            select(RecordingSession)
            .outerjoin(RecordingClip, RecordingClip.session_id == RecordingSession.id)
            .where(
                RecordingSession.workspace_id == workspace_id,
                RecordingSession.candidate_id == candidate_id,
                RecordingSession.packet_id == packet_id,
                RecordingSession.status == "draft",
                RecordingClip.id.is_(None),
                # A draft for the rest of a stopped video is only ever that.
                RecordingSession.continues_upload_id.is_(None)
                if continuing is None
                else RecordingSession.continues_upload_id == continuing.id,
            )
            .order_by(RecordingSession.retake_index.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    from tce.hooks import edit_open
    opening = (edit_open.frozen(continuing) if continuing is not None else None) or edit_open.binding(workspace_id, candidate_id, packet_id)
    if empty_draft is not None:
        empty_draft.device_meta = {**(empty_draft.device_meta or {}), "studio_opening": opening}
        if continuing is not None:
            _mark_recording(continuing, empty_draft.id)
        return empty_draft
    current = (
        await db.execute(
            select(func.max(RecordingSession.retake_index)).where(
                RecordingSession.workspace_id == workspace_id,
                RecordingSession.candidate_id == candidate_id,
                RecordingSession.packet_id == packet_id,
            )
        )
    ).scalar_one_or_none() or 0
    row = RecordingSession(
        workspace_id=workspace_id,
        candidate_id=candidate_id,
        packet_id=packet_id,
        packet_version=packet.version,
        retake_index=int(current) + 1,
        status="draft",
        device_meta={**(device_meta or {}), "studio_opening": opening},
        continues_upload_id=continuing.id if continuing is not None else None,
    )
    db.add(row)
    await db.flush()
    if continuing is not None:
        _mark_recording(continuing, row.id)
    return row


def _mark_recording(upload: RecordingUpload, session_id: uuid.UUID) -> None:
    upload.continuation = {
        **(upload.continuation or {}),
        "state": "recording",
        "session_id": str(session_id),
    }


async def create_clip(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    local_clip_id: str,
    mime_type: str,
    extension: str,
) -> RecordingClip:
    recording = (
        await db.execute(
            select(RecordingSession).where(
                RecordingSession.id == session_id,
                RecordingSession.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if recording is None:
        raise RecordingSessionError("recording session not found")
    if recording.status in {"finalizing", "uploaded", "failed"}:
        raise RecordingSessionError(f"session is {recording.status}")
    existing = (
        await db.execute(
            select(RecordingClip).where(
                RecordingClip.session_id == session_id,
                RecordingClip.local_clip_id == local_clip_id[:120],
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    ext = extension.lower().lstrip(".")
    if ext not in ALLOWED_EXTENSIONS:
        raise RecordingSessionError("unsupported recording container")
    position = (
        await db.execute(
            select(func.max(RecordingClip.position)).where(RecordingClip.session_id == session_id)
        )
    ).scalar_one_or_none()
    # The first actual recorded clip seals the version. Later clips, resumes and rebuilds use it.
    if position is None and recording.continues_upload_id is None:
        from tce.hooks import edit_open
        recording.device_meta = {**(recording.device_meta or {}),
                                 "studio_opening": edit_open.binding(workspace_id, recording.candidate_id, recording.packet_id)}
    clip = RecordingClip(
        workspace_id=workspace_id,
        session_id=session_id,
        local_clip_id=local_clip_id[:120],
        position=int(position if position is not None else -1) + 1,
        status="recording",
        mime_type=mime_type[:120],
        file_extension=ext,
        started_at=utcnow(),
    )
    recording.status = "recording"
    recording.started_at = recording.started_at or utcnow()
    db.add(clip)
    await db.flush()
    return clip


async def store_chunk(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    clip_id: uuid.UUID,
    sequence: int,
    data: bytes,
    claimed_sha256: str,
    root: Path,
) -> RecordingChunk:
    if sequence < 0 or sequence > 100000:
        raise RecordingSessionError("invalid chunk sequence")
    if not data or len(data) > MAX_CHUNK_BYTES:
        raise RecordingSessionError("chunk size is outside the allowed range")
    digest = hashlib.sha256(data).hexdigest()
    if digest != claimed_sha256.lower():
        raise RecordingSessionError("chunk checksum does not match")
    clip = (
        await db.execute(
            select(RecordingClip).where(
                RecordingClip.id == clip_id, RecordingClip.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if clip is None:
        raise RecordingSessionError("clip not found")
    existing = (
        await db.execute(
            select(RecordingChunk).where(
                RecordingChunk.clip_id == clip_id, RecordingChunk.sequence == sequence
            )
        )
    ).scalar_one_or_none()
    directory = root / str(workspace_id) / str(clip.session_id) / str(clip.id)
    path = directory / f"{sequence:06d}.part"
    if existing is not None:
        if existing.sha256 == digest and existing.size_bytes == len(data):
            # 11-Dec-2026 (T-28628): a piece whose file is gone is written back when the
            # phone sends it again, so a clip refused for that piece can still close.
            stored = Path(existing.storage_path)
            if not stored.is_file():
                stored.parent.mkdir(parents=True, exist_ok=True)
                temp = stored.with_suffix(".part.tmp")
                temp.write_bytes(data)
                temp.replace(stored)
            return existing
        raise RecordingSessionError("chunk sequence already has different bytes")
    directory.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".part.tmp")
    temp.write_bytes(data)
    temp.replace(path)
    chunk = RecordingChunk(
        workspace_id=workspace_id,
        clip_id=clip.id,
        sequence=sequence,
        sha256=digest,
        size_bytes=len(data),
        storage_path=str(path),
        uploaded_at=utcnow(),
    )
    db.add(chunk)
    clip.chunk_count = max(int(clip.chunk_count or 0), sequence + 1)
    await db.flush()
    return chunk


def _mp4_piece(path: Path) -> tuple[bool, list[int]] | None:
    """Whether one stored MP4 piece opens a recording (its header), and the numbers of the
    fragments it holds. None when the piece is not whole MP4 boxes: it is then joined as is.

    Reads box headers and the small fragment headers only, never the video itself."""
    total = path.stat().st_size
    header = False
    numbers: list[int] = []
    with path.open("rb") as fh:
        at = 0
        while at < total:
            head = fh.read(8)
            if len(head) < 8:
                return None
            size, kind = struct.unpack(">I4s", head)
            if size < 8 or at + size > total:
                return None
            if kind == b"ftyp":
                header = True
            elif kind == b"moof":
                body = fh.read(size - 8)
                number = None
                inner = 0
                while inner + 8 <= len(body):
                    inner_size, inner_kind = struct.unpack(">I4s", body[inner : inner + 8])
                    if inner_size < 8:
                        break
                    if inner_kind == b"mfhd" and inner + 16 <= len(body):
                        number = struct.unpack(">I", body[inner + 12 : inner + 16])[0]
                        break
                    inner += inner_size
                if number is None:
                    return None
                numbers.append(number)
            at += size
            fh.seek(at)
    return header, numbers


def _one_recording(paths: list[Path]) -> dict[str, Any] | None:
    """The pieces of ONE recording, when a clip's pieces came from two recorders at once.

    10-Dec (T-28457): his 9-Dec walk was recorded by two recorders at the same time, both
    writing into one clip and counting pieces together: even pieces were one recording,
    odd pieces the other, so the joined file could not be read and the phone was told
    "no" every seven seconds. Each recorder numbers its own fragments 1, 2, 3, so every
    piece is followed to the recording whose last fragment comes just before its first.
    Kept: the recording with its own header and the most pieces. The other one's pieces
    stay on disk. None (join every piece, as always) for a normal clip, or whenever a
    piece cannot be placed with certainty."""
    shapes = [shape for shape in (_mp4_piece(path) for path in paths) if shape is not None]
    if len(shapes) != len(paths):
        return None
    recordings: list[dict[str, Any]] = []
    for index, (header, numbers) in enumerate(shapes):
        if numbers and numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            return None
        if header:
            if numbers and numbers[0] != 1:
                return None
            recordings.append({"header": True, "pieces": [index], "last": numbers[-1] if numbers else 0})
            continue
        if not numbers:
            return None
        homes = [rec for rec in recordings if rec["last"] + 1 == numbers[0]]
        if len(homes) > 1:
            return None
        if not homes:
            recordings.append({"header": False, "pieces": [index], "last": numbers[-1]})
            continue
        homes[0]["pieces"].append(index)
        homes[0]["last"] = numbers[-1]
    if len(recordings) < 2:
        return None
    whole = [rec for rec in recordings if rec["header"]]
    if not whole:
        return None
    kept = max(whole, key=lambda rec: (len(rec["pieces"]), rec["last"]))
    return {
        "pieces": kept["pieces"],
        "recordings": len(recordings),
        "kept_pieces": len(kept["pieces"]),
        "set_aside_pieces": len(paths) - len(kept["pieces"]),
    }


async def finalize_clip(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    clip_id: uuid.UUID,
    root: Path,
    *,
    active_duration_s: float,
    take_markers: list[dict[str, Any]] | None = None,
    phone: dict[str, Any] | None = None,
    prober: Callable[[str | Path], Awaitable[dict[str, Any]]] = probe_media,
) -> RecordingClip:
    clip = (
        await db.execute(
            select(RecordingClip).where(
                RecordingClip.id == clip_id, RecordingClip.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if clip is None:
        raise RecordingSessionError("clip not found")
    if clip.status == "ready":
        return clip
    chunks = list(
        (
            await db.execute(
                select(RecordingChunk)
                .where(RecordingChunk.clip_id == clip.id)
                .order_by(RecordingChunk.sequence)
            )
        )
        .scalars()
        .all()
    )
    if not chunks or [item.sequence for item in chunks] != list(range(len(chunks))):
        raise RecordingSessionError("clip has missing chunk sequences")
    directory = root / str(workspace_id) / str(clip.session_id) / str(clip.id)
    assembled = directory / f"clip.{clip.file_extension}"
    paths = [Path(chunk.storage_path) for chunk in chunks]
    # 11-Dec-2026 (T-28628): two clips had every piece listed but the first piece's file
    # was not on the server. Reading it crashed (500), which the phone takes as passing
    # and asked again 320 times that day. A missing piece is a lasting refusal (422),
    # which stops the phone and tells him once; the piece is named so the log says which.
    gone = [index for index, path in enumerate(paths) if not path.is_file()]
    if gone:
        numbers = [str(index + 1) for index in gone]
        which = numbers[0] if len(numbers) == 1 else ", ".join(numbers[:-1]) + " and " + numbers[-1]
        named = f"piece {which} of {len(paths)} of this clip is" if len(gone) == 1 else (
            f"pieces {which} of {len(paths)} of this clip are"
        )
        raise RecordingSessionError(f"{named} not on the server, so this clip cannot be put together")
    two =_one_recording(paths) if clip.file_extension == "mp4" else None
    keep = set(two["pieces"]) if two else set(range(len(paths)))
    with assembled.open("wb") as target:
        for index, path in enumerate(paths):
            if index in keep:
                target.write(path.read_bytes())
    proof = await prober(assembled)
    if two:
        proof = {**proof, "two_recorders": {k: v for k, v in two.items() if k != "pieces"}}
    if not proof.get("has_audio"):
        raise RecordingSessionError("assembled clip has no audible track")
    if clip.mime_type.startswith("video/") and not proof.get("has_video"):
        raise RecordingSessionError("assembled clip has no video track")
    clip.assembled_path = str(assembled)
    clip.sha256 = hashlib.sha256(assembled.read_bytes()).hexdigest()
    clip.duration_s = proof.get("duration_s")
    clip.active_duration_s = max(0.0, float(active_duration_s))
    clip.take_markers = take_markers or []
    # 19-Nov-2026: what the phone measured during the take (its camera's own picture rate, how
    # often the page redrew, the type it recorded in), next to what the file holds. His walks
    # came out at 13 to 25 pictures a second and the file alone cannot say which step lost them.
    clip.timing_meta = {**proof, "phone": phone} if phone else proof
    clip.status = "ready"
    clip.finished_at = utcnow()
    await db.flush()
    return clip


async def assemble_clips(paths: list[Path], output: Path) -> dict[str, Any]:
    exe = ffmpeg_path()
    if not exe:
        raise RecordingSessionError("ffmpeg is not installed")
    output.parent.mkdir(parents=True, exist_ok=True)
    # 24-Sep walk: Chrome stored one clip audio-then-video and the next
    # video-then-audio. The concat demuxer joins tracks by POSITION, so after the
    # first clip the audio track was filled with video packets: a 5m41s video with
    # 2.9 s of sound. Every clip is rewrapped (no re-encode) with video first.
    ordered: list[Path] = []
    for index, path in enumerate(paths):
        fixed = output.with_name(f"{output.stem}.part{index}{path.suffix or '.webm'}")
        proc = await asyncio.create_subprocess_exec(
            exe, "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0",
            "-c", "copy", str(fixed),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        ordered.append(fixed if proc.returncode == 0 else path)
    listing = output.with_suffix(".concat.txt")
    listing.write_text(
        "".join(
            f"file '{str(path).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n"
            for path in ordered
        ),
        encoding="utf-8",
    )
    try:
        for args in (
            ["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(output)],
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(listing),
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(output),
            ],
        ):
            output.unlink(missing_ok=True)
            proc = await asyncio.create_subprocess_exec(
                exe, "-y", *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
            )
            _out, _err = await proc.communicate()
            if proc.returncode == 0:
                proof = await probe_media(output)
                # "Has an audio track" is not "the sound plays": the broken join
                # passed that check. The audio must decode end to end.
                if proof.get("has_audio") and proof.get("has_video") and await _audio_decodes(exe, output):
                    return proof
        raise RecordingSessionError("ffmpeg could not assemble a valid audio and video timeline")
    finally:
        listing.unlink(missing_ok=True)
        for fixed in ordered:
            if fixed not in paths:
                fixed.unlink(missing_ok=True)


def _shape(proof: dict[str, Any]) -> tuple[Any, ...]:
    """What has to match for two files to be joined by copying: codecs, picture size and
    the picture's time base. 3-Dec (T-27298): a first part in 1/16000 copied before a
    phone take in 1/30000 stretched the take 1.875 times, 154 s of picture to 289 s."""
    video = next((x for x in proof.get("streams") or [] if x.get("type") == "video"), {})
    audio = next((x for x in proof.get("streams") or [] if x.get("type") == "audio"), {})
    return (
        video.get("codec"), video.get("width"), video.get("height"), audio.get("codec"),
        video.get("time_base"),
    )


# 3-Dec (T-27298): a first part built on 22-Nov had 29.4 s of picture and sound whose
# timestamps ran to 14,235 s. Joined as it was, the video read 7.5 hours, the new take
# sat at 3:57:14 and its transcript failed. Sound that runs past the picture by more
# than this is cut where the picture ends, and the seam is put there too.
SOUND_PAST_PICTURE_S = 2.0


def _picture_end(proof: dict[str, Any]) -> float | None:
    """Where the picture ends, when the sound runs on past it; else None."""
    video, audio = proof.get("video_duration_s"), proof.get("audio_duration_s")
    if video and audio and audio - video > SOUND_PAST_PICTURE_S:
        return float(video)
    return None


async def assemble_continuation(paths: list[Path], output: Path) -> dict[str, Any]:
    """25-Nov: the first recording, then the rest, as one video.

    Recorded on the same phone in the same browser, the parts share a format and the
    usual join copies them. Recorded on another device (another browser's format, or a
    camera of another picture size), every part is first made the same: H.264 and AAC
    at the first part's picture size, scaled and padded, never stretched. Then the
    usual join copies them. A part whose sound runs past its picture is first cut
    where the picture ends.
    """
    exe = ffmpeg_path()
    if not exe:
        raise RecordingSessionError("ffmpeg is not installed")
    output.parent.mkdir(parents=True, exist_ok=True)
    proofs = [await probe_media(path) for path in paths]
    shapes = [_shape(proof) for proof in proofs]
    made: list[Path] = []
    try:
        parts: list[Path] = []
        for index, (path, proof) in enumerate(zip(paths, proofs, strict=True)):
            end = _picture_end(proof)
            if end is None:
                parts.append(path)
                continue
            cut = output.with_name(f"{output.stem}.cut{index}{path.suffix or '.mp4'}")
            proc = await asyncio.create_subprocess_exec(
                exe, "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0",
                "-t", f"{end:.3f}", "-c", "copy", str(cut),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            await proc.communicate()
            made.append(cut)
            if proc.returncode != 0:
                raise RecordingSessionError(
                    f"part {index + 1} of this video could not be cut where its picture ends"
                )
            parts.append(cut)
        if all(shape == shapes[0] for shape in shapes):
            return await assemble_clips(parts, output)
        width, height = shapes[0][1], shapes[0][2]
        if not width or not height:
            raise RecordingSessionError("the first part of this video has no picture size")
        w, h = int(width) // 2 * 2, int(height) // 2 * 2
        fitted: list[Path] = []
        for index, path in enumerate(parts):
            fixed = output.with_name(f"{output.stem}.fit{index}.mp4")
            proc = await asyncio.create_subprocess_exec(
                exe, "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0",
                "-vf",
                f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30",
                "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", str(fixed),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            await proc.communicate()
            if proc.returncode != 0:
                raise RecordingSessionError(
                    f"part {index + 1} of this video could not be made ready to join"
                )
            made.append(fixed)
            fitted.append(fixed)
        return await assemble_clips(fitted, output)
    finally:
        for path in made:
            path.unlink(missing_ok=True)


async def _audio_decodes(exe: str, path: Path) -> bool:
    proc = await asyncio.create_subprocess_exec(
        exe, "-v", "error", "-i", str(path), "-map", "0:a", "-f", "null", "-",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    _out, err = await proc.communicate()
    return proc.returncode == 0 and not err.strip()


# A build left "finalizing" this long ago was cut off (a restart mid-build), so a
# new Finish may take it over. An 8 min 43 s take builds in about a minute.
FINALIZE_STALE = timedelta(minutes=20)


# A take set's video can be built again while nobody is editing it. 3-Dec (T-27298):
# that includes one that failed after it was built (it read 7.5 hours and its
# transcript failed), so Finish with the same clips builds it again.
REBUILDABLE = ("uploaded", "failed")


def _built_already(
    recording: RecordingSession, upload: RecordingUpload, selected_clip_ids: list[uuid.UUID]
) -> bool:
    """Finish with the clips this video was built from hands it back, unless it failed."""
    same = not selected_clip_ids or {str(v) for v in selected_clip_ids} == set(
        recording.selected_clip_ids or []
    )
    return same and not (selected_clip_ids and upload.status == "failed")


async def claim_finalize(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    selected_clip_ids: list[uuid.UUID],
) -> tuple[RecordingSession, RecordingUpload | None, str | None]:
    """Claim the take set for ONE build, or say why there is nothing to build.

    8-Oct (T-10566): a second Finish read the take set while the first was still
    building, built the same video again and failed on the duplicate, a 500 after
    the take had saved. The claim is one conditional write, so only one press can
    win it; the caller commits it and builds in the background.

    Returns (session, upload, previous_status). previous_status is None when this
    press did not claim: the video is already building (upload None) or already
    built from these clips (upload set). Otherwise it is the status to give back
    if the build fails.
    """
    recording = (
        await db.execute(
            select(RecordingSession).where(
                RecordingSession.id == session_id,
                RecordingSession.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if recording is None:
        raise RecordingSessionError("recording session not found")
    seen_status, seen_updated = recording.status, recording.updated_at
    if seen_status == "finalizing" and seen_updated and utcnow() - seen_updated < FINALIZE_STALE:
        return recording, None, None
    if recording.canonical_upload_id:
        upload = (
            await db.execute(
                select(RecordingUpload).where(
                    RecordingUpload.id == recording.canonical_upload_id,
                    RecordingUpload.workspace_id == workspace_id,
                )
            )
        ).scalar_one()
        if _built_already(recording, upload, selected_clip_ids):
            return recording, upload, None
        if upload.status not in REBUILDABLE:
            raise RecordingSessionError(
                "this take set's video is already being edited, so it cannot be rebuilt"
            )
    if not selected_clip_ids:
        raise RecordingSessionError("select at least one clip")
    clips = list(
        (
            await db.execute(
                select(RecordingClip).where(
                    RecordingClip.workspace_id == workspace_id,
                    RecordingClip.session_id == session_id,
                    RecordingClip.id.in_(selected_clip_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if {clip.id for clip in clips} != set(selected_clip_ids) or any(
        clip.status != "ready" for clip in clips
    ):
        raise RecordingSessionError("every selected clip must be ready in this session")
    guard = [RecordingSession.id == session_id, RecordingSession.status == seen_status]
    if seen_status == "finalizing":
        guard.append(RecordingSession.updated_at == seen_updated)
    won = await db.execute(
        update(RecordingSession)
        .where(*guard)
        .values(status="finalizing", error_detail=None, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    await db.refresh(recording)
    if won.rowcount != 1:
        return recording, None, None
    # A take set taken over from a cut-off build goes back to recording on failure.
    return recording, None, "recording" if seen_status == "finalizing" else seen_status


async def finalize_session(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    selected_clip_ids: list[uuid.UUID],
    root: Path,
    *,
    assembler: Callable[[list[Path], Path], Awaitable[dict[str, Any]]] = assemble_clips,
) -> tuple[RecordingSession, RecordingUpload]:
    recording = (
        await db.execute(
            select(RecordingSession).where(
                RecordingSession.id == session_id,
                RecordingSession.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if recording is None:
        raise RecordingSessionError("recording session not found")
    previous: RecordingUpload | None = None
    if recording.canonical_upload_id:
        upload = (
            await db.execute(
                select(RecordingUpload).where(
                    RecordingUpload.id == recording.canonical_upload_id,
                    RecordingUpload.workspace_id == workspace_id,
                )
            )
        ).scalar_one()
        # Finishing again with the same clips is the same video. With MORE clips it
        # is a rebuild: on 24-Sep Finish landed while the 338 s walk clip was still
        # sending its last pieces, the video was built from the 3 s clip alone, and
        # the second Finish handed that 2.9 s video back because this was locked.
        if _built_already(recording, upload, selected_clip_ids):
            return recording, upload
        if upload.status not in REBUILDABLE:
            raise RecordingSessionError(
                "this take set's video is already being edited, so it cannot be rebuilt"
            )
        previous = upload
    if not selected_clip_ids:
        raise RecordingSessionError("select at least one clip")
    clips = list(
        (
            await db.execute(
                select(RecordingClip).where(
                    RecordingClip.workspace_id == workspace_id,
                    RecordingClip.session_id == session_id,
                    RecordingClip.id.in_(selected_clip_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {clip.id: clip for clip in clips}
    if set(by_id) != set(selected_clip_ids) or any(clip.status != "ready" for clip in clips):
        raise RecordingSessionError("every selected clip must be ready in this session")
    ordered = [by_id[clip_id] for clip_id in selected_clip_ids]
    # 25-Nov: the rest of a video he stopped partway through. Its file goes first, the
    # new clips after it, and the two become one video.
    first: RecordingUpload | None = None
    if recording.continues_upload_id is not None:
        first = (
            await db.execute(
                select(RecordingUpload).where(
                    RecordingUpload.id == recording.continues_upload_id,
                    RecordingUpload.workspace_id == workspace_id,
                )
            )
        ).scalar_one_or_none()
        if first is None or not first.storage_path:
            raise RecordingSessionError("the first part of this video was not found")
        # Taken back in the Library after this take set began: nothing is joined to it.
        # ("joined" is this same take set rebuilt with more clips.)
        if str((first.continuation or {}).get("state") or "") not in ("waiting", "recording", "joined"):
            raise RecordingSessionError(
                "this video was taken back in the Library, so the rest is not joined to it"
            )
    # 1-Dec (T-26866): a first part whose file is gone from the server (a disk
    # cleanup on 9 Nov) failed every join, so the new take never reached the
    # Library. The new take is built on its own and says why. 2-Dec (T-27126): the
    # new take replaces the first part, as a full retake does, so the first part
    # leaves the "To continue recording" tab instead of being offered again.
    missing_first: RecordingUpload | None = None
    retaken = first if first is not None and (first.continuation or {}).get("full_retake") else None
    if retaken is not None:
        first = None
    if first is not None and not Path(first.storage_path).is_file():
        missing_first, first = first, None
    recording.status = "finalizing"
    # A rebuild never writes over the file the old video row still points at.
    name = "canonical.mp4" if previous is None else f"canonical-{uuid.uuid4().hex[:8]}.mp4"
    output = root / str(workspace_id) / str(recording.id) / name
    paths = [Path(clip.assembled_path or "") for clip in ordered]
    if first is not None:
        join = assemble_continuation if assembler is assemble_clips else assembler
        proof = await join([Path(first.storage_path), *paths], output)
    else:
        proof = await assembler(paths, output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    # Built again into the very same bytes (T-27298): the video was fine and failed at
    # a later step, so that same row goes back to be edited; the copy is not kept.
    if previous is not None and previous.sha256 == digest:
        output.unlink(missing_ok=True)
        previous.status = "uploaded"
        previous.status_detail = (
            f"built again from the same clips at {utcnow():%Y-%m-%d %H:%M} UTC: "
            "the same video, sent to be edited again"
        )
        recording.status = "uploaded"
        recording.finished_at = utcnow()
        await db.flush()
        return recording, previous
    from tce.hooks import edit_open
    snapshot = (recording.device_meta or {}).get("studio_opening")
    edit_open.capture(output, snapshot or edit_open.binding(recording.workspace_id, recording.candidate_id, recording.packet_id))
    upload = RecordingUpload(
        workspace_id=workspace_id,
        candidate_id=recording.candidate_id,
        packet_id=recording.packet_id,
        recording_session_id=recording.id,
        original_filename=f"recording-session-{recording.id}.mp4",
        storage_path=str(output),
        sha256=digest,
        duration_s=proof.get("duration_s"),
        status="uploaded",
        status_detail="assembled from selected session clips; source clips retained",
    )
    if retaken is not None:
        upload.status_detail = "Full retake recorded from the top; original retained in history."
    if missing_first is not None:
        upload.status_detail = (
            f"built on its own: the first part ({missing_first.id}) is no longer on the server, "
            "so the rest could not be joined to it; source clips retained"
        )
    if previous is not None:
        previous.status = "superseded"
        previous.status_detail = (
            f"Superseded when the take set was rebuilt with {len(ordered)} clips "
            f"at {utcnow():%Y-%m-%d %H:%M} UTC; kept for history"
        )
    db.add(upload)
    await db.flush()
    if missing_first is not None:
        missing_first.status = "superseded"
        missing_first.status_detail = (
            f"Its file was gone from the server, so the rest was built on its own as {upload.id}; "
            "kept for history"
        )
        missing_first.continuation = {
            **(missing_first.continuation or {}), "state": "joined", "joined_upload_id": str(upload.id),
        }
    if retaken is not None:
        retaken.status = "superseded"
        retaken.status_detail = f"Full retake {upload.id} replaced this recording; original retained."
        retaken.continuation = {**retaken.continuation, "state": "joined", "joined_upload_id": str(upload.id)}
        upload.continuation = {"state": "retake_result", "from_upload_id": str(retaken.id)}
    recording.selected_clip_ids = [str(value) for value in selected_clip_ids]
    offset = 0.0
    timeline: list[dict[str, Any]] = []
    if first is not None:
        try:
            first_proof = await probe_media(Path(first.storage_path))
        except (OSError, ValueError, StepUnavailableError):
            first_proof = {}
        # The join cut a first part whose sound outran its picture where the picture
        # ends, so the rest starts there (T-27298), not at the container's length.
        seam = _picture_end(first_proof) or float(first.duration_s or 0)
        if not seam:
            seam = float(first_proof.get("duration_s") or 0)
        timeline.append(
            {
                "part": "first_recording",
                "upload_id": str(first.id),
                "timeline_start_s": 0.0,
                "timeline_end_s": round(seam, 3),
                "source_duration_s": seam,
            }
        )
        offset = seam
        cont = first.continuation or {}
        upload.continuation = {
            "state": "joined_result",
            "from_upload_id": str(first.id),
            "seam_s": round(seam, 3),
            "repeat_line": cont.get("repeat_line"),
        }
        upload.status_detail = (
            "joined: the first recording and the rest recorded "
            f"{utcnow():%Y-%m-%d %H:%M} UTC; both parts kept"
        )
        # The first part stays on the server for history, never shown on its own again.
        first.status = "superseded"
        first.status_detail = f"Joined with the rest of the recording into {upload.id}; kept for history"
        first.continuation = {**cont, "state": "joined", "joined_upload_id": str(upload.id)}
    for clip in ordered:
        duration = float(clip.duration_s or clip.active_duration_s or 0)
        timeline.append(
            {
                "clip_id": str(clip.id),
                "position": clip.position,
                "timeline_start_s": round(offset, 3),
                "timeline_end_s": round(offset + duration, 3),
                "source_duration_s": duration,
                "take_markers": list(clip.take_markers or []),
            }
        )
        offset += duration
    recording.timeline_map = timeline
    recording.canonical_upload_id = upload.id
    recording.active_duration_s = sum(float(clip.active_duration_s or 0) for clip in ordered)
    recording.status = "uploaded"
    recording.finished_at = utcnow()
    await db.flush()
    return recording, upload
