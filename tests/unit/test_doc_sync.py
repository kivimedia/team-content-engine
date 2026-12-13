"""Synthetic Google Doc, no network or actual file creation."""

import json
import uuid
from datetime import date

import pytest
from sqlalchemy import select

from tce.models.editorial import ExportIntent, RecordingPacket, TopicCandidate
from tce.production import export
from tce.settings import settings
from tests.unit.test_production_export_access import OWNER


class Drive:
    def __init__(self):
        self.name = self.text = ""
        self.writes = self.reads = self.creates = 0
        self.permissions = [OWNER]
        self.simulate = ""

    async def available(self):
        return True, "fake"

    async def create_document(self, title):
        self.creates += 1
        self.name = title
        return {"id": "doc1", "url": "https://docs.google.com/document/d/doc1/edit"}

    async def list_permissions(self, did):
        assert did == "doc1"
        return self.permissions

    async def write_blocks(self, did, blocks):
        self.text = "".join(b.text.replace("\n", " ") + "\n" for b in blocks) + "\n"

    async def _run(self, service, resource, action, *args):
        params = json.loads(args[args.index("--params") + 1])
        if service == "drive":
            assert params["fileId"] == "doc1" and action == "update"
            self.name = json.loads(args[args.index("--json") + 1])["name"]
            return {"id": "doc1", "name": self.name}
        assert params["documentId"] == "doc1" and resource == "documents"
        if action == "get":
            self.reads += 1
            return {
                "documentId": "doc1",
                "title": self.name,
                "revisionId": "rev",
                "body": {
                    "content": [
                        {
                            "endIndex": 1 + len(self.text.encode("utf-16-le")) // 2,
                            "paragraph": {"elements": [{"textRun": {"content": self.text}}]},
                        }
                    ]
                },
            }
        assert action == "batchUpdate"
        body = json.loads(args[args.index("--json") + 1])
        assert body["writeControl"] == {"requiredRevisionId": "rev"}
        self.writes += 1
        if self.simulate == "concurrent":
            raise RuntimeError("Revision changed")
        if self.simulate == "discard":
            return {}
        for req in body["requests"]:
            raw = self.text.encode("utf-16-le")
            if "deleteContentRange" in req:
                span = req["deleteContentRange"]["range"]
                start, end = (span[key] - 1 for key in ("startIndex", "endIndex"))
                assert end <= len(raw) // 2 - 1
                raw = raw[: start * 2] + raw[end * 2 :]
            if "insertText" in req:
                data = req["insertText"]
                pos = (data["location"]["index"] - 1) * 2
                raw = raw[:pos] + data["text"].encode("utf-16-le") + raw[pos:]
            self.text = raw.decode("utf-16-le")
        return {}


def packet(c, version):
    return RecordingPacket(
        workspace_id=c.workspace_id,
        candidate_id=c.id,
        version=version,
        status="ready",
        script_phrases=[f"Opening {version} 🎤", "The future is here."],
        bullets=["One point"],
        facebook_post="Same post.",
        linkedin_post="LinkedIn.",
        public_safety={"checked": True, "status": "clean"},
    )


@pytest.fixture
async def scenario(editorial_sessionmaker, monkeypatch, tmp_path):
    ws = uuid.uuid4()
    sm = editorial_sessionmaker
    drive = Drive()
    monkeypatch.setattr(settings, "production_google_export", "gws")
    monkeypatch.setattr(settings, "production_doc_team_emails", "")
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    monkeypatch.setattr(export, "GwsDocsClient", lambda binary: drive)
    async with sm() as db:
        c = TopicCandidate(
            workspace_id=ws,
            week_start=date(2026, 9, 7),
            moment_ids=[],
            title="Old title",
            lesson="Lesson",
            audience="coaches",
            public_angle="Angle",
            gates={},
            status="proposed",
            citations_private=[],
        )
        db.add(c)
        await db.flush()
        old = packet(c, 1)
        db.add(old)
        await db.commit()
        await export.export_packet_durable(
            db, old, c, client=drive, docx_dir=tmp_path, docx_url="/private"
        )
        old.status = "superseded"
        c.gates = {"_pitch_revisions": [{"title": c.title}]}
        c.title = "New title"
        fresh = packet(c, 2)
        db.add(fresh)
        await db.commit()
        return sm, ws, c.id, fresh.id, drive


def test_doc_requests_count_utf16_units():
    batch = export._doc_requests([export.DocBlock("title", "🎤"), export.DocBlock("body", "Next")])
    assert batch[2]["insertText"]["location"]["index"] == 4


