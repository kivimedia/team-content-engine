"""The trending video studio inside the hook studio (T-25711). YouTube is stubbed."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.hooks import library, trending
from tce.settings import settings

WS = uuid.UUID("00000000-0000-4000-8000-0000000257a6")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def run(coro):
    return asyncio.run(coro)


def _youtube(monkeypatch, key="k", fail=False, files=""):
    monkeypatch.setattr(settings, "youtube_api_key", key)
    monkeypatch.setattr(settings, "youtube_key_files", files)
    calls = {"search": 0}

    async def search(k, query, *a, **kw):
        calls["search"] += 1
        calls.setdefault("asked", []).append((query, kw))
        if fail:
            raise RuntimeError("403")
        return ["v1", "v2"] if query.startswith(trending.QUERIES[0]) else ["v2", "v3"]

    async def stats(self, ids):
        calls["ids"] = sorted(ids)
        rows = {"v1": 10, "v2": 900, "v3": 50}
        return [{"video_id": i, "title": f"AI for your coaching business {i}", "channel": "C", "views": rows[i] * 10,
                 "views_per_hour": rows[i], "hours_old": 10} for i in ids]

    monkeypatch.setattr(trending, "_search_shorts", search)
    monkeypatch.setattr(trending.YouTubeDemandService, "fetch_video_stats", stats)
    return calls


def test_no_key_says_so_and_looks_up_nothing(monkeypatch, store):
    calls = _youtube(monkeypatch, key="")
    page = run(trending.look(WS))
    assert page["state"] == "no_key" and "no YouTube key" in page["said"] and calls["search"] == 0


def test_ranked_by_views_an_hour_saved_and_reused(monkeypatch, store):
    calls = _youtube(monkeypatch)
    page = run(trending.look(WS))
    assert [v["video_id"] for v in page["videos"]] == ["v2", "v3", "v1"]
    assert calls["ids"] == ["v1", "v2", "v3"] and calls["search"] == len(trending.QUERIES)
    assert page["videos"][0]["url"] == "https://www.youtube.com/shorts/v2"
    assert "not its picture" in page["note"]
    run(trending.look(WS))
    assert calls["search"] == len(trending.QUERIES)  # fresh: no second lookup
    run(trending.look(WS, again=True))
    assert calls["search"] == 2 * len(trending.QUERIES)


def test_quota_keeps_the_last_list(monkeypatch, store):
    _youtube(monkeypatch)
    run(trending.look(WS))
    _youtube(monkeypatch, fail=True)
    page = run(trending.look(WS, again=True))
    assert page["state"] == "quota" and len(page["videos"]) == 3


def test_consider_puts_it_on_the_list_once_and_keeps_the_rest(monkeypatch, store):
    _youtube(monkeypatch)
    run(library.toggle_favorite(WS, "whip-in", True))
    run(trending.look(WS))
    page = run(trending.consider(WS, "v2"))
    page = run(trending.consider(WS, "v2"))
    assert [p["video_id"] for p in page["proposals"]] == ["v2"]
    assert next(v for v in page["videos"] if v["video_id"] == "v2")["considered"] is True
    assert library.read_store(WS)["favorites"] == ["whip-in"]
    run(library.toggle_favorite(WS, "punch-in", True))  # a later save keeps both lists
    assert library.read_store(WS)["proposals"][0]["video_id"] == "v2" and library.read_store(WS)["trending"]
    with pytest.raises(library.HookError):
        run(trending.consider(WS, "nope"))


def test_api_and_page(monkeypatch, store):
    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks as hooks_router

    _youtube(monkeypatch)
    monkeypatch.setattr(hooks_router, "scoped_editor_workspace", lambda key: None)
    app = FastAPI()
    app.include_router(hooks_router.router, prefix="/api/v1")
    app.dependency_overrides[require_private_workspace] = lambda: WS
    client = TestClient(app)
    got = client.get("/api/v1/hooks/trending")
    assert got.status_code == 200 and got.json()["state"] == "ok"
    assert client.post("/api/v1/hooks/trending/v3/consider").json()["proposals"][0]["video_id"] == "v3"
    assert client.post("/api/v1/hooks/trending/zzz/consider").status_code == 404
    js = (Path(__file__).resolve().parents[2] / "src/tce/api/workspace.js").read_text(encoding="utf-8")
    assert 'data-hook-trending="look"' in js and "Consider as a hook" in js and "function trendingHtml(t)" in js


def test_key_from_the_first_file_that_holds_one(monkeypatch, store, tmp_path):
    missing = tmp_path / "nope.env"
    empty = tmp_path / "empty.env"
    empty.write_text("TCE_YOUTUBE_API_KEY=\nOTHER=x\n", encoding="utf-8")
    karaoke = tmp_path / "karaoke.env"
    karaoke.write_text('# app\nexport YOUTUBE_API_KEY="from-karaoke"\nNEXT=1\n', encoding="utf-8")
    seen = []
    calls = _youtube(monkeypatch, key="", files=f"{missing}, {empty},{karaoke}")

    async def search(k, query, *a, **kw):
        seen.append(k)
        return ["v1"]

    monkeypatch.setattr(trending, "_search_shorts", search)
    page = run(trending.look(WS))
    assert page["state"] == "ok" and set(seen) == {"from-karaoke"} and calls["ids"] == ["v1"]
    own = tmp_path / "own.env"
    own.write_text("TCE_YOUTUBE_API_KEY=own\n", encoding="utf-8")
    monkeypatch.setattr(settings, "youtube_key_files", f"{own},{karaoke}")
    assert trending.youtube_key() == "own"
    monkeypatch.setattr(settings, "youtube_api_key", "setting")
    assert trending.youtube_key() == "setting"


def test_unreadable_key_file_is_no_key(monkeypatch, store, tmp_path):
    locked = tmp_path / "locked.env"
    locked.write_text("YOUTUBE_API_KEY=x\n", encoding="utf-8")
    locked.chmod(0)
    calls = _youtube(monkeypatch, key="", files=str(locked))
    try:
        page = run(trending.look(WS))
    finally:
        locked.chmod(0o600)
    if page["state"] != "no_key":  # running as root reads a 000 file
        pytest.skip("root reads the file")
    assert calls["search"] == 0


def _http_error(reason):
    import httpx

    req = httpx.Request("GET", "https://www.googleapis.com/youtube/v3/search")
    resp = httpx.Response(403 if reason != "keyInvalid" else 400, request=req,
                          json={"error": {"errors": [{"reason": reason}]}})
    return httpx.HTTPStatusError("refused", request=req, response=resp)


def test_a_key_youtube_turns_down_is_not_called_quota(monkeypatch, store):
    calls = _youtube(monkeypatch)

    async def refuse(k, query, *a, **kw):
        calls["search"] += 1
        raise _http_error("keyInvalid")

    monkeypatch.setattr(trending, "_search_shorts", refuse)
    page = run(trending.look(WS, again=True))
    assert page["state"] == "refused" and "did not accept the key" in page["said"]
    assert calls["search"] == 1  # stops at the first refusal


def test_quota_reason_is_still_quota(monkeypatch, store):
    calls = _youtube(monkeypatch)

    async def spent(k, query, *a, **kw):
        calls["search"] += 1
        raise _http_error("quotaExceeded")

    monkeypatch.setattr(trending, "_search_shorts", spent)
    page = run(trending.look(WS, again=True))
    assert page["state"] == "quota" and calls["search"] == len(trending.QUERIES)


# T-26419 (Ziv, 29-Nov-2026): "Show vidoes of those trending", from a list where 9 of 12 were
# sports clips. The 12 real titles YouTube returned that morning (from YouTube's own oEmbed).
TODAY_29_NOV = [
    ("QbeOoBHj5FQ", "Mbapp\u00e9 vs Vini in training \U0001f440\u203c\ufe0f#ai #mbappe #football #worldcup #shorts", False),
    ("7mgHHfH-6Co", "Ai m\u1edbi l\u00e0 HLV out tr\u00ecnh nh\u1ea5t l\u1ecbch s\u1eed b\u00f3ng \u0111\u00e1 VI\u1ec6T NAM! #bongda #bongdavietnam #vleague", False),
    ("g-zEDr93EUI", "McCarthy Takes Over \u2014 Pittsburgh's New Head Coach Is in the Building", False),
    ("6kceiWlVf_k", "Gli chiedono di tornare a fare l'allenatore come ai vecchi tempi. Lui accetta, tira un pallone e si", False),
    ("aqn6u3Yem0U", "AI Is Getting WAY Too Real!! \U0001f602\U0001f480 (Aaron Rodgers & Mike McCarthy)", False),
    ("uxL5FgaajgY", "The Kansas City Chiefs just delivered such an incredible performance that their coach happy", False),
    ("E1Vb0wnThJA", "\"LIVERPOOL DON'T NEED TRAINING ANYMORE\u2026 BUT UNITED NEED A NEW COACH! \U0001f480\U0001f62d\"", False),
    ("BuQ6YqI3SX4", "Claude Just Killed Sales Coaches", True),
    ("kW4j-GuPxgc", "Comment \"setup\" to get what you want", False),
    ("PSE9F7u_GDk", "Roma e Lazio: due squadre costruite attorno ai loro allenatori #shorts", False),
    ("HieBWEk5QU0", "Joe Mazzulla Uses Claude AI To Help Him Coach The Boston Celtics", False),
    ("92WXZi_ooo8", "How fast can AI build an MVP? Patricia #ai #podcast #business #patricia", True),
]


@pytest.mark.parametrize("video_id,title,kept", TODAY_29_NOV)
def test_the_29_nov_sports_clips_leave_the_list(video_id, title, kept):
    assert trending.in_field({"video_id": video_id, "title": title}) is kept


def test_field_check_reads_category_language_tags_and_description():
    ok = {"title": "My morning routine", "description": "How I run my coaching business with Claude"}
    assert trending.in_field(ok)
    assert not trending.in_field({**ok, "category_id": "17"})  # YouTube's Sports category
    assert not trending.in_field({**ok, "language": "it"})
    assert trending.in_field({**ok, "language": "en-US"})
    assert not trending.in_field({**ok, "tags": ["nfl", "highlights"]})
    assert trending.in_field({"title": "Day 3", "tags": ["solopreneur"]})
    assert not trending.in_field({"title": "AI Is Getting WAY Too Real"})  # AI alone is not his field


def test_lookup_asks_relevance_keeps_to_the_field_and_plays_in_place(monkeypatch, store):
    calls = _youtube(monkeypatch)

    async def stats(self, ids):
        return [
            {"video_id": "v1", "title": "Liverpool new coach #football", "channel": "VAR AI", "views": 9_000_000,
             "views_per_hour": 90_000, "hours_old": 100},
            {"video_id": "v2", "title": "Claude built my lead quiz", "channel": "C", "views": 900,
             "views_per_hour": 9, "hours_old": 100},
            {"video_id": "v3", "title": "Five habits", "channel": "C", "views": 90_000, "views_per_hour": 900,
             "hours_old": 100, "category_id": "17", "description": "for coaches"},
        ]

    monkeypatch.setattr(trending.YouTubeDemandService, "fetch_video_stats", stats)
    page = run(trending.look(WS))
    assert [v["video_id"] for v in page["videos"]] == ["v2"]
    assert page["said"].startswith("1 short videos in your field")
    query, kw = calls["asked"][0]
    assert kw["order"] == "relevance" and "-football" in query and query.startswith(trending.QUERIES[0])
    v = page["videos"][0]
    assert v["frames"] == [f"https://i.ytimg.com/vi/v2/hq{n}.jpg" for n in (1, 2, 3)]
    assert v["embed"].startswith("https://www.youtube-nocookie.com/embed/v2?") and "playsinline=1" in v["embed"]
    assert "Sports clips" in page["note"]


def test_a_list_saved_before_the_field_check_is_looked_up_again(monkeypatch, store):
    calls = _youtube(monkeypatch)
    old = {"state": "ok", "at": trending._now().isoformat(timespec="seconds"), "videos": [
        {"video_id": vid, "title": title, "channel": "C", "views": 1, "views_per_hour": 1,
         "url": f"https://www.youtube.com/shorts/{vid}"} for vid, title, _ in TODAY_29_NOV]}
    run(library.save_trending(WS, old))
    page = run(trending.look(WS))
    assert calls["search"] == len(trending.QUERIES)  # not shown as fresh
    assert page["state"] == "ok" and all(v["title"].startswith("AI for your coaching business") for v in page["videos"])
    # When YouTube refuses, the old list is all there is: only its titles in his field show.
    run(library.save_trending(WS, old))
    _youtube(monkeypatch, fail=True)
    page = run(trending.look(WS))
    assert [v["video_id"] for v in page["videos"]] == ["BuQ6YqI3SX4", "92WXZi_ooo8"]
    assert all(v["embed"] for v in page["videos"])


def test_page_plays_a_trending_video_in_place():
    js = (Path(__file__).resolve().parents[2] / "src/tce/api/workspace.js").read_text(encoding="utf-8")
    css = (Path(__file__).resolve().parents[2] / "src/tce/api/workspace.css").read_text(encoding="utf-8")
    assert 'data-hook-trend-play="' in js and "data-embed=" in js and "Open the original video" in js
    assert "[data-hook-trend-play]" in js and 'frame.className = "trend-video hook-trend-video"' in js
    assert ".hook-trend.has-clip" in css
