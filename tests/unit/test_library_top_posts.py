"""17-Dec (Angel): the Library opens on a card with the three published videos doing best.

"in the tce/library, create a stats of the 3 posts with the most engagement and views as the
top most card, and it should refresh whenever that top 3 changes."
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tce.editorial.top_posts import rank, video_totals

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "src/tce/api"
JS = (API / "workspace.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node not installed")

YT = {"views": 1200, "likes": 40, "comments": 5, "shares": 2, "read_on": "2026-12-16"}
FB = {"views": 12000, "likes": 300, "comments": 20, "shares": 15, "read_on": "2026-12-17"}


def _function(name: str) -> str:
    m = re.search(r"^  (?:async )?function " + name + r"\(.*?^  \}$", JS, re.M | re.S)
    assert m, name
    return m.group(0)


def _row(uid: str, title: str, views: int, likes: int = 0, read_on: str | None = None) -> dict:
    return {
        "upload_id": uid, "title": title, "views": views, "engagement": likes,
        "likes": likes, "comments": 0, "shares": 0, "platforms": ["youtube"], "read_on": read_on,
    }


def test_a_video_sums_its_platforms_and_counts_instagram_reach_as_views():
    got = video_totals(["facebook", "instagram", "youtube"], {"youtube": YT, "facebook": FB},
                       {"reach": 800, "observed_on": "2026-12-15"})
    assert got["views"] == 1200 + 12000 + 800
    assert (got["likes"], got["comments"], got["shares"]) == (340, 25, 17)
    assert got["engagement"] == 340 + 25 + 17
    assert got["read_on"] == "2026-12-17"


def test_a_video_with_no_numbers_read_is_left_out():
    assert video_totals(["youtube", "linkedin"], {}, None) is None
    # Instagram reach counts only when the video was posted there.
    assert video_totals(["youtube"], {}, {"reach": 500}) is None


def test_bad_or_negative_numbers_count_as_zero():
    got = video_totals(["youtube"], {"youtube": {"views": None, "likes": "x", "comments": -3}}, None)
    assert got["views"] == 0 and got["engagement"] == 0


def test_the_three_with_most_views_plus_engagement_rank_first():
    rows = [
        _row("a", "Small", 100),
        _row("b", "Big", 9000, likes=100),
        _row("c", "Middle", 3000),
        _row("d", "Engaged", 2900, likes=200),
    ]
    top = rank(rows)
    assert [p["upload_id"] for p in top["posts"]] == ["b", "d", "c"]
    assert [p["place"] for p in top["posts"]] == [1, 2, 3]
    assert top["key"] == "b,d,c"


def test_a_tie_never_flickers():
    rows = [_row("2", "Same", 500), _row("1", "Same", 500), _row("3", "Alpha", 500)]
    assert rank(list(rows))["key"] == rank(list(reversed(rows)))["key"] == "3,1,2"


def test_no_videos_gives_an_empty_card():
    assert rank([]) == {"posts": [], "key": "", "read_on": None}


def test_the_card_is_the_top_most_card_of_the_library():
    lib = _function("libraryHtml")
    assert lib.index("topPostsHtml(data.top_posts)") < lib.index('class="chips"')


def test_the_card_is_asked_for_again_and_redrawn_when_the_top_3_changes():
    assert "scheduleTopPosts();" in _function("renderLibrary")
    poll = _function("pollTopPosts")
    assert '"/production/library/top-posts"' in poll
    assert "topPostsHtml(top)" in poll and "!==" in poll
    route = (ROOT / "src/tce/api/routers/editorial_workspace.py").read_text(encoding="utf-8")
    assert '@production_router.get("/library/top-posts")' in route


def test_its_words_have_hebrew_and_french():
    for f in ("i18n-he.js", "i18n-fr.js"):
        text = (API / f).read_text(encoding="utf-8")
        for s in ("Top 3 videos", "No numbers yet. Once a published video's numbers are read"):
            assert '"' + s in text, (f, s)


def _card(top) -> str:
    script = (
        "function esc(s){return String(s).replace(/[&<>\"]/g,function(c){return '&#'+c.charCodeAt(0)+';';});}\n"
        + _function("statsLine") + "\n" + _function("topPostsHtml")
        + f"\nprocess.stdout.write(topPostsHtml({json.dumps(top)}));"
    )
    out = subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30)
    return out.stdout


@needs_node
def test_the_card_shows_each_video_with_its_numbers():
    top = rank([_row("b", "Big <one>", 9000, likes=1, read_on="2026-12-17"), _row("c", "Middle", 3000)])
    html = _card(top)
    assert 'data-top-key="b,c"' in html
    assert "Big &#60;one&#62;" in html
    assert "9,000 views" in html and "1 like" in html
    assert "(read 2026-12-17)" in html
    assert html.count("<li>") == 2


@needs_node
def test_an_empty_or_missing_card_says_no_numbers_yet():
    for top in (None, rank([])):
        assert "No numbers yet." in _card(top)
