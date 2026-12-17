"""Carry a verified, restricted recording Doc forward across script revisions."""

from __future__ import annotations

import asyncio
import hashlib
import json
from types import SimpleNamespace

import structlog
from sqlalchemy import and_, select

from tce.editorial import inbox, lineup, news_rules, voice_agent
from tce.editorial.common import open_session
from tce.models.editorial import ExportIntent, RecordingPacket, TopicCandidate
from tce.production import export
from tce.settings import settings

logger = structlog.get_logger()


def _enabled(ws):
    return (
        news_rules.owner_policy(ws) and settings.production_google_export.strip().lower() == "gws"
    )


def _eligible(topic, packet):
    safety = packet.public_safety or {}
    return (
        topic.status in ("proposed", "selected")
        and topic.origin not in inbox.HIDDEN_ORIGINS
        and packet.status in ("ready", "exported")
        and packet.script_phrases
        and safety.get("checked") is True
        and safety.get("status") == "clean"
    )


def _plain(doc):
    """Only replace plain generated text. A suggestion or embedded item is a conflict."""
    content = doc["body"]["content"]
    chunks = []
    for part in content:
        if "sectionBreak" in part and not chunks:
            continue
        if "paragraph" not in part:
            return None
        for elem in part["paragraph"]["elements"]:
            run = elem.get("textRun")
            if not run or any(k.startswith("suggested") and v for k, v in elem.items()):
                return None
            chunks.append(run["content"])
    value = "".join(chunks)
    # The writer adds a newline per block before the mandatory final Docs newline.
    return value[:-1] if value.endswith("\n\n") else value


def _titles(topic):
    gates = topic.gates or {}
    titles = {topic.title}
    titles.update(v.get("title") for v in gates.get("_pitch_revisions") or [])
    titles.update(v.get("before") for v in gates.get("_title_acceptances") or [])
    return {t.strip() for t in titles if t}


def _matches_previous(topic, packet, previous, body):
    digest = (previous.access_readback or {}).get("script_sha256")
    if digest:
        return digest == hashlib.sha256(body.encode()).hexdigest()
    # Pre-fingerprint exports: only accept a full match to a historical rendering.
    return any(
        body == export.script_text(export.packet_blocks(packet, SimpleNamespace(title=title)))
        for title in _titles(topic)
    )


