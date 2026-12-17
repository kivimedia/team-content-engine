"""15-Dec QC (Ziv): every video's cover shows its topic hook; 17-Dec: "they need to vary".

Drawn from a synthetic frame: no video, no ffmpeg, no network.
"""

import re
import uuid
from pathlib import Path

import pytest
from PIL import Image

from tce.production import covers
from tce.settings import settings

ROOT = Path(__file__).resolve().parents[2]
WS = uuid.UUID("00000000-0000-4000-8000-0000000c0fe5")
FRAME = Image.new("RGB", (720, 1280), (90, 120, 140))


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def test_the_hook_word_is_the_number_or_the_strongest_word():
    assert covers.keyword("I sent 1,200 cold emails") == "1,200"
    assert covers.keyword("Why most coaches lose clients") == "coaches"
    assert covers.number_in("Raise prices 30% this year") == "30%"
    assert "big_number" not in covers.styles_for("Why most coaches lose clients")
    assert "big_number" in covers.styles_for("3 mistakes on day one")


@pytest.mark.parametrize("style", covers.STYLES)
def test_every_style_draws_a_full_portrait_cover(style):
    img = covers.draw(style, "I sent 1,200 cold emails. Here is what worked", FRAME)
    assert img.size == (1080, 1920) and img.mode == "RGB"
    # Something was drawn over the plain frame or background.
    assert len(img.resize((54, 96)).getcolors(maxcolors=10000) or []) > 20


def test_a_hebrew_topic_draws():
    img = covers.draw("dark_keyword", "למה רוב המאמנים מאבדים לקוחות", FRAME, lang="he")
    assert img.size == (1080, 1920)


def test_covers_in_a_row_never_repeat_a_recent_style_and_another_moves_on():
    title = "Why most coaches lose clients in the first week"
    allowed = covers.styles_for(title)
    made = [covers.make(WS, uuid.uuid4(), title, None, frame=FRAME)["style"] for _ in range(len(allowed))]
    assert len(set(made)) == len(allowed)  # every style once before any repeats
    for a, b in zip(made, made[1:]):
        assert a != b
    vid = uuid.uuid4()
    first = covers.make(WS, vid, title, None, frame=FRAME)
    assert covers.make(WS, vid, title, None, frame=FRAME)["style"] == first["style"]  # kept
    again = covers.make(WS, vid, title, None, frame=FRAME, again=True)
    assert again["style"] != first["style"] and covers.path_for(WS, vid).is_file()
    assert covers.current(WS, vid)["style"] == again["style"]
    with pytest.raises(covers.CoverError):
        covers.make(WS, vid, title, None, frame=FRAME, style="big_number")  # no number in it


def test_the_library_card_offers_the_cover_and_the_router_serves_it():
    js = (ROOT / "src/tce/api/workspace.js").read_text(encoding="utf-8")
    card = re.search(r"^  function libraryCard\(.*?^  \}$", js, re.M | re.S).group(0)
    assert card.count("coverBlock(item)") == 2  # a published card and one ready to post
    assert "data-cover-again" in js and '"/cover"' in js
    router = (ROOT / "src/tce/api/routers/production.py").read_text(encoding="utf-8")
    for route in ('@router.get("/uploads/{upload_id}/cover")', '@router.post("/uploads/{upload_id}/cover")',
                  '@router.get("/uploads/{upload_id}/cover.jpg")'):
        assert route in router


@pytest.mark.parametrize("lang", ["he", "fr"])
def test_the_cover_words_are_translated(lang):
    words = (ROOT / f"src/tce/api/i18n-{lang}.js").read_text(encoding="utf-8")
    for label in ("Cover", "Another style", *covers.STYLE_NAMES.values()):
        assert f'"{label}":' in words, (lang, label)
