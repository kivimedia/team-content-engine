from __future__ import annotations

from datetime import datetime, UTC, timedelta
import json
import uuid

import httpx
import pytest

from tce.hooks import discovery as d
from tce.hooks import discovery_feed as feed
from tce.hooks import library, studio_research
from tce.settings import settings


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    ws = uuid.uuid4()
    at = [datetime(2026, 12, 12, 10, 15, tzinfo=UTC)]
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    monkeypatch.setattr(d, "_now", lambda: at[0])
    monkeypatch.setattr(studio_research, "_day", lambda: at[0].date())
    monkeypatch.setattr(d.trending, "youtube_key", lambda: "offline")
    monkeypatch.delenv("TCE_TREND_PILOTS", raising=False)
    return feed.workspaces()[0], at


def sample(at, i, n, views=100, hours=80):
    return {
        "video_id": f"v{i:05d}{n:05d}",
        "channel_id": "UC" + str(i).zfill(22),
        "title": "Pricing a wedding package",
        "channel": f"Studio {i}",
        "views": views,
        "seconds": 42,
        "published_at": (at - timedelta(hours=hours)).isoformat(),
        "observed_at": at.isoformat(),
        "fits": True,
    }


def rows(at):
    return [
        sample(at, i, j, views=200 if j == 0 else 100, hours=80 + j)
        for i in (1, 2)
        for j in range(4)
    ]


def observation(row):
    return {
        "video_id": row["video_id"],
        "observed_at": row["observed_at"],
        "watched": True,
        "format_id": "what-it-costs",
        "opening": "Shows a balloon arch in a venue.",
        "proof": "The invoice shows the installation fee.",
        "next_step": "Ask for an itemized quote.",
    }


def test_success_refresh_review_and_expiration(setup, monkeypatch):
    focus, at = setup
    ws = focus.workspace
    calls = []

    def scan(self, f, stamp):
        calls.append(f.workspace)
        return rows(stamp), 2

    monkeypatch.setattr(feed.YouTube, "collect", scan)
    assert d.summary(ws)["state"] == "never"
    assert not d._path(ws).exists()
    result = d.refresh(focus)
    assert result["state"] == "ok" and result["videos"] == 8
    assert not result["patterns"]
    assert d.refresh(focus)["skipped"] and calls == [ws, ws]
    assert not library.store_path(ws).exists()  # no API writer collision
    assert d.summary(uuid.uuid4())["videos"] == 0

    best = [v for v in d.review_queue(ws) if v["exceeds_comparisons"]]
    assert len(best) == 2
    first, second = map(observation, best)
    assert not d.review(ws, [first])["patterns"]
    result = d.review(ws, [second])
    assert result["patterns"][0]["creators"] == 2
    ex = result["patterns"][0]["examples"][0]
    assert len(ex["comparisons"]) == 3
    assert all(p["url"].startswith("https://youtu.be/") for p in ex["comparisons"])
    assert ex["opening"] == first["opening"]
    assert len([s for s in d.signals(ws) if s["kind"] == "trend"]) == 2
    sig = "weekly-" + first["video_id"]
    assert studio_research.selected_signals(ws, [sig])[0]["origin"] == "Weekly YouTube research"
    assert not d.signals(uuid.uuid4())
    at[0] += timedelta(days=7)
    assert d.summary(ws)["state"] == "stale"
    assert not d.summary(ws)["patterns"] and not d.signals(ws)
    with pytest.raises(library.HookError):
        studio_research.selected_signals(ws, [sig])
    with pytest.raises(ValueError):
        d.review(ws, [first])
    d.refresh(focus)
    assert calls == [ws] * 4


def test_bad_review_is_atomic_and_no_titles_or_views_become_patterns(setup, monkeypatch):
    scope, at = setup
    ws = scope.workspace
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: (rows(at[0]), 2))
    d.refresh(scope)
    a, b = map(observation, d.review_queue(ws)[:2])
    for change in (
        {"watched": False},
        {"proof": ""},
        {"video_id": "missing"},
        {"format_id": "fake"},
        {"observed_at": "2026-01-01"},
        {"next_step": "https://example.org"},
    ):
        with pytest.raises(ValueError):
            d.review(ws, [a, {**b, **change}])
        assert d.summary(ws)["reviewed"] == 0
    d.review(ws, [a, {**b, "format_id": "never-again"}])
    assert not d.summary(ws)["patterns"]


def test_comparable_ages_distinct_earlier_uploads_and_long_or_later_exclusions(setup):
    _, at = setup
    best = sample(at[0], 1, 0)
    peers = [
        sample(at[0], 2, 0, hours=85),
        sample(at[0], 1, 1, hours=120),
        sample(at[0], 1, 2, hours=77),
        sample(at[0], 1, 3, hours=85),
        sample(at[0], 1, 3, hours=86),
        {**sample(at[0], 1, 4, hours=86), "seconds": 130},
        sample(at[0] - timedelta(days=7), 1, 5, hours=81),
    ]
    assert len(d._peers({"samples": peers}, best)) == 2
    assert not d._peers({"samples": peers}, sample(at[0], 1, 0, hours=2))
    # One creator with two standouts still cannot establish a repeat.
    x = dict(best, review=observation(best), exceeds_comparisons=True)
    assert not d._patterns([x, {**x, "video_id": "other"}])


