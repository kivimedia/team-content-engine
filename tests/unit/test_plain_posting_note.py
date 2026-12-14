"""The posting note tells a client plainly that TCE does not post for them.

14-Dec, James on the new-client test: "TCE posts only to the owner's own accounts" left
him asking whether he is the owner and whether it posts for him.
"""

from tce.production import publishing


def test_the_english_note_says_who_posts():
    note = publishing.client_posting_detail("en")
    assert "owner" not in note.lower()
    assert note.startswith("TCE does not post for you.")
    assert "your own Instagram" in note


def test_the_hebrew_note_is_unchanged():
    assert publishing.client_posting_detail("he").startswith("TCE לא מפרסם בשבילך")
