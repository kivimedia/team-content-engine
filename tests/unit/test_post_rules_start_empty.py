"""Settings shows an empty post-rules box until the client writes their own.

14-Dec, James on the new-client test: "Your post rules" already held "No call to action,
ever...", which a new client reads as someone else's words. The box starts empty with an
example, and one line says the posts follow the starting rule meanwhile. The rule the
posts follow is unchanged: no saved rules still means DEFAULT_POST_RULES.
"""

from pathlib import Path

from tce.production.publishing import DEFAULT_POST_RULES

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"


def _settings_js() -> str:
    js = (API / "workspace.js").read_text(encoding="utf-8")
    start = js.index('html += \'<article class="card"><h3>How your posts read</h3>\';')
    return js[start: js.index("</article>", start)]


def test_the_box_is_empty_while_the_starting_rule_applies():
    block = _settings_js()
    assert "data.post_rules === data.post_rules_default" in block
    assert 'esc(startingRules ? "" : data.post_rules)' in block
    assert "placeholder=" in block
    assert "Until you write your own, your posts follow our starting rule" in block


def test_the_new_lines_have_hebrew_rows():
    he = (API / "i18n-he.js").read_text(encoding="utf-8")
    assert '"Until you write your own, your posts follow our starting rule: no call to action.' in he
    assert '"For example: short and friendly, no hashtags, end with a question.":' in he


def test_the_starting_rule_itself_is_unchanged():
    assert DEFAULT_POST_RULES.startswith("No call to action, ever.")
