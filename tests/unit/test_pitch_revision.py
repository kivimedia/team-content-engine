"""Only the requested pitch can return to review, with owner edits and recordings intact."""

import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from tce.editorial import briefs, inbox, lineup, voice_agent
from tce.editorial.pitch_revision import apply_revision
from tce.models.editorial import RecordingPacket
from tce.models.editorial_workspace import TopicDecisionChange
from tce.settings import settings
from tests.unit.test_editorial_lineup import WEEK, add_candidate

REVISION = {
    "request_id": "request-one",
    "lesson": "Show one line that changes the booking conversation.",
    "public_angle": "Compare the original offer with the revised one.",
    "title": "Which line would you send?",
}


async def waiting(db, monkeypatch):
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    c = await add_candidate(db, ws, "Before", rank=12, editor_notes="My words")
    d = await inbox.decide(
        db, ws, c.id, decision="improve", note="Use my example", decided_by="ziv"
    )
    d.week_place = {"slot": "primary", "rank": 3}
    await voice_agent.record_decision_change(db, ws, c.id, before=None, after="improve", by="ziv")
    c.gates = {
        **c.gates,
        "_video_format": "short",
        "_pitch_request": {
            "id": REVISION["request_id"],
            "state": "writing",
            "research_id": str(uuid.uuid4()),
            "lesson": c.lesson,
            "title": c.title,
            "public_angle": c.public_angle,
            "note": d.note,
        },
    }
    await db.flush()
    return ws, c, d


async def test_returns_once_without_changing_week_packet_owner_fields_or_original_brief(
    editorial_session, monkeypatch
):
    db = editorial_session
    ws, c, d = await waiting(db, monkeypatch)
    c.status = "selected"
    packet = RecordingPacket(
        workspace_id=ws,
        candidate_id=c.id,
        version=1,
        status="ready",
        bullets=["My cue"],
        script_phrases=["My script"],
    )
    db.add(packet)
    week = await lineup.ensure_lineup(db, ws, WEEK)
    revision = week.revision
    seeded = await briefs.ensure_brief(db, ws, c)
    original = dict(seeded.brief)
    edited = await briefs.write_version(
        db,
        ws,
        c.id,
        parent_version=seeded.version,
        origin="manual",
        created_by="ziv",
        brief={**original, "cta": "My CTA", "takeaway": "My takeaway"},
    )
    await db.commit()
    assert await apply_revision(db, ws, c.id, **REVISION)
    assert db.in_transaction()
    assert not await apply_revision(db, ws, c.id, **REVISION)
    assert c.title == REVISION["title"] and c.lesson == REVISION["lesson"]
    assert c.public_angle == REVISION["public_angle"]
    assert c.gates["_video_format"] == "short" and "_pitch_request" not in c.gates
    [saved] = c.gates["_pitch_revisions"]
    assert datetime.fromisoformat(saved["updated_at"]).tzinfo is None
    assert saved == {
        "request_id": "request-one",
        "updated_at": saved["updated_at"],
        "title": "Before",
        "lesson": original["big_idea"],
        "public_angle": original["distinctive_perspective"],
    }
    assert c.status == "selected" and c.rank == 12 and c.editor_notes == "My words"
    assert d.decision is None and d.note == "Use my example" and d.previous_decision == "improve"
    assert d.week_place == {"slot": "primary", "rank": 3}
    assert d.decided_by == "tce" and d.decided_at == datetime.fromisoformat(saved["updated_at"])
    assert week.revision == revision and await lineup.list_items(db, ws, week.id) == []
    assert (
        packet.script_phrases == ["My script"] and packet.status == "ready" and packet.version == 1
    )
    current = await briefs.latest_version(db, ws, c.id)
    assert current.parent_version == edited.version and current.created_by == "tce"
    assert current.brief == {
        **edited.brief,
        "topic": c.title,
        "big_idea": c.lesson,
        "distinctive_perspective": c.public_angle,
    }
    assert seeded.brief == original and edited.brief["topic"] == "Before"
    events = (
        await db.scalars(
            select(TopicDecisionChange)
            .where(TopicDecisionChange.candidate_id == c.id)
            .order_by(TopicDecisionChange.seq)
        )
    ).all()
    assert [(e.before, e.after, e.decided_by) for e in events] == [
        (None, "improve", "ziv"),
        ("improve", None, "tce"),
    ]
    assert (await inbox.list_topics(db, ws, filter_key="improve"))["total"] == 0
    [row] = (await inbox.list_topics(db, ws, filter_key="best"))["topics"]
    assert row["title"] == c.title and row["big_idea"] == c.lesson


