"""14-Dec (T-29120): James's "no PC worker" wording changed English lines whose French
keys still carried the old words, so a French workspace showed the new lines in English.
Each new line has its French, and none of that French talks about a computer."""

from __future__ import annotations

from pathlib import Path

FR = Path(__file__).resolve().parents[2] / "src" / "tce" / "api" / "i18n-fr.js"
NEW_LINES = (
    "Each one is written for you.",
    "Asked. Your script is being written; it takes a few minutes.",
    "Your script is being written and takes a few minutes.",
    "Waiting to be written",
    "Asked for. It is being written and saves itself when it is done.",
    "Asked. New openings are being written; it takes a few minutes.",
    "Asked. They are being written now; this can take a few minutes.",
)


def test_every_new_line_has_its_french():
    text = FR.read_text(encoding="utf-8")
    for line in NEW_LINES:
        assert f'"{line}":' in text, f"no French for {line!r}"
    assert r"Each one is written for you\.$/" in text
    assert r"being written and (?:saves itself" in text


def test_the_french_never_mentions_the_pc_worker():
    text = FR.read_text(encoding="utf-8")
    assert "on your PC worker" not in text
    assert "En attente de l'ordinateur qui rédige" not in text
    assert "s'il est occupé" not in text