async def test_sync_uses_one_doc_and_rechecks_in_place_edits(scenario):
    from tce.editorial import doc_sync

    sm, ws, cid, pid, drive = scenario
    assert (await doc_sync.sync_candidate(sm, ws, cid, dry_run=True))["status"] == "pending"
    assert drive.writes == 0
    [saved] = await doc_sync.sync_pending(sm, ws)
    assert saved["status"] == "synced"
    assert drive.name.startswith("New title (v2)")
    assert drive.creates == drive.writes == 1
    assert "Opening 2 🎤" in drive.text and "Opening 1" not in drive.text
    assert drive.text.count("Same post.") == 1
    async with sm() as db:
        current = await db.get(RecordingPacket, pid)
        assert current.google_doc_id == "doc1" and current.google_doc_access["verified"]
        intents = list((await db.scalars(select(ExportIntent))).all())
        assert len(intents) == 2 and all(i.access_readback.get("script_sha256") for i in intents)
        assert all(i.status == "verified" and i.document_id == "doc1" for i in intents)
        assert (await doc_sync.sync_candidate(sm, ws, cid))["status"] == "current"
        reads = drive.reads
        assert not await doc_sync.sync_pending(sm, ws)
        assert drive.reads == reads
        current.script_phrases = ["The owner changed this line."]
        await db.commit()
    [again] = await doc_sync.sync_pending(sm, ws)
    assert again["status"] == "synced"
    assert drive.creates == 1 and drive.writes == 2 and "changed this line" in drive.text


@pytest.mark.parametrize(
    "mode",
    [
        "unverified",
        "workspace",
        "unsafe",
        "edited",
        "permissions",
        "concurrent",
        "discard",
        "retired",
        "recording",
        "disabled",
    ],
)
async def test_never_binds_or_overwrites_wrong_doc(scenario, mode, monkeypatch):
    from tce.editorial import doc_sync

    sm, ws, cid, pid, drive = scenario
    async with sm() as db:
        if mode == "workspace":
            ws = uuid.uuid4()
        if mode == "unverified":
            (await db.scalar(select(ExportIntent))).status = "pending"
        if mode == "unsafe":
            (await db.get(RecordingPacket, pid)).public_safety = {"checked": False}
        if mode == "recording":
            from tce.models.recording_session import RecordingSession

            db.add(
                RecordingSession(
                    workspace_id=ws,
                    candidate_id=cid,
                    packet_id=pid,
                    packet_version=2,
                    status="recording",
                )
            )
        if mode == "retired":
            (await db.get(TopicCandidate, cid)).status = "withdrawn"
        if mode == "disabled":
            monkeypatch.setattr(settings, "production_google_export", "off")
        if mode == "edited":
            drive.text += "Owner note\n"
        if mode == "permissions":
            drive.permissions.append({"type": "anyone", "role": "reader"})
        drive.simulate = mode
        await db.commit()
    outcome = await doc_sync.sync_candidate(sm, ws, cid)
    assert outcome["status"] in {"missing", "skipped", "conflict", "failed"}
    assert drive.writes == (1 if mode in {"concurrent", "discard"} else 0)
    async with sm() as db:
        assert not (await db.get(RecordingPacket, pid)).google_doc_id


async def test_preview_requires_no_write_locks_and_recognizes_legacy_export(scenario):
    from sqlalchemy import event

    from tce.editorial import doc_sync

    sm, ws, cid, pid, drive = scenario
    async with sm() as db:
        intent = await db.scalar(select(ExportIntent))
        intent.access_readback = {"verified": True}
        await db.commit()
        locks = []

        @event.listens_for(db.sync_session, "do_orm_execute")
        def record_locks(state):
            if getattr(state.statement, "_for_update_arg", None) is not None:
                locks.append(state.statement)

        assert (await doc_sync.sync_candidate(db, ws, cid, dry_run=True))["status"] == "pending"
        assert not locks
        assert not drive.writes
        assert not (await db.get(RecordingPacket, pid)).google_doc_id


async def test_recovers_after_doc_body_changed_before_rename(scenario):
    from tce.editorial import doc_sync

    sm, ws, cid, pid, drive = scenario
    async with sm() as db:
        current = await db.get(RecordingPacket, pid)
        topic = await db.get(TopicCandidate, cid)
        await drive.write_blocks("doc1", export.packet_blocks(current, topic))
    assert (await doc_sync.sync_candidate(sm, ws, cid))["status"] == "synced"
    assert drive.name.startswith("New title (v2)")
    assert drive.writes == 0


async def test_filter_known_recordings_before_sync(scenario, monkeypatch):
    from tce.editorial import doc_sync, lineup

    sm, ws, cid, pid, drive = scenario

    async def taken(db, workspace, ids):
        return {cid}

    monkeypatch.setattr(lineup, "taken_candidate_ids", taken)
    assert await doc_sync.sync_pending(sm, ws, limit=1) == []
    assert drive.reads == drive.writes == 0
