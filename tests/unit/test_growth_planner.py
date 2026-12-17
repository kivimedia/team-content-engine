"""Private planning stays in the campaign file and preserves existing editorial work."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from tce.api.routers import growth as api
from tce.hooks import growth_experiment as experiment
from tce.hooks import growth_planner as planner
from tce.models.editorial import RecordingPacket, RecordingUpload, TopicCandidate, VideoPublication

NOW = datetime(2027, 1, 1, tzinfo=UTC)
SLOTS = experiment.build_schedule("2027-01-01")["slots"]


@pytest.mark.parametrize(
    ("title", "detail"),
    [
        ("They know you and they still don't buy", "Me, You and The service"),
        ("Your payment terms", "risk card"),
        ("When your client contradicts themselves, don't quietly pick one", "Cocktails"),
        ("Can AI manage the handoff to a human sales team?", "demo lead card"),
        (
            "Before an assistant answers your clients, decide which messages are yours",
            "Ask the coach",
        ),
    ],
)
def test_specific_shot_lists(title, detail):
    from tce.hooks.growth_creative import creative_kit

    result = creative_kit(owner=True, title=title)
    assert len(result["shot_list"]) == 3
    assert detail in " ".join(result["shot_list"])


def _topic(name, **overrides):
    return {
        "candidate_id": str(uuid.uuid4()),
        "packet_id": str(uuid.uuid4()),
        "title": name,
        "topic": "pricing",
        "audience": "events",
        "format": "walk",
        "length_bucket": "short",
        "reason": "",
        "news": False,
        "expires": None,
        **overrides,
    }


def _state(assignments=None):
    return {"assignments": assignments or {}, "confirmed": {}, "review": {}}


def test_schedule_only_uses_full_matched_pairs_and_preserves_existing():
    a, b, c = _topic("One"), _topic("Two"), _topic("Three")
    prior = {k: a[k] for k in (*planner.GROUP, "candidate_id")}
    state = _state({"w1-2": prior})
    result, left = planner.propose(SLOTS, state, [a, b, c], NOW)
    assert list(result) == ["w2-2"]
    assert result["w2-2"]["candidate_id"] == b["candidate_id"]
    assert len(left) == 18 and all(left.values())
    assert state == _state({"w1-2": prior})


@pytest.mark.parametrize("field", planner.GROUP)
def test_no_unmatched_pairs(field):
    a, b = _topic("One"), _topic("Two")
    b[field] = "different"
    assert planner.propose(SLOTS, _state(), [a, b], NOW)[0] == {}


def test_no_reuse_and_expire_against_scheduled_release():
    early = datetime.fromisoformat(SLOTS[0]["scheduled_at"])
    a = _topic("One", news=True, topic="news", expires=early.isoformat())
    b = _topic("Two", news=True, topic="news", expires=(early + timedelta(days=9)).isoformat())
    state = _state()
    assert not planner.propose(SLOTS, state, [a, b], NOW)[0]
    a["expires"] = (early + timedelta(minutes=30)).isoformat()
    added, left = planner.propose(SLOTS, state, [a, b], NOW)
    assert list(added) == ["w1-1", "w2-1"]
    assert len(left) == 18
    state["assignments"] = added
    assert planner.propose(SLOTS, state, [a, b], NOW)[0] == {}
    assert planner.readiness(SLOTS, state, [a, b], NOW)["w1-1"]["recordable"]
    a["expires"] = early.isoformat()
    assert not planner.readiness(SLOTS, state, [a, b], NOW)["w1-1"]["recordable"]


def test_manual_campaign_audience_does_not_guess_at_untagged_scripts():
    a, b = _topic("One", audience=None), _topic("Two", audience=None)
    assert not planner.propose(SLOTS, _state(), [a, b], NOW)[0]
    state = _state({"w1-1": {"candidate_id": a["candidate_id"]}})
    assert not planner.readiness(SLOTS, state, [a], NOW)["w1-1"]["recordable"]
    state["assignments"]["w1-1"]["audience"] = "both"
    assert planner.readiness(SLOTS, state, [a], NOW)["w1-1"]["recordable"]
    a["reason"] = "No ready script."
    assert not planner.readiness(SLOTS, state, [a], NOW)["w1-1"]["recordable"]


def _insert(db, ws, title, **values):
    c = TopicCandidate(
        id=uuid.uuid4(),
        workspace_id=ws,
        week_start=NOW.replace(tzinfo=None),
        title=title,
        gates={"_video_format": "short"},
        lesson="Set the price.",
        public_angle="Separate the package.",
        moment_ids=[],
        audience="event_owners",
        **values,
    )
    p = RecordingPacket(
        id=uuid.uuid4(),
        candidate_id=c.id,
        workspace_id=ws,
        version=1,
        bullets=["A"],
        script_phrases=["A real lesson."],
        status="ready",
        public_safety={"checked": True, "status": "clean", "issues": []},
    )
    db.add_all([c, p])
    return c, p


async def test_one_query_owner_ready_and_latest_only(editorial_session):
    db, ws = editorial_session, uuid.uuid4()
    _insert(db, uuid.uuid4(), "Foreign")
    _insert(db, ws, "Already posted", status="published")
    _insert(db, ws, "Technical validation demo")
    _insert(db, ws, "Calibration", origin="calibration")
    _insert(db, ws, "Rejected", status="rejected")
    old, _ = _insert(db, ws, "New unsafe revision")
    db.add(
        RecordingPacket(
            candidate_id=old.id,
            workspace_id=ws,
            version=2,
            bullets=["b"],
            script_phrases=["b"],
            status="draft",
        )
    )
    _, unsafe = _insert(db, ws, "Unchecked")
    unsafe.public_safety = {}
    _insert(db, ws, "Ready")
    for title, queued in (("Resting take", False), ("Queued post", True)):
        topic, _ = _insert(db, ws, title)
        upload = RecordingUpload(
            id=uuid.uuid4(),
            workspace_id=ws,
            candidate_id=topic.id,
            original_filename="video.mp4",
            storage_path="private",
            sha256=uuid.uuid4().hex,
        )
        db.add(upload)
        if queued:
            upload.archived_at = NOW.replace(tzinfo=None)
            db.add(
                VideoPublication(
                    workspace_id=ws,
                    platform="instagram",
                    status="scheduled",
                    upload_id=upload.id,
                    candidate_id=topic.id,
                )
            )
    await db.commit()
    queries = []
    engine = db.get_bind()

    def count(*args):
        queries.append(1)

    event.listen(engine, "before_cursor_execute", count)
    try:
        rows = await planner.inventory(db, ws)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(queries) == 1
    assert [r["title"] for r in rows if not r["reason"]] == ["Ready"]
    assert not any(r["title"] == "Foreign" for r in rows)


async def test_commit_adds_only_empty_slots_retry_and_conflict(
    editorial_session, tmp_path, monkeypatch
):
    ws, db = uuid.uuid4(), editorial_session
    monkeypatch.setattr(api, "_path", lambda _: tmp_path / "growth.json")
    monkeypatch.setattr(
        api,
        "_summary",
        lambda: {"account_id": "owner", "day_zero": datetime.now(UTC).date().isoformat()},
    )
    first, p = _insert(db, ws, "First pricing example")
    _insert(db, ws, "Second pricing example")
    await db.commit()
    r = await api.plan(api.Change(revision=0), ws, db)
    assert r["revision"] == 1 and len(r["added"]) == 2 and len(r["unfilled"]) == 18
    original = api._path(ws).read_bytes()
    assert (await api.plan(api.Change(revision=1), ws, db))["added"] == []
    with pytest.raises(HTTPException) as conflict:
        await api.plan(api.Change(revision=0), ws, db)
    assert conflict.value.status_code == 409
    assert api._path(ws).read_bytes() == original
    await db.refresh(first)
    await db.refresh(p)
    assert first.status == "proposed" and p.status == "ready" and p.version == 1
    api._commit(ws, 1, lambda s: s.update(review={"paused": True}))
    with pytest.raises(HTTPException) as paused:
        await api.plan(api.Change(revision=2), ws, db)
    assert paused.value.status_code == 409
