"""15-Dec QC call (Ziv): views and stats per platform on a published video's card.

"Build views/stats reporting per platform (YouTube, Instagram, Facebook page, LinkedIn)
... we want to know what works." Synthetic posts and numbers; no platform is called.
"""

import asyncio
import json
import re
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from tce.production import post_stats
from tce.settings import settings

ROOT = Path(__file__).resolve().parents[2]
JS = (ROOT / "src/tce/api/workspace.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
WS = uuid.UUID("00000000-0000-4000-8000-00000000c915")
NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def pub(platform, status="posted", external_id=None, url=None):
    return SimpleNamespace(id=uuid.uuid4(), platform=platform, status=status, external_id=external_id, url=url)


def test_each_platform_post_id_is_found_or_left_out():
    assert post_stats.native_id("youtube", "dQw4w9WgXcQ", None) == "dQw4w9WgXcQ"
    assert post_stats.native_id("youtube", None, "https://youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert post_stats.native_id("facebook", "1234567890_987654321", None) == "1234567890_987654321"
    assert post_stats.native_id("facebook", "hootsuite:42", None) is None  # a Hootsuite booking
    assert post_stats.native_id("linkedin", "urn:li:share:1", None) is None  # TCE cannot read it
    assert post_stats.native_id("instagram", "179", None) is None  # read from KM BOT's report


def test_a_facebook_reel_booked_through_hootsuite_is_found_from_its_link():
    """17-Dec: 4 of the 6 newest posted Facebook videos keep a Hootsuite booking id and only
    their reel link carries Facebook's own id, so they would never get numbers."""
    reel = "https://www.facebook.com/reel/1625856076252069/"
    assert post_stats.native_id("facebook", "a425ad07-d7b2-4004-8a5b-4ed78eec0a69", reel) == "1625856076252069"
    assert post_stats.native_id("facebook", None, "https://www.facebook.com/1752899546500114") == "1752899546500114"
    assert post_stats.native_id("facebook", None, "https://www.facebook.com/somepage/") is None


def test_only_posted_youtube_and_facebook_posts_are_read_and_not_too_often():
    yt, fb = pub("youtube", external_id="dQw4w9WgXcQ"), pub("facebook", external_id="111_222")
    others = [pub("youtube", "scheduled", "aaaaaaaaaaa"), pub("linkedin", external_id="x"),
              pub("instagram", external_id="1"), pub("facebook", external_id="hootsuite:9")]
    assert post_stats.due([yt, fb, *others], {}, NOW) == [yt, fb]
    fresh = {str(yt.id): {"tried_at": (NOW - timedelta(hours=1)).isoformat()},
             str(fb.id): {"tried_at": (NOW - timedelta(hours=7)).isoformat()}}
    assert post_stats.due([yt, fb], fresh, NOW) == [fb]


def test_a_read_keeps_the_numbers_and_a_failure_keeps_the_last_ones():
    yt, fb = pub("youtube", external_id="dQw4w9WgXcQ"), pub("facebook", external_id="111_222")
    asked = []

    async def youtube(ids):
        asked.append(ids)
        return {"dQw4w9WgXcQ": {"views": 1520, "likes": 31, "comments": 4}}

    async def facebook(post_id):
        assert post_id == "111_222"
        return {"views": 640, "likes": 12, "comments": 2, "shares": 1}

    read = asyncio.run(post_stats.refresh(WS, [yt, fb], now=NOW, youtube=youtube, facebook=facebook))
    assert read == 2 and asked == [["dQw4w9WgXcQ"]]
    stored = post_stats.cached(WS)
    assert post_stats.for_card(stored, yt.id) == {"views": 1520, "likes": 31, "comments": 4, "read_on": "2026-12-17"}
    assert post_stats.for_card(stored, fb.id)["shares"] == 1

    async def refused(*_):
        raise RuntimeError("quotaExceeded")

    later = NOW + timedelta(hours=7)
    assert asyncio.run(post_stats.refresh(WS, [yt, fb], now=later, youtube=refused, facebook=refused)) == 0
    stored = post_stats.cached(WS)
    assert post_stats.for_card(stored, yt.id)["views"] == 1520  # the last numbers stay
    assert stored[str(yt.id)]["tried_at"] == later.isoformat(timespec="seconds")  # not asked again at once


def test_facebook_answer_is_read_from_the_node_line():
    assert post_stats.read_facebook('noise\n{"views": 80, "likes": 3, "comments": 0}\n') == {
        "views": 80, "likes": 3, "comments": 0, "shares": None}
    assert post_stats.read_facebook('{"error": "token expired"}') is None
    assert post_stats.read_facebook("{}") is None
    assert post_stats.read_facebook("") is None


def test_the_library_gives_each_posted_post_its_numbers():
    from tce.editorial import library

    yt = SimpleNamespace(id=uuid.uuid4(), platform="youtube", status="posted", copy={}, url="u", detail=None,
                         scheduled_for=None, posted_at=None)
    li = SimpleNamespace(id=uuid.uuid4(), platform="linkedin", status="posted", copy={}, url=None, detail=None,
                         scheduled_for=None, posted_at=None)
    stored = {str(yt.id): {"numbers": {"views": 9}, "read_at": "2026-12-17T10:00:00+00:00"}}
    out = library._publishing_json({"youtube": yt, "linkedin": li}, stored)
    by = {p["platform"]: p for p in out}
    assert by["youtube"]["stats"] == {"views": 9, "read_on": "2026-12-17"}
    assert by["linkedin"]["stats"] is None
    assert "post_stats.start_refresh(ws, all_pubs)" in (ROOT / "src/tce/editorial/library.py").read_text()


def _function(name):
    m = re.search(r"^  function " + name + r"\(.*?^  \}$", JS, re.M | re.S)
    assert m, name
    return m.group(0)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_card_names_each_platform_with_its_own_numbers():
    item = {"publishing": [
        {"platform": "youtube", "label": "YouTube Short", "status": "posted", "url": "https://youtu.be/x",
         "stats": {"views": 1520, "likes": 31, "comments": 1, "read_on": "2026-12-17"}},
        {"platform": "facebook", "label": "Facebook Page", "status": "posted", "url": None, "stats": None},
        {"platform": "linkedin", "label": "LinkedIn", "status": "posted", "url": None, "stats": None},
    ]}
    script = (
        "function esc(s){return String(s).replace(/[&<>\"]/g,function(c){return '&#'+c.charCodeAt(0)+';';});}\n"
        "function pubWhenText(iso){return 'on ' + iso;}\n"
        + _function("statsLine") + "\n" + _function("publishedStats")
        + f"\nprocess.stdout.write(JSON.stringify(publishedStats({json.dumps(item)})));"
    )
    html = json.loads(subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True,
                                     timeout=30).stdout)
    assert "<span>1,520 views</span> · <span>31 likes</span> · <span>1 comment</span>" in html
    assert "(read 2026-12-17)" in html
    assert "Facebook</strong> <span class=\"source\">Posted. Its numbers are not read yet." in html
    assert "LinkedIn does not share its numbers with TCE." in html


@pytest.mark.parametrize("lang", ["he", "fr"])
def test_the_numbers_are_translated(lang):
    words = (ROOT / f"src/tce/api/i18n-{lang}.js").read_text(encoding="utf-8")
    assert '"Posted. LinkedIn does not share its numbers with TCE.":' in words
    for word in ("views", "likes", "comments", "shares"):
        assert f"[/^([\\d,]+) {word}$/" in words, (lang, word)
