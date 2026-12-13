"""The weekly study must never equate YouTube metadata with observed visuals."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tce.hooks import library, trending

NOW = datetime(2026, 12, 12, 8, tzinfo=UTC)
WS = uuid.uuid4()
VID = "kTstVideo01"


@pytest.fixture
def study(tmp_path, monkeypatch):
    from tce.hooks import weekly_study

    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(weekly_study, "owner_workspace_ids", lambda: {WS})
    return weekly_study


def test_weekly_creator_study_exists():
    assert (Path(__file__).parents[2] / "scripts/tce_weekly_hook_study.py").is_file(), (
        "No scheduled visual study entry point"
    )


def test_creator_baseline_never_uses_other_creators_or_long_videos(study):
    lead = {"id": VID, "channel_id": "creator", "hours": 24, "views": 480, "seconds": 60}
    others = [dict(lead, id=str(n), hours=48, views=v) for n, v in enumerate([48, 96, 480])]
    stats = study.baseline(
        lead,
        others + [lead, dict(lead, id="b", seconds=480), dict(lead, id="c", channel_id="other")],
    )
    assert stats["sample"] == 3
    assert stats["multiple"] == 10
    assert study.baseline(lead, others[:2])["multiple"] is None
    assert study.baseline(lead, [dict(v, views=0) for v in others])["multiple"] is None


async def test_once_per_week_no_signal_or_proposal_from_titles(study, monkeypatch):
    calls = []

    async def collect(key, now):
        calls.append(key)
        return [study.example()]

    monkeypatch.setattr(trending, "youtube_key", lambda: "not-a-key")
    monkeypatch.setattr(study, "collect", collect)
    assert not study.load(WS).get("videos")
    result = await study.run_week(WS, NOW)
    assert result["state"] == "ok"
    assert (await study.run_week(WS, NOW + timedelta(days=1)))["state"] == "cached"
    assert len(calls) == 1
    assert not library.read_store(WS).get("studio_research")
    assert not library.read_store(WS).get("proposals")
    assert "not-a-key" not in json.dumps(study.load(WS))
    with pytest.raises(PermissionError):
        await study.run_week(uuid.uuid4(), NOW)


async def test_quota_does_not_erase_previous_results_or_repeat(study, monkeypatch):
    calls = []

    async def collect(key, now):
        calls.append(key)
        if len(calls) > 1:
            raise RuntimeError("do not store this exception")
        return [study.example()]

    monkeypatch.setattr(trending, "youtube_key", lambda: "not-a-key")
    monkeypatch.setattr(study, "collect", collect)
    monkeypatch.setattr(trending, "failure_state", lambda exc: "quota")
    await study.run_week(WS, NOW)
    assert (await study.run_week(WS, NOW + timedelta(days=7)))["state"] == "quota"
    assert (await study.run_week(WS, NOW + timedelta(days=7, hours=2)))["state"] == "cached"
    assert len(calls) == 2
    assert study.load(WS)["videos"] and "do not store" not in json.dumps(study.load(WS))


async def test_collector_queries_three_lanes_and_enriches_without_download(study, monkeypatch):
    import httpx

    calls = []

    async def get(self, url, *, params):
        action = url.rsplit("/", 1)[1]
        calls.append(action)
        assert "key" not in params
        if action == "search":
            assert params["part"] == "snippet"
            items = [{"id": {"videoId": VID}}]
        elif action == "channels":
            items = [{"contentDetails": {"relatedPlaylists": {"uploads": "playlist"}}}]
        elif action == "playlistItems":
            items = [{"contentDetails": {"videoId": f"testvideo0{i}"}} for i in range(5)]
        elif action == "videos":
            items = [
                {
                    "id": vid,
                    "snippet": {
                        "title": "Software demo workflow",
                        "channelId": "creator",
                        "channelTitle": "Demo",
                        "publishedAt": (NOW - timedelta(days=2)).isoformat(),
                    },
                    "statistics": {"viewCount": "240" if vid == VID else "48"},
                    "contentDetails": {"duration": "PT1M15S"},
                    "status": {"embeddable": True, "privacyStatus": "public"},
                }
                for vid in params["id"].split(",")
            ]
        else:
            pytest.fail(f"Unexpected lookup {url}")
        return httpx.Response(200, request=httpx.Request("GET", url), json={"items": items})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    rows = await study.collect("not-a-key", NOW)
    assert len(rows) == 1 and rows[0]["multiple"] == 5
    assert rows[0]["hook"] == "payoff-rewind" and rows[0]["sample"] == 5
    assert calls.count("search") == 3 and len(calls) == 7


async def test_no_promotion_without_playback_phone_and_applied_trial(study, monkeypatch):
    from types import SimpleNamespace

    v = study.example()
    path = study._home(WS) / "recent.json"
    study._write(path, {"videos": [v]})
    t = {"upload_id": "trial", "render_ref": "edit1", "hook_id": "payoff-rewind"}
    body = {
        "checked_muted": True,
        "checked_sound": True,
        "checked_mobile": False,
        "zero": "Dashboard",
        "one": "Filter",
        "three": "Match",
        "line": "See the match?",
        "question": "Does it find the contact?",
        "effort": "One screen demonstration",
        "audio": "Narration",
        "hook": t["hook_id"],
        "prototype_version": "v1",
        "upload_id": t["upload_id"],
        "render_ref": t["render_ref"],
    }
    with pytest.raises(ValueError, match="unverified"):
        await study.approve(WS, VID, body, [t])
    v["embeddable"] = True
    study._write(path, {"videos": [v]})
    with pytest.raises(ValueError, match="phone"):
        await study.approve(WS, VID, body, [t])
    body["checked_mobile"] = True
    with pytest.raises(ValueError, match="trial"):
        await study.approve(WS, VID, body, [dict(t, hook_id="blind-ab")])
    with pytest.raises(ValueError, match="prototype"):
        await study.approve(WS, VID, body, [t])

    async def read(ws, hook):
        return SimpleNamespace(version="v1")

    monkeypatch.setattr(study.owner_proofs, "read", read)
    await study.approve(WS, VID, body, [t])
    await study.approve(WS, VID, body, [t])
    signals = library.read_store(WS)["studio_research"]["signals"]
    assert len(signals) == 1
    assert "0s Dashboard" in next(iter(signals.values()))["observation"]
    assert study.entries(WS)[0]["review"]["signal_id"] in signals
    with pytest.raises(ValueError, match="current creator"):
        study._sample_path(WS, "../escape")


def test_permitted_sample_extracts_three_real_frames(study):
    import shutil
    from tce.hooks.study_clip import analyse

    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for local samples")
    path = Path(study.__file__).parent / "studio_demos/payoff-rewind.mp4"
    result = analyse(path, "  Show   the outcome. ")
    assert [p["s"] for p in result["frames"]] == [0, 1, 3]
    assert all(len(p["jpeg"]) > 200 for p in result["frames"])
    assert result["first_line"] == "Show the outcome."


def test_weekly_study_integrated_once_and_only_on_owner_workspace(study):
    from tce.api.routers.hook_studies import router

    root = Path(__file__).parents[2]
    tick = (root / "scripts/tce-schedule-tick.sh").read_text(encoding="utf-8")
    assert tick.index("state/tce/disabled") < tick.index("TCE_HOOK_STUDY_ENABLED")
    assert tick.index("TCE_HOOK_STUDY_ENABLED") > tick.index('tick_one "$one"')
    command = next(
        line for line in tick.splitlines() if "flock -n /tmp/tce-hook-study.lock" in line
    )
    assert "timeout " in command and "scripts/tce_weekly_hook_study.py" in command
    api = root / "src/tce/api"
    html = (api / "workspace.html").read_text(encoding="utf-8")
    assert "/api/v1/hooks/studies/panel.js" in html and 'startsWith("/tce/")' in html
    assert "window.TCE_SCOPED" in (api / "weekly-study.js").read_text(encoding="utf-8")
    assert (api / "app.py").read_text(encoding="utf-8").count(
        "include_router(hook_studies.router, prefix=prefix)"
    ) == 1
    assert {route.path for route in router.routes} == {
        "/hooks/studies",
        "/hooks/studies/panel.js",
        "/hooks/studies/{video_id}/approve",
    }


async def test_weekly_study_unauthenticated_and_scoped_users_cannot_read_or_save(
    study, monkeypatch
):
    import httpx
    from fastapi import FastAPI
    from tce.api import private_access
    from tce.api.routers.hook_studies import router

    from pydantic import SecretStr

    monkeypatch.setattr(private_access.settings, "private_access_key", SecretStr("test-owner-key"))
    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/hooks/studies")).status_code in (401, 403)
        monkeypatch.setattr(private_access, "_authenticate", lambda *args: ("scoped", WS))
        assert (await client.get("/hooks/studies")).status_code == 403
        assert (await client.post(f"/hooks/studies/{VID}/approve", json={})).status_code == 403
    assert not study._home(WS).exists()