def test_failure_retries_without_redating_old_samples(setup, monkeypatch):
    scope, at = setup
    ws = scope.workspace
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: (rows(at[0]), 2))
    d.refresh(scope)
    first = d.summary(ws)["observed_at"]
    at[0] += timedelta(days=7)
    monkeypatch.setattr(d.trending, "youtube_key", lambda: "")
    result = d.refresh(scope)
    assert result["state"] == "failed" and result["observed_at"] == first
    assert result["videos"] == 0 and not d.signals(ws)
    assert d.refresh(scope)["skipped"]
    at[0] += timedelta(days=22)
    d.refresh(scope)
    assert d._read(ws)["samples"] == []


def test_eligible_pilots_only(setup, monkeypatch):
    focus, _ = setup
    pilot = uuid.uuid4()
    monkeypatch.setenv(
        "TCE_TREND_PILOTS", json.dumps({str(pilot): {"queries": ["wedding florist"]}})
    )
    with pytest.raises(ValueError):
        feed.workspaces()
    monkeypatch.setattr(settings, "studio_pilot_workspaces", str(pilot))
    assert feed.workspaces() == [focus, feed.Focus(pilot, ("wedding florist",), (), False)]
    monkeypatch.setenv("TCE_TREND_PILOTS", json.dumps({str(pilot): {"queries": ["a@example.com"]}}))
    with pytest.raises(ValueError):
        feed.workspaces()


def test_offline_transport_resolves_channels_and_bounds_reads(setup):
    focus, at = setup
    cid = "UC" + "a" * 22
    seed = focus.seeds[0]
    calls = []

    def mock(req):
        assert req.url.host == "www.googleapis.com" and "key" not in req.url.params
        assert req.headers.get("x-goog-api-key") == "offline"
        kind = req.url.path.split("/")[-1]
        calls.append(kind)
        q = req.url.params
        if kind == "search":
            items = [{"id": {"videoId": "x" * 11}}]
        elif kind == "channels":
            assert q["id"] == cid
            items = [{"id": cid, "contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}]
        elif kind == "playlistItems":
            assert q["playlistId"] == "uploads"
            items = [{"contentDetails": {"videoId": "z" * 11}}]
        else:
            assert kind == "videos" and len(q["id"].split(",")) <= 50
            items = [
                {
                    "id": v,
                    "snippet": {
                        "channelId": cid,
                        "channelTitle": "Coaching",
                        "publishedAt": (at[0] - timedelta(days=2 if v != seed else 80)).isoformat(),
                        "title": "How to improve customer bookings",
                    },
                    "contentDetails": {"duration": "PT46S"},
                    "statistics": {"viewCount": "200"},
                    "status": {"privacyStatus": "public"},
                }
                for v in q["id"].split(",")
                if v == seed or v in ("x" * 11, "z" * 11)
            ]
        return httpx.Response(200, json={"items": items})

    with httpx.Client(transport=httpx.MockTransport(mock)) as http:
        api = feed.YouTube(http, "offline")
        found, channels = api.collect(focus, at[0])
        assert channels == 1 and calls.count("search") == 2
        assert [v["video_id"] for v in found] == ["x" * 11, "z" * 11]
        assert all(v["fits"] and "description" not in v for v in found)
        with pytest.raises(RuntimeError):
            api.get("search")
        api.calls = feed.MAX_CALLS
        with pytest.raises(RuntimeError):
            api.get("videos")


def test_repeated_new_format_remains_an_unimplemented_nomination(setup, monkeypatch):
    scope, at = setup
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: (rows(at[0]), 2))
    items = []
    d.refresh(scope)
    for v in d.review_queue(scope.workspace)[:2]:
        items.append(
            dict(
                observation(v), format_id="candidate-reverse-quote", format_name="Reverse the quote"
            )
        )
    with pytest.raises(ValueError):
        d.review(scope.workspace, [items[0], {**items[1], "format_name": "Another idea"}])
    candidate = d.review(scope.workspace, items)["patterns"][0]
    assert candidate["candidate"] and candidate["name"] == "Reverse the quote"
    assert candidate["format_id"] not in d.formats.BY_ID


def test_low_view_outliers_do_not_become_recommendations(setup, monkeypatch):
    scope, at = setup
    tiny = [{**s, "views": s["views"] // 4} for s in rows(at[0])]
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: (tiny, 2))
    result = d.refresh(scope)
    assert result["awaiting_review"] == 0
    outliers = [v for v in d.review_queue(scope.workspace) if v["exceeds_comparisons"]]
    assert len(outliers) == 2 and not any(v["eligible_for_review"] for v in outliers)
    assert not d.review(scope.workspace, list(map(observation, outliers)))["patterns"]
