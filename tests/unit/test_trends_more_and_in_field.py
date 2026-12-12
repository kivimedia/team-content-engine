"""T-26418: more trends on the Trends page, and the Hooks trending list stays in his field.

Ziv, 29-Nov-2026: "Need more trends on trends page. It has one", and his screenshot of
Hooks, Trending this week, headed "in your field", listing football. YouTube is stubbed.
"""

from __future__ import annotations

import asyncio
import re
import uuid

import pytest

from tce.hooks import format_library, formats, library, trending
from tce.settings import settings

WS = uuid.UUID("00000000-0000-4000-8000-000000026418")

# The three football videos in his screenshot, as YouTube titled them.
HIS_SCREENSHOT = [
    {"video_id": "f1", "title": "Mbappé vs Vini in training 👀‼️ #ai #mbappe #football #worldcup #shorts",
     "channel": "AIWRLD", "category_id": "17"},
    {"video_id": "f2", "title": "Ai mới là HLV out trình nhất lịch sử bóng đá VIỆT NAM! #bongda #bongdavietnam #vleague",
     "channel": "Tình Yêu Bóng Tròn CoLaScore", "category_id": "22"},
    {"video_id": "f3", "title": "McCarthy Takes Over - Pittsburgh's New Head Coach Is in the Building",
     "channel": "Coach Schuman Sports and Entertainment", "category_id": "22"},
]
FIELD = [
    {"video_id": "k1", "title": "How I price my balloon garlands as a small business", "channel": "B", "category_id": "26"},
    {"video_id": "k2", "title": "3 AI tools every coach should use with clients", "channel": "C", "category_id": "27"},
    {"video_id": "k3", "title": "Day in the life", "channel": "M", "category_id": "24",
     "tags": ["kids party magician", "entertainer"]},
]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def _youtube(monkeypatch, rows, fail=False):
    monkeypatch.setattr(settings, "youtube_api_key", "k")
    monkeypatch.setattr(settings, "youtube_key_files", "")
    seen = {"queries": []}

    async def search(key, query):
        seen["queries"].append(query)
        if fail:
            raise RuntimeError("403")
        return [r["video_id"] for r in rows]

    async def stats(self, ids):
        return [{**r, "views": 1000, "views_per_hour": 100 - n, "hours_old": 10} for n, r in enumerate(rows) if r["video_id"] in ids]

    monkeypatch.setattr(trending, "_search_shorts", search)
    monkeypatch.setattr(trending.YouTubeDemandService, "fetch_video_stats", stats)
    return seen


def test_his_three_football_videos_never_pass_and_his_field_does():
    assert [v["video_id"] for v in HIS_SCREENSHOT if trending.in_field(v)] == []
    assert [v["video_id"] for v in FIELD if trending.in_field(v)] == ["k1", "k2", "k3"]


def test_language_and_category_alone_keep_a_video_out():
    base = {"title": "Coaching business tips for new coaches", "category_id": "27"}
    assert trending.in_field(base)
    assert not trending.in_field({**base, "language": "vi"})
    assert not trending.in_field({**base, "category_id": "17"})
    assert trending.in_field({**base, "language": "en-US"})


def test_every_query_leaves_sport_out():
    assert len(trending.QUERIES) == 6
    for q in trending.QUERIES:
        assert "-football" in q and "-soccer" in q, q


def test_lookup_lists_only_his_field_and_says_so(monkeypatch, store):
    _youtube(monkeypatch, HIS_SCREENSHOT + FIELD)
    page = run(trending.look(WS))
    assert page["state"] == "ok"
    assert [v["video_id"] for v in page["videos"]] == ["k1", "k2", "k3"]
    assert page["said"].startswith("3 short videos in your field")


def test_all_football_says_none_never_in_your_field(monkeypatch, store):
    _youtube(monkeypatch, HIS_SCREENSHOT)
    page = run(trending.look(WS))
    assert page["state"] == "none" and page["videos"] == []
    assert "no short videos in your field" in page["said"]


def test_a_list_saved_before_the_field_check_is_looked_up_again(monkeypatch, store):
    seen = _youtube(monkeypatch, FIELD)
    run(library.save_trending(WS, {"state": "ok", "videos": HIS_SCREENSHOT, "at": trending._now().isoformat()}))
    page = run(trending.look(WS))
    assert len(seen["queries"]) == len(trending.QUERIES)
    assert [v["video_id"] for v in page["videos"]] == ["k1", "k2", "k3"]


def test_an_old_football_list_shown_while_youtube_refuses_drops_the_football(monkeypatch, store):
    _youtube(monkeypatch, [], fail=True)
    run(library.save_trending(WS, {"state": "ok", "videos": HIS_SCREENSHOT + FIELD[:2], "at": "2026-11-20T00:00:00+00:00"}))
    page = run(trending.look(WS))
    assert page["state"] == "unavailable"
    assert [v["video_id"] for v in page["videos"]] == ["k1", "k2"]


def test_each_trending_video_carries_its_stills_and_plays_in_place(monkeypatch, store):
    _youtube(monkeypatch, FIELD)
    v = run(trending.look(WS))["videos"][0]
    assert v["frames"] == [f"https://i.ytimg.com/vi/k1/hq{n}.jpg" for n in (1, 2, 3)]
    assert v["embed"].startswith("https://www.youtube-nocookie.com/embed/k1?")


# Part 1: more trends on the Trends page.

def test_business_trends_lead_the_shelf_and_the_book_interview_stays_available():
    ids = [f.id for f in formats.FORMATS]
    assert len(ids) >= 12 and len(set(ids)) == len(ids)
    assert ids[:4] == ["good-better-best", "never-again", "what-it-costs", "search-demo"]
    assert ids[-1] == "book-alphabet"


@pytest.mark.parametrize("fmt", formats.FORMATS, ids=lambda f: f.id)
def test_each_trend_is_complete_with_real_examples(fmt):
    assert fmt.name and fmt.what and fmt.why and fmt.song and fmt.edit
    assert len(fmt.real) >= 2, "a trend shows a real creator doing it, plus one more"
    for e in fmt.real:
        assert re.fullmatch(r"[A-Za-z0-9_-]{11}", e.video_id), e.video_id
        assert e.channel.startswith("@") and e.title and e.watch
    assert fmt.steps[0].id == "open" and fmt.steps[-1].id == "close"
    for step in fmt.steps:
        assert step.does and len(step.coach) >= 2
        svg = formats.drawing(fmt, step.id)
        assert svg and svg.startswith("<svg")
    for text in [fmt.name, fmt.what, fmt.why, fmt.song, fmt.edit] + [s.does for s in fmt.steps] + [e.watch for e in fmt.real]:
        assert "\u2014" not in text and "\u2013" not in text and "--" not in text, text


def test_no_example_video_is_used_twice():
    ids = [e.video_id for f in formats.FORMATS for e in f.real]
    assert len(ids) == len(set(ids))


def test_a_trend_with_words_on_screen_names_them_in_its_steps():
    for fmt in formats.FORMATS:
        for b in fmt.beats:
            assert b.word in b.does.lower() and b.word.upper() in b.screen, (fmt.id, b.id)


def test_the_trends_page_lists_every_trend_with_its_example_stills(store):
    page = run(format_library.page(WS, "2026-11-30", []))
    assert [p["id"] for p in page] == [f.id for f in formats.FORMATS]
    for p in page:
        assert p["real"][0]["frames"][0].startswith("https://i.ytimg.com/vi/")
        assert p["real"][0]["embed"].startswith("https://www.youtube-nocookie.com/embed/")
        assert p["decision"] is None
