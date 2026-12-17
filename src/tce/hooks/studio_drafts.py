"""Creator-confirmed studio ideas become ordinary candidates and recordable packet versions."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text

from tce.editorial import lineup, packets, selector
from tce.editorial.common import open_session
from tce.hooks import format_library, library
from tce.hooks.formats import Format
from tce.models.editorial import EvidenceMoment, EvidenceSource, RecordingPacket, RecordingUpload, TopicCandidate

_DRAFT_LOCK = asyncio.Lock()


def _response(candidate: TopicCandidate, packet: RecordingPacket, upload: RecordingUpload | None) -> dict[str, Any]:
    cid = str(candidate.id)
    result = {
        "candidate_id": cid, "title": candidate.title, "packet_id": str(packet.id),
        "packet_version": packet.version, "status": packet.status, "room_url": f"/topics/{cid}",
        "record_url": f"/record?candidate={cid}" if packet.status in {"ready", "exported"} else None,
    }
    if upload is not None:
        result.update(upload_id=str(upload.id), edit_url=f"/library/{upload.id}/talk")
    return result


async def _lock_workspace(db: Any, ws: uuid.UUID) -> None:
    # Serialize idempotent candidate/lineup creation across application workers as well.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(:workspace)"), {"workspace": ws.int % (2**63)})


async def _approved_text(db: Any, ws: uuid.UUID, cid: uuid.UUID, title: str, lines: list[str]) -> dict[str, str]:
    """Cite the private text the creator accepted. Approval is not a recorded voice sample."""
    approved = "\n".join(lines)
    digest = hashlib.sha256(approved.encode()).hexdigest()
    source = EvidenceSource(
        id=uuid.uuid5(cid, "source"), workspace_id=ws, source_kind="story_seed", external_id=f"studio:{cid}",
        title=title[:300], version_hash=digest, occurred_at=datetime.now(UTC).replace(tzinfo=None),
        payload_private={"approved_lines": lines}, meta={"origin": "studio_approval"},
    )
    db.add(source)
    await db.flush()
    moment = EvidenceMoment(
        id=uuid.uuid5(cid, "confirmation"), source_id=source.id, workspace_id=ws, source_version_hash=digest,
        excerpt_private=approved, lesson_summary=title[:300], claim_type="quoted", status="active",
        context_private="The written draft the creator confirmed in Studio.",
    )
    db.add(moment)
    await db.flush()
    return {"source_id": str(source.id), "moment_id": str(moment.id), "source_kind": "story_seed",
            "title": title[:300], "claim_type": "quoted", "span": "Creator-confirmed studio draft"}


async def _save(
    sm: Any, ws: uuid.UUID, identity: str, title: str, idea: str, lines: list[str], plan: dict[str, Any],
    *, source_ids: list[str], upload_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    async with open_session(sm) as db:
        await _lock_workspace(db, ws)
        upload = None
        cid = uuid.uuid5(ws, "studio-draft:" + identity)
        if upload_id is not None:
            upload = (await db.execute(select(RecordingUpload).where(
                RecordingUpload.id == upload_id, RecordingUpload.workspace_id == ws,
                RecordingUpload.archived_at.is_(None),
            ).with_for_update())).scalar_one_or_none()
            if upload is None:
                raise library.HookError("unknown_upload", "This recording is unavailable in this workspace.", 404)
            cid = upload.candidate_id
        candidate = await db.get(TopicCandidate, cid)
        if candidate is not None and candidate.workspace_id != ws:
            raise library.HookError("unknown_candidate", "This video is unavailable in this workspace.", 404)
        packet_id = uuid.uuid5(ws, "studio-packet:" + identity)
        existing = (await db.get(RecordingPacket, upload.packet_id or packet_id)
                    if upload else await db.get(RecordingPacket, packet_id))
        if existing is not None and candidate is not None:
            if existing.workspace_id != ws or existing.candidate_id != cid:
                raise library.HookError("invalid_packet", "This recording belongs to another video.", 409)
            return _response(candidate, existing, upload)
        citations = []
        if source_ids:
            from tce.hooks.studio_research import selected_signals

            citations = selected_signals(ws, source_ids)
        if candidate is None:
            confirmed_text = await _approved_text(db, ws, cid, title, lines)
            citations = [confirmed_text, *citations]
            candidate = selector.creator_selected_draft(ws, cid, title, idea, plan, citations)
            candidate.moment_ids = [confirmed_text["moment_id"]]
            db.add(candidate)
            await db.flush()
        if upload and not lines:
            lines = [candidate.title]
        version = (await db.execute(select(func.max(RecordingPacket.version)).where(
            RecordingPacket.workspace_id == ws, RecordingPacket.candidate_id == cid,
        ))).scalar_one() or 0
        fields = {"bullets": lines, "script_phrases": lines}
        safety = await packets.scan_packet_safety(db, ws, fields, candidate_id=cid)
        packet = RecordingPacket(
            id=packet_id, workspace_id=ws, candidate_id=cid, version=version + 1, bullets=lines,
            script_phrases=lines, citations_private=citations, public_safety=safety,
            status=packets.status_for_safety(safety), prompt_version="creator-studio.v1",
        )
        db.add(packet)
        await db.flush()
        if upload:
            upload.packet_id = packet.id
        else:
            week = await lineup.current_lineup(db, ws)
            await lineup.add_topic(db, ws, week, candidate, added_by="creator-studio")
        result = _response(candidate, packet, upload)
        await db.commit()
        return result


async def standalone(sm: Any, ws: uuid.UUID, topic: str, upload_id: uuid.UUID | None,
                     source_ids: list[str], request_id: uuid.UUID | None = None) -> dict[str, Any]:
    topic = " ".join(topic.split())
    if not topic and not upload_id:
        raise library.HookError("no_idea", "Write your idea or choose a recording.", 422)
    identity = str(upload_id or request_id or topic.casefold())
    async with _DRAFT_LOCK:
        return await _save(sm, ws, "direct:" + identity, topic, topic, [topic] if topic else [],
                           {"origin": "creator", "source_ids": source_ids}, source_ids=source_ids, upload_id=upload_id)


async def make_video(sm: Any, ws: uuid.UUID, fmt: Format, idea_at: str, lines: dict[str, str] | None,
                     confirmed: bool, source_ids: list[str], *, asset_mode: str = "native",
                     source_credit: str = "", episode: int = 1, idea_version: str | None = None) -> dict[str, Any]:
    if asset_mode not in {"native", "owned"} or (fmt.id == "sourced-reaction" and asset_mode == "owned"
                                               and not source_credit.strip()):
        raise library.HookError("source_rights", "Choose native remix or identify the source you can use.", 422)
    async with _DRAFT_LOCK, library._LOCK:
        data = library.read_store(ws)
        want = (data.get("format_wants") or {}).get(fmt.id) or {}
        idea = want.get("idea") or {}
        if want.get("choice") != "want" or idea.get("state") != "ready":
            raise library.HookError("idea_not_ready", "Save the trend and wait for its idea to finish.")
        version = idea.get("generation") or idea.get("at")
        if not idea_at or idea_at != idea.get("at") or (idea_version is not None and idea_version != version):
            raise library.HookError("idea_changed", "This idea changed. Open the latest version and review it.")
        series = want.get("series") or {}
        episodes = (series.get("drafts") or {}) if series.get("version") == version else {}
        latest = max((int(number) for number in episodes), default=0)
        if episode < 1 or (episode != 1 and fmt.id != "progress-series") or episode > latest + 1:
            raise library.HookError("episode_sequence", "Open the latest episode and plan its next update.", 422)
        already_made = str(episode) in episodes if fmt.id == "progress-series" else bool(want.get("production"))
        if (idea.get("confirm") or episode > 1) and not confirmed and not already_made:
            raise library.HookError("confirm_facts", "Confirm your facts and spoken lines before making the video.", 422)
        proposed = {step.get("step"): step.get("say", step.get("line")) for step in idea.get("steps") or []}
        if any("say" in row for row in idea.get("steps") or []):
            proposed = {row["step"]: row.get("say") for row in idea["steps"]}
            if not all(str(v or "").strip() for v in proposed.values()):
                raise library.HookError("missing_speech", "Refresh this idea for complete spoken lines.", 422)
        clean = format_library.clean_lines(fmt, lines if lines is not None else proposed)
        # T-29310: the edit-only parts (the interviewer's question, the icon) ride with the
        # script for the edit and never become a spoken line on the prompter.
        post = format_library.clean_post(fmt, {
            row.get("step"): row for row in idea.get("steps") or [] if row.get("step") in clean
        })
        saved_sources = list(dict.fromkeys([*idea.get("source_ids", []), *source_ids]))
        identity = f"trend:{fmt.id}:{version}"
        title = idea["topic"]
        if fmt.id == "progress-series":
            title = f"Episode {episode} - {title}"
            if episode > 1:
                previous = episodes[str(episode - 1)]
                prior = data["format_packets"][previous["packet_id"]]["script"]["lines"]
                if not already_made and (not lines or clean == prior):
                    raise library.HookError("episode_update", "Add the actual progress you want to show in this episode.", 422)
                identity += f":episode:{episode}"
        plan = {"format_id": fmt.id, "post": post, "idea_at": idea_at, "pillar": idea.get("pillar"),
                "reference_ids": saved_sources, "started_at": datetime.now(UTC).isoformat(),
                "edits": sum(clean[k] != proposed.get(k) for k in clean),
                "source_ids": saved_sources, "lines": clean, "confirmation": list(idea.get("confirm") or []),
                "asset_mode": asset_mode, "source_credit": source_credit.strip()[:120]}
        result = await _save(sm, ws, identity, title, idea["idea"], list(clean.values()), plan,
                             source_ids=saved_sources)
        # An interrupted write after the SQL commit is repaired by repeating the same request.
        # The first confirmed script wins on a repeated submission.
        snapshot = data.setdefault("format_packets", {}).get(result["packet_id"])
        if snapshot is None:
            async with open_session(sm) as db:
                row = await db.get(TopicCandidate, uuid.UUID(result["candidate_id"]))
                truth = (row.gates or {})["_studio_draft"]
            data["format_packets"][result["packet_id"]] = {
                "format_id": fmt.id, "candidate_id": result["candidate_id"], "packet_id": result["packet_id"],
                "script": {"state": "approved", "lines": truth["lines"], "post": truth.get("post") or {}},
                "asset_mode": truth["asset_mode"], "source_credit": truth["source_credit"],
            }
        persisted = data["format_packets"][result["packet_id"]]
        if fmt.id == "sourced-reaction":
            result["native_finish"] = persisted.get("asset_mode") != "owned"
            result["finish_instruction"] = ("Open the original in its platform's Remix tool and add this commentary."
                                            if result["native_finish"] else
                                            "Attach one cleared source image. If you attach several, match its note to the exact source credit.")
        elif fmt.id == "beat-montage":
            result["finish_instruction"] = "The export uses original beats. Add platform-only music in its native editor."
        if fmt.id == "progress-series":
            result.update(episode=episode, next_episode=max(episode, latest) + 1)
            episodes[str(episode)] = result
            want["series"] = {"version": version, "drafts": episodes}
            want["production"] = episodes[str(max(episode, latest))]
        else:
            want["production"] = result
        library.write_store(ws, data)
        return result
