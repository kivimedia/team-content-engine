"""Trend originals, not platform totals or guessed attributions."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tce.hooks import business_results as results
from tce.hooks import library
from tce.models.editorial import PublicationReceipt, RecordingUpload, TopicCandidate, VideoPublication
from tce.settings import settings

NOW = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
FIRST = NOW - timedelta(days=10)
URL = "https://instagram.com/reel/example"
TOTALS = dict(window="seven_day", qualified_replies=4, inquiries=3, quotes=2, bookings=1, evidence="crm")


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return uuid.uuid4()


def candidate(ws, **plan):
    return TopicCandidate(
        id=uuid.uuid4(), workspace_id=ws, week_start=FIRST, moment_ids=[], title="Buyer question",
        lesson="A useful answer", audience="both", public_angle="Price",
        gates={"_studio_draft": {"format_id": "what-it-costs", "ready_id": "example",
                                 "reference_ids": ["one"], **plan}},
    )


def upload(c):
    return RecordingUpload(
        id=uuid.uuid4(), workspace_id=c.workspace_id, candidate_id=c.id, original_filename="video.mp4",
        storage_path="private", sha256=uuid.uuid4().hex, render_ref="v2",
        edit_plan={"studio_revisions": {"v1": {"state": "applied", "hook_id": "proof-pop"}}},
    )


def receipt(c, external="first", at=FIRST, **kwargs):
    return PublicationReceipt(
        workspace_id=c.workspace_id, candidate_id=c.id, platform="instagram",
        published_at=at, external_post_id=external, **kwargs,
    )


async def test_reposts_are_one_original_with_one_verified_outcome(ws, editorial_session):
    db = editorial_session
    c = candidate(ws, prep_seconds=14)
    u = upload(c)
    binding = {"upload_id": str(u.id), "render_ref": "v1"}
    db.add_all([
        c, u, candidate(uuid.uuid4()), candidate(ws, format_id=None),
        VideoPublication(workspace_id=ws, platform="instagram", upload_id=u.id, status="posted",
                         external_id="first", posted_at=FIRST, url=URL),
        VideoPublication(workspace_id=ws, platform="facebook", upload_id=u.id, status="scheduled",
                         external_id="not-live", posted_at=FIRST),
        receipt(c, url=URL + "/?ref=private", outcome={"studio_opening": binding}),
        receipt(c, "repost", NOW - timedelta(days=1), url=URL + "2"),
    ])
    await db.commit()
    observation = {**binding, "candidate_id": str(c.id), "platform": "instagram", "post_url": URL,
                   "metric": "skip_rate", "value": 19.2, "exposures": 100, "organic": True,
                   "published_on": str(FIRST.date()), "observed_on": str(NOW.date())}
    library.write_store(ws, {"studio_research": {"outcomes": {
        "ok": observation, "wrong": dict(observation, render_ref="v2"),
    }}})
    first = await results.page(db, ws)
    row, = first["originals"]
    assert row["day7_due"] and len(row["posts"]) == 2 and row["status"] == "published"
    assert row["posts"][0]["receipt_ids"] and row["posts"][0]["publication_ids"]
    assert row["posts"][0]["render_ref"] == "v1"
    assert row["uploads"][0]["render_ref"] == "v2"
    assert row["posts"][1]["render_ref"] is None
    assert [m["value"] for m in row["metrics"]] == [19.2]
    assert "private" not in json.dumps(first)
    assert first["summary"]["measured"] == 0 and first["summary"]["missing"] == 1
    data = dict(TOTALS, candidate_id=str(c.id), retakes=2, edits=0)
    for _ in range(2):
        await results.record(db, ws, data)
    await results.record(db, ws, {**data, "window": "latest", "bookings": 2})
    await library.toggle_favorite(ws, "big-number", True)
    page = await results.page(db, ws)
    assert page["summary"]["bookings"] == page["by_format"][0]["bookings"] == 2
    assert page["summary"]["measured"] == page["summary"]["published"] == 1
    row = page["originals"][0]
    assert row["seven_day"]["bookings"] == 1 and not row["day7_due"]
    assert row["latest"]["bookings"] == 2 and row["retakes"] == 2 and row["edits"] == 0
    assert row["owner_seconds"] == 14 and row["recording_seconds"] is None
    assert row["metrics"][0]["value"] == 19.2
    assert (await results.page(db, uuid.uuid4()))["originals"] == []


async def test_missing_conflicting_or_unverified_proof_never_gets_credit(ws, editorial_session):
    db = editorial_session
    a, b, hidden = candidate(ws), candidate(ws), candidate(ws)
    hidden.origin = "technical_validation"
    ua = upload(a)
    db.add_all([a, b, hidden, ua, receipt(a, url=URL), receipt(b, "other", url=URL + "/"),
                VideoPublication(workspace_id=ws, platform="youtube", upload_id=ua.id,
                                 candidate_id=b.id, status="posted", posted_at=FIRST, external_id="mixed")])
    await db.commit()
    page = await results.page(db, ws)
    assert len(page["originals"]) == 2 and page["summary"]["published"] == 0
    assert all(not row["posts"] for row in page["originals"])
    with pytest.raises(library.HookError):
        await results.record(db, ws, dict(TOTALS, candidate_id=a.id))
    with pytest.raises(library.HookError):
        await results.record(db, uuid.uuid4(), dict(candidate_id=a.id, owner_seconds=10))
    changed = await results.record(db, ws, dict(candidate_id=b.id, abandoned=True))
    assert changed["summary"]["abandoned"] == 1


async def test_strict_windows_counts_and_non_personal_proof(ws, editorial_session):
    db = editorial_session
    c = candidate(ws)
    db.add_all([c, receipt(c, at=NOW - timedelta(days=1))])
    await db.commit()
    data = dict(TOTALS, candidate_id=c.id, window="latest")
    for invalid in ({"window": "seven_day"}, {"owner_seconds": -1}, {"retakes": True},
                    {"quotes": 0.5}, {"evidence": "checked_none"}, {"bookings": None},
                    {"evidence": "someone@example.com"}, {"abandoned": True}, {"note": "personal"}):
        with pytest.raises(library.HookError):
            await results.record(db, ws, {**data, **invalid})
    page = await results.record(db, ws, dict(data, qualified_replies=0, inquiries=0,
                                             quotes=0, bookings=0, evidence="checked_none"))
    assert page["summary"]["measured"] == 1 and page["summary"]["bookings"] == 0
    assert "someone@example.com" not in library.store_path(ws).read_text()


async def test_recording_effort_once_per_session_and_override(ws, editorial_session):
    from tce.models.recording_session import RecordingSession

    c = candidate(ws, prep_seconds=10)
    packet = uuid.uuid4()
    db = editorial_session
    db.add(c)
    for take, elapsed in enumerate((12.1, 18.2), start=1):
        db.add(RecordingSession(workspace_id=ws, candidate_id=c.id, packet_id=packet,
                                retake_index=take, status="finished", packet_version=1,
                                active_duration_s=elapsed))
    db.add(RecordingSession(workspace_id=uuid.uuid4(), candidate_id=c.id, packet_id=packet,
                            packet_version=1, active_duration_s=999))
    await db.commit()
    row, = (await results.page(db, ws))["originals"]
    assert row["recording_seconds"] == 30 and row["owner_seconds"] == 40 and row["retakes"] == 1
    row, = (await results.record(db, ws, dict(candidate_id=c.id, owner_seconds=70)))["originals"]
    assert row["recording_seconds"] == 30 and row["owner_seconds"] == 70


async def test_prior_check_followed_by_full_week_and_later_result(ws, editorial_session, monkeypatch):
    db = editorial_session
    c = candidate(ws, edits=2)
    db.add_all([c, receipt(c)])
    await db.commit()

    class Clock(datetime):
        offset = 3

        @classmethod
        def now(cls, tz=None):
            return (FIRST + timedelta(days=cls.offset)).replace(tzinfo=UTC)

    monkeypatch.setattr(results, "datetime", Clock)
    data = dict(TOTALS, candidate_id=c.id)
    await results.record(db, ws, dict(data, window="latest", bookings=0))
    Clock.offset = 7
    first_week = await results.record(db, ws, data)
    assert first_week["summary"]["bookings"] == 1
    assert first_week["originals"][0]["script_edits"] == 2
    Clock.offset = 15
    with pytest.raises(library.HookError):
        await results.record(db, ws, dict(data, window="latest", bookings=0))
    later = await results.record(db, ws, dict(data, window="latest", bookings=2))
    assert later["summary"]["bookings"] == 2
    assert later["originals"][0]["seven_day"]["bookings"] == 1


def test_week_one_rates_only_use_matching_confirmed_windows_and_complete_effort():
    from tce.hooks.business_results import _week_one

    counts = dict(qualified_replies=4, inquiries=2, quotes=1, bookings=1)
    rows = [
        dict(seven_day=counts, owner_seconds=120, owner_time_source="combined"),
        dict(seven_day=counts, owner_seconds=10, owner_time_source="prep"),
        dict(seven_day=None, owner_seconds=60, owner_time_source="manual"),
    ]
    rates = _week_one(rows)
    assert rates["originals"] == 2 and rates["timed"] == 1
    assert rates["per_original"]["inquiries"] == 2
    assert rates["per_minute"]["inquiries"] == 1
    assert rates["per_minute"]["bookings"] == 0.5
    assert _week_one(rows[1:])["per_minute"]["quotes"] is None
