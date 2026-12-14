"""Changing the caption style says how long it takes and that he can leave.

14-Dec, James on the new-client test: "Creatorz style: preparing the footage" stood
for 7 minutes with no time shown and nothing saying whether to wait on the page.
"""

from pathlib import Path

from tce.production.creatorz import reels


def test_the_first_line_says_how_long_and_that_he_can_leave():
    for line in (reels.PREPARING, reels.WAITING_TURN):
        assert line.startswith("Creatorz style: ")
        assert "you can leave this page" in line
    assert "minutes" in reels.PREPARING


def test_the_render_says_these_lines():
    src = Path(reels.__file__).read_text(encoding="utf-8")
    assert "await on_status(PREPARING)" in src and "await on_status(WAITING_TURN)" in src
    assert 'on_status("Creatorz style: preparing the footage")' not in src
