"""The Library says who Jennifer is, once, on every list.

14-Dec, James on the new-client test: the cards said "Talk to Jennifer" and "What
Jennifer changed", but nothing said she is the AI that edits his videos.
"""

import re
from pathlib import Path

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"
LINE = "Jennifer is your AI video editor. She edits each recording for you; watch it here and tell her what to change."


def test_every_library_list_shows_the_line():
    js = (API / "workspace.js").read_text(encoding="utf-8")
    assert f'var JENNIFER_WHO = "{LINE}";' in js
    library = js[js.index("function libraryHtml("):]
    library = library[: library.index("\n  }\n")]
    assert "esc(JENNIFER_WHO)" in library  # not inside one filter's branch: every list


def test_the_line_has_its_hebrew_row():
    he = (API / "i18n-he.js").read_text(encoding="utf-8")
    assert re.search(re.escape(f'"{LINE}":') + r'\s*\n\s*"ג\'ניפר היא עורכת הווידאו שלך', he)
