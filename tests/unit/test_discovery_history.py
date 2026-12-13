"""Repeated weekly uploads, cold starts and the boundary between current and past examples."""

from datetime import UTC, datetime, timedelta
import uuid

from tce.hooks import discovery as d

NOW = datetime(2026, 12, 12, 10, tzinfo=UTC)


def sample(channel, index, at, age=72, views=1000):
    return {
        "channel_id": channel,
        "channel": f"Studio {channel}",
        "video_id": f"{channel}{index:010d}",
        "title": "What installation costs",
        "published_at": (at - timedelta(hours=age)).isoformat(),
        "observed_at": at.isoformat(),
        "views": views,
        "seconds": 33,
        "fits": True,
    }


def weekly(channel, at):
    return [sample(channel, i, at - i * d.WEEK, views=1000 if not i else 200) for i in range(4)]


def data_for(*rows):
    return {
        "samples": list(rows),
        "state": "ok",
        "observed_at": NOW.isoformat(),
        "reviews": {},
    }


def reviewed(data, *items):
    for row in items:
        data["reviews"][row["video_id"]] = {
            "reviewed_at": row["observed_at"],
            "format_id": "what-it-costs",
            "opening": "Shows an arch.",
            "proof": "Shows the materials.",
            "next_step": "Ask for an itemized quote.",
        }


def test_four_weekly_uploads_have_three_comparisons_and_only_one_current_candidate():
    data = data_for(*weekly("A", NOW))
    d._prune(data, NOW)
    current = d._candidates(data, NOW)
    assert len(current) == 1 and current[0]["eligible_for_review"]
    assert len(current[0]["comparisons"]) == 3
    d._prune(data, NOW + timedelta(days=28))
    assert not data["samples"]


def test_young_clip_gets_one_bounded_second_look():
    early = sample("A", 1, NOW - d.WEEK, age=8)
    recheck = sample("A", 1, NOW, age=176)
    assert early["published_at"] == recheck["published_at"]
    assert not d._candidates(data_for(recheck), NOW)
    peers = [sample("A", n, NOW, 180 + n, views=150) for n in range(2, 5)]
    result = d._candidates(data_for(early, recheck, *peers), NOW)
    assert len(result) == 1 and result[0]["eligible_for_review"]
    old = sample("A", 1, NOW, age=193)
    assert not d._candidates(data_for(early, old), NOW)
    mature = sample("A", 1, NOW - d.WEEK, age=13)
    assert not d._candidates(data_for(mature, sample("A", 1, NOW, 181)), NOW)


def test_recent_observations_survive_a_second_scan_without_duplicating_a_video():
    a = sample("A", 1, NOW - timedelta(hours=3), age=20)
    b = sample("A", 1, NOW, age=23)
    c = sample("C", 2, NOW - timedelta(days=6))
    result = d._candidates(data_for(a, b, c), NOW)
    assert len(result) == 2
    assert {r["observed_at"] for r in result} == {b["observed_at"], c["observed_at"]}


def test_a_prior_review_can_only_support_a_current_winner(monkeypatch):
    fresh = weekly("A", NOW)
    past = [sample("B", i, NOW - d.WEEK, 72 + i, 1000 if not i else 200) for i in range(4)]
    data = data_for(*fresh, *past)
    reviewed(data, past[0])
    assert not d._status(data, NOW)["patterns"]
    reviewed(data, fresh[0])
    result = d._status(data, NOW)
    assert result["videos"] == 1 and result["reviewed"] == 1
    assert result["patterns"][0]["creators"] == 2
    monkeypatch.setattr(d, "_now", lambda: NOW)
    monkeypatch.setattr(d, "_read", lambda ws: data)
    assert [s["kind"] for s in d.signals(uuid.uuid4())] == ["trend"]
    assert not d._status(data, NOW + d.WEEK)["patterns"]
    data["observed_at"] = (NOW + d.WEEK).isoformat()
    assert not d._status(data, NOW + d.WEEK)["patterns"]
    data["observed_at"] = NOW.isoformat()
    past[0]["views"] = 199
    assert not d._status(data, NOW)["patterns"]


def test_expired_or_same_channel_evidence_cannot_corroborate():
    fresh = weekly("A", NOW)
    for channel, when in (("A", NOW - d.WEEK), ("B", NOW - timedelta(days=28))):
        past = [sample(channel, i + 10, when, 72 + i, 1000 if not i else 200) for i in range(4)]
        data = data_for(*fresh, *past)
        reviewed(data, fresh[0], past[0])
        assert not d._status(data, NOW)["patterns"]


def test_a_verified_weekly_hit_survives_its_oldest_comparisons_expiry(tmp_path, monkeypatch):
    ws = uuid.uuid4()
    monkeypatch.setattr(d.library.settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(d, "_now", lambda: NOW)
    week1 = weekly("A", NOW)
    state = data_for(*week1)
    with d._exclusive(ws):
        d._save(ws, state)
    obs = {
        "video_id": week1[0]["video_id"],
        "observed_at": NOW.isoformat(),
        "watched": True,
        "opening": "Shows the arch.",
        "proof": "Shows the invoice.",
        "next_step": "Ask for an estimate.",
        "format_id": "what-it-costs",
    }
    assert not d.review(ws, [obs])["patterns"]
    state = d._read(ws)
    next_week = NOW + d.WEEK
    d._prune(state, next_week)
    week2 = weekly("B", next_week)
    state["samples"] += week2
    state["observed_at"] = next_week.isoformat()
    reviewed(state, week2[0])
    result = d._status(state, next_week)
    assert result["patterns"][0]["creators"] == 2
    assert result["patterns"][0]["examples"][1]["historical"]
    assert result["videos"] == 1
