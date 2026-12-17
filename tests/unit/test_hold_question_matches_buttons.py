"""A held cut asks only the question its buttons can answer.

14-Dec, James on the new-client test: the card asked a two-way question ("Keep what you
said, or use the script line?") with only "Keep what I said" under it. "Use the script
line" exists only when a kept take contradicts the script; otherwise the other way is
the card's own "Request an editing change" button.
"""

from types import SimpleNamespace

from tce.editorial import library


def upload(*issues):
    plan = {"meaning_check": {"status": "blocked", "issues": list(issues)}}
    return SimpleNamespace(edit_plan=plan, edited_path=None, qc=None, status="needs_review")


DIFFERS = {"kind": "negation_differs_from_script",
           "detail": 'Kept take at 0:02 ("Few clicks came in, no leads.") and script phrase 5 '
                     '("A few clicks came in.") differ on negation', "kept_index": 1}
OTHER = {"kind": "x", "detail": "The planned cut would change what you said."}


def test_with_a_script_line_both_buttons_are_named():
    hold = library.meaning_hold(upload(DIFFERS))
    assert hold["can_use_script"] is True
    assert hold["sentence"].endswith("Keep what you said, or use the script line?")


def test_without_one_the_question_names_the_button_that_is_there():
    hold = library.meaning_hold(upload(OTHER))
    assert hold["can_use_script"] is False
    assert "script line" not in hold["sentence"]
    assert hold["sentence"].endswith("Keep what you said, or press Request an editing change.")


def test_a_dropped_not_never_offers_a_script_line_it_cannot_use():
    dropped = {"kind": "negation_dropped",
               "detail": 'Dropped take at 0:05 says "I do not sell" with "not" but the kept take at 0:08 says "I sell"'}
    sentence = library.meaning_hold(upload(dropped))["sentence"]
    assert sentence.startswith('The take at 0:05 ("I do not sell") says "not"')
    assert "script line" not in sentence and sentence.endswith("press Request an editing change.")