def _requests(body, blocks):
    # Keep the social adaptations, including formatting, when only the script changed.
    for index, block in enumerate(blocks):
        if block.kind == "heading" and block.text in {"Facebook adaptation", "LinkedIn adaptation"}:
            tail = export.script_text(blocks[index:])
            if body.endswith(tail):
                body, blocks = body[: -len(tail)], blocks[:index]
            break
    span = {"startIndex": 1, "endIndex": 1 + len(body.encode("utf-16-le")) // 2}
    return [{"deleteContentRange": {"range": span}}, *export._doc_requests(blocks)]


class DocumentConflictError(Exception):
    pass


async def _sync(doc_id, topic, packet, previous, blocks, dry_run):
    client = export.GwsDocsClient(settings.production_gws_binary)
    params = json.dumps({"documentId": doc_id})
    emails = settings.production_doc_team_emails.split(",")

    async def read():
        obj = await client._run("docs", "documents", "get", "--params", params)
        if obj.get("documentId") != doc_id or not obj.get("revisionId"):
            raise DocumentConflictError("document_identity")
        return obj

    async def access():
        valid, detail = export.verify_restricted(await client.list_permissions(doc_id), emails)
        if not valid:
            raise DocumentConflictError("permissions")
        return detail

    await access()
    doc = await read()
    body = _plain(doc)
    target = export.script_text(blocks)
    if body != target and (not body or not _matches_previous(topic, packet, previous, body)):
        raise DocumentConflictError("edited_document")
    if dry_run:
        return
    if body != target:
        payload = {
            "writeControl": {"requiredRevisionId": doc["revisionId"]},
            "requests": _requests(body, blocks),
        }
        await client._run(
            "docs", "documents", "batchUpdate", "--params", params, "--json", json.dumps(payload)
        )
        doc = await read()
        if _plain(doc) != target:
            raise DocumentConflictError("body_readback")
    # Keep the original marker across versions. Leave a manually named file alone.
    title = doc.get("title", "")
    base, separator, marker = title.rpartition(" [TCE-")
    generated = {f"{t} (v{packet.version})" for t in _titles(topic)}
    # A crash after the batch but before the Drive rename leaves the old filename.
    generated.add(body.split("\n", 1)[0])
    if separator and marker.endswith("]") and base in generated and base != blocks[0].text:
        name = f"{blocks[0].text} [TCE-{marker}"
        result = await client._run(
            "drive",
            "files",
            "update",
            "--params",
            json.dumps({"fileId": doc_id, "fields": "id,name"}),
            "--json",
            json.dumps({"name": name}),
        )
        if result.get("id") != doc_id or result.get("name") != name:
            raise DocumentConflictError("title_readback")
    return await access()


async def _sync_locked(db, ws, cid, dry_run):
    query = (
        select(TopicCandidate)
        .where(TopicCandidate.id == cid, TopicCandidate.workspace_id == ws)
        .execution_options(populate_existing=True)
    )
    topic = await db.scalar(query if dry_run else query.with_for_update())
    if topic is None:
        return {"status": "missing"}
    versions = (
        select(RecordingPacket, ExportIntent)
        .outerjoin(
            ExportIntent,
            and_(
                ExportIntent.workspace_id == ws,
                ExportIntent.packet_id == RecordingPacket.id,
                ExportIntent.packet_version == RecordingPacket.version,
            ),
        )
        .where(RecordingPacket.workspace_id == ws, RecordingPacket.candidate_id == cid)
        .order_by(RecordingPacket.version.desc())
        .execution_options(populate_existing=True)
    )
    pairs = (
        await db.execute(versions if dry_run else versions.with_for_update(of=RecordingPacket))
    ).all()
    if not pairs:
        return {"status": "missing"}
    packet, intent = pairs[0]
    if not _eligible(topic, packet):
        return {"status": "skipped", "reason": "ineligible"}
    if (
        await voice_agent.take_in_progress(db, ws, cid) is not None
        or await lineup.taken_candidate_ids(db, ws, [cid])
        or await lineup.filmed_candidate_ids(db, ws, [cid])
        or await lineup.on_the_way_candidate_ids(db, ws, [cid])
    ):
        return {"status": "skipped", "reason": "recorded"}
    verified = [
        (p, i)
        for p, i in pairs
        if i
        and i.document_id
        and i.provider == "google_docs"
        and i.status == "verified"
        and i.document_id == p.google_doc_id
        and (i.access_readback or {}).get("verified")
    ]
    if not verified:
        if any(p.google_doc_id or (i and i.document_id) for p, i in pairs):
            raise DocumentConflictError("unverified_binding")
        return {"status": "missing"}
    old, link = verified[0]
    doc_id = link.document_id
    if (intent and intent != link) or any(
        key and key != doc_id for p, i in pairs for key in (p.google_doc_id, i and i.document_id)
    ):
        raise DocumentConflictError("ambiguous_binding")
    blocks = export.packet_blocks(packet, topic)
    digest = export.script_sha256(blocks)
    report = {"doc_id": doc_id, "packet_id": str(packet.id), "version": packet.version}
    if intent and (intent.access_readback or {}).get("script_sha256") == digest:
        return dict(report, status="current")
    detail = await _sync(doc_id, topic, old, link, blocks, dry_run)
    if dry_run:
        return dict(report, status="pending")
    if not intent:
        intent = ExportIntent(
            workspace_id=ws,
            packet_id=packet.id,
            packet_version=packet.version,
            marker=f"TCE-{packet.id}-v{packet.version}",
        )
        db.add(intent)
    access = {**link.access_readback, "script_sha256": digest, "detail": detail}
    intent.document_id = packet.google_doc_id = doc_id
    intent.document_url = packet.google_doc_url = link.document_url
    intent.access_readback = packet.google_doc_access = access
    intent.status, packet.status = "verified", "exported"
    await db.commit()
    return dict(report, status="synced")


async def sync_candidate(sm, ws, cid, *, dry_run=False):
    """Use a separate session. Never issue a create or a permissions update."""
    info = {"candidate_id": str(cid)}
    if not _enabled(ws):
        return dict(info, status="skipped", reason="disabled")
    try:
        async with asyncio.timeout(80), open_session(sm) as db:
            return {**info, **await _sync_locked(db, ws, cid, dry_run)}
    except DocumentConflictError as exc:
        return dict(info, status="conflict", reason=str(exc))
    except Exception as exc:
        # No CLI output here: it can contain the document or credentials.
        logger.warning("docs.sync_failed", candidate_id=str(cid), error=type(exc).__name__)
        return dict(info, status="failed", reason=type(exc).__name__)


async def sync_pending(sm, ws, *, limit=10, dry_run=False):
    """Scan only scripts with a Google export. Do no remote reads for unchanged scripts."""
    if not _enabled(ws) or limit <= 0:
        return []
    async with open_session(sm) as db:
        linked = select(RecordingPacket.candidate_id).where(
            RecordingPacket.workspace_id == ws,
            RecordingPacket.google_doc_id.is_not(None),
        )
        rows = await db.execute(
            select(TopicCandidate, RecordingPacket)
            .join(RecordingPacket, RecordingPacket.candidate_id == TopicCandidate.id)
            .where(
                TopicCandidate.workspace_id == ws,
                RecordingPacket.workspace_id == ws,
                TopicCandidate.id.in_(linked),
                RecordingPacket.status.in_(("ready", "exported")),
            )
            .order_by(RecordingPacket.updated_at.desc())
        )
        pending = {}
        for topic, packet in rows:
            if not _eligible(topic, packet):
                continue
            digest = (packet.google_doc_access or {}).get("script_sha256")
            if packet.google_doc_id and (
                not digest or digest == export.script_sha256(export.packet_blocks(packet, topic))
            ):
                continue
            pending[topic.id] = True
        # Skip finished content in one pass. The locked per-script check below also
        # handles recordings started between this scan and the Google write.
        ids = list(pending)
        if not ids:
            return []
        taken = await lineup.taken_candidate_ids(db, ws, ids)
        taken |= await lineup.on_the_way_candidate_ids(db, ws, ids)
        taken |= await lineup.filmed_candidate_ids(db, ws, ids)
    reports = []
    # A conflict in an older or manually edited Doc never consumes a write slot.
    for cid in pending:
        if cid in taken:
            continue
        result = await sync_candidate(sm, ws, cid, dry_run=dry_run)
        reports.append(result)
        if result["status"] in ("synced", "pending"):
            limit -= 1
            if not limit:
                break
    return reports
