"""15-Dec QC call (Ziv): a published video opens on its stats; Editing and Publishing fold away.

"The view of published videos is a little bit overwhelming ... editing, click, open, click,
close; publishing, click, close it; and then stats, open by default on published ones, and
stats are not showing until you publish it."
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "src/tce/api"
JS = (API / "workspace.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node not installed")


def _function(name: str) -> str:
    m = re.search(r"^  function " + name + r"\(.*?^  \}$", JS, re.M | re.S)
    assert m, name
    return m.group(0)


def _stats(item: dict) -> str:
    script = (
        "function esc(s){return String(s).replace(/[&<>\"]/g,function(c){return '&#'+c.charCodeAt(0)+';';});}\n"
        "function pubWhenText(iso){return 'on ' + iso;}\n"
        + _function("publishedStats")
        + f"\nprocess.stdout.write(JSON.stringify(publishedStats({json.dumps(item)})));"
    )
    out = subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30)
    return json.loads(out.stdout)


def test_only_a_published_card_folds_editing_and_publishing_under_its_stats():
    card = _function("libraryCard")
    assert 'item.stage === "published" && !item.archived' in card
    # Stats first, then Editing (everything below the date line), then Publishing.
    order = [card.index("publishedStats(item)"), card.index("<summary>Editing</summary>"),
             card.index("<summary>Publishing</summary>")]
    assert order == sorted(order)
    # A video that is not published yet has no stats and keeps its card as it was.
    assert "if (item.has_edit && !item.archived) html += coverBlock(item) + publishSection(item);" in card


@needs_node
def test_stats_name_each_platform_with_its_numbers_and_link():
    html = _stats({
        "instagram_result": {"reach": 812, "skip_rate": 41, "avg_watch_s": 6, "observed_on": "14 Dec"},
        "publishing": [
            {"platform": "instagram", "label": "Instagram Reel", "status": "posted", "url": "https://instagram.com/p/x"},
            {"platform": "youtube", "label": "YouTube Short", "status": "posted", "url": "https://youtu.be/y"},
            {"platform": "linkedin", "label": "LinkedIn post", "status": "scheduled", "scheduled_for": "2026-12-20T09:00:00"},
            {"platform": "facebook", "label": "Facebook post", "status": "draft"},
        ],
    })
    assert html.startswith('<section class="pub-stats"')
    assert "812 people saw it. 41 of 100 left in the first 3 seconds." in html
    assert "YouTube</strong> <span class=\"source\">Posted. Its numbers are not read yet." in html
    assert "Goes out on 2026-12-20T09:00:00" in html
    assert "Facebook" not in html  # a draft was never posted
    assert html.count("See it &#8599;") == 2


@needs_node
def test_stats_for_a_video_posted_outside_tce_say_so():
    html = _stats({"publishing": []})
    assert "Posted outside TCE" in html and "<ul" not in html


def test_the_settings_button_is_the_gear_alone():
    page = (API / "workspace.html").read_text(encoding="utf-8")
    link = re.search(r'<a class="icon-button settings-link"[^>]*>.*?</a>', page, re.S).group(0)
    assert 'aria-label="Settings"' in link and 'title="Settings"' in link
    assert re.sub(r"<[^>]+>", "", link).strip() == "&#9881;"


@pytest.mark.parametrize("lang", ["he", "fr"])
def test_the_new_tab_and_fold_names_are_translated(lang):
    words = (API / f"i18n-{lang}.js").read_text(encoding="utf-8")
    for label in ("Research", "Not ready yet", "Storytelling", "Classic formats", "Stats", "Editing",
                  "Publishing", "Posted outside TCE, so there are no numbers to read here yet.",
                  "Posted. Its numbers are not read yet."):
        assert f'"{label}":' in words, (lang, label)