@pytest.mark.parametrize("protected", ["approved", "edited_title", "owner_override"])
async def test_preserves_manual_titles_and_the_original_news_expiry(
    editorial_session, monkeypatch, protected
):
    db = editorial_session
    ws, c, d = await waiting(db, monkeypatch)
    c.freshness_role = "news"
    expires = c.expires_at = datetime(2026, 1, 1)
    if protected == "approved":
        c.gates = {**c.gates, "_title_acceptances": [{"after": c.title}]}
    elif protected == "owner_override":
        c.origin = "owner_override"
    else:
        old = await briefs.ensure_brief(db, ws, c)
        await briefs.write_version(
            db,
            ws,
            c.id,
            brief={**old.brief, "topic": "My custom topic"},
            parent_version=old.version,
            origin="manual",
            created_by="ziv",
        )
    await db.flush()
    assert await apply_revision(db, ws, c.id, **REVISION)
    assert c.title == "Before" and c.lesson == REVISION["lesson"]
    assert c.expires_at == expires and c.freshness_role == "news" and d.decision is None
    if protected == "edited_title":
        assert (await briefs.latest_version(db, ws, c.id)).brief["topic"] == "My custom topic"


@pytest.mark.parametrize(
    "reason",
    [
        "foreign",
        "client",
        "request",
        "note",
        "decision",
        "title",
        "lesson",
        "public_angle",
        "withdrawn",
        "published",
        "take",
        "recording",
        "ineligible",
        "unsafe",
        "empty",
        "unchanged",
    ],
)
async def test_refuses_stale_or_unsafe_work_without_removing_the_request(
    editorial_session, monkeypatch, reason
):
    db = editorial_session
    ws, c, d = await waiting(db, monkeypatch)
    changes = dict(REVISION)
    if reason == "foreign":
        ws = uuid.uuid4()
        monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    elif reason == "client":
        monkeypatch.setattr(settings, "owner_workspace_ids", "")
    elif reason == "request":
        changes["request_id"] = "an older click"
    elif reason == "note":
        d.note = "An edit from the phone"
    elif reason == "decision":
        d.decision = "discuss"
    elif reason in ("title", "lesson", "public_angle"):
        setattr(c, reason, "An edit from the phone")
    elif reason in ("withdrawn", "published"):
        c.status = reason
    elif reason in ("take", "recording"):

        async def has_take(*args):
            return {c.id}

        attr = "taken_candidate_ids" if reason == "take" else "on_the_way_candidate_ids"
        monkeypatch.setattr(lineup, attr, has_take)
    elif reason == "ineligible":
        c.citations_private = []
    elif reason == "unsafe":
        changes["lesson"] = "Email this person at private@example.org"
    elif reason == "empty":
        changes["lesson"] = " "
    elif reason == "unchanged":
        changes["lesson"] = c.lesson
    await db.flush()
    previous = (c.title, c.lesson, c.public_angle, d.decision, d.note, c.gates.copy())
    assert not await apply_revision(db, ws, c.id, **changes)
    assert (c.title, c.lesson, c.public_angle, d.decision, d.note, c.gates) == previous
    assert len((await db.scalars(select(TopicDecisionChange))).all()) == 1
