"""Today's scripts count says it is this week's.

14-Dec, James on the new-client test: Today said "0 scripts ready" while Topics showed
cards marked "Script written". The count is the scripts in this week's list only.
"""

from pathlib import Path

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"


def test_the_count_card_says_this_week_in_english_and_hebrew():
    js = (API / "workspace.js").read_text(encoding="utf-8")
    assert 'countCard(counts.scripts_ready, "scripts ready this week", "/week")' in js
    assert '"scripts ready this week": "תסריטים מוכנים השבוע"' in (API / "i18n-he.js").read_text(encoding="utf-8")
