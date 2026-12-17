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
    # 17-Dec: one cover under the title of every edited card, published or not.
    assert card.count("coverBlock(item)") == 1 and "html.slice(0, headEnd) + cover" in card
    assert "data-cover-again" in js and '"/cover"' in js
    # A tap opens it full size with its words to change; the player shows it as a poster.
    for marker in ("data-cover-view", "data-cover-words", "function openViewer", "setTimeout(askMissingCovers, 0)", "' poster=\"'"):
        assert marker in js, marker
    router = (ROOT / "src/tce/api/routers/production.py").read_text(encoding="utf-8")
    for route in ('@router.get("/uploads/{upload_id}/cover")', '@router.post("/uploads/{upload_id}/cover")',
                  '@router.get("/uploads/{upload_id}/cover.jpg")'):
        assert route in router


@pytest.mark.parametrize("lang", ["he", "fr"])
def test_the_cover_words_are_translated(lang):
    words = (ROOT / f"src/tce/api/i18n-{lang}.js").read_text(encoding="utf-8")
    for label in ("Cover", "Another style", *covers.STYLE_NAMES.values()):
        assert f'"{label}":' in words, (lang, label)


def test_his_own_words_replace_the_topic_and_stay_until_cleared():
    title = "Why most coaches lose clients in the first week"
    vid = uuid.uuid4()
    first = covers.make(WS, vid, title, None, frame=FRAME, text="  Stop   losing clients  ")
    assert first["text"] == "Stop losing clients"
    again = covers.make(WS, vid, title, None, frame=FRAME, again=True)
    assert again["text"] == "Stop losing clients" and again["style"] != first["style"]
    card = covers.card(WS, vid)
    assert card["text"] == "Stop losing clients" and card["url"].startswith(f"production/uploads/{vid}/cover.jpg?v=")
    cleared = covers.make(WS, vid, title, None, frame=FRAME, text="")
    assert "text" not in cleared and covers.card(WS, vid)["text"] == ""
    assert covers.card(WS, uuid.uuid4()) is None


def test_missing_covers_are_drawn_for_every_edited_video(tmp_path):
    import asyncio

    clip = tmp_path / "edit.mp4"
    clip.write_bytes(b"not a real video")  # ffmpeg cannot read it: the cover falls back to a plain frame
    vids = [uuid.uuid4() for _ in range(5)]

    async def run():
        covers.start_missing(WS, [(v, "3 ways to raise prices", clip) for v in vids], None, "en")
        for _ in range(200):
            await asyncio.sleep(0.05)
            if str(WS) not in covers._drawing:
                break

    asyncio.run(run())
    made = [v for v in vids if covers.card(WS, v)]
    assert len(made) == covers.MISSING_AT_ONCE  # a few per Library visit, the rest on the next
    covers.start_missing(WS, [(v, "x", clip) for v in vids], None, "en")  # no running loop: does nothing, no error
    lib = (ROOT / "src/tce/editorial/library.py").read_text(encoding="utf-8")
    assert '"cover": covers.card(ws, upload.id) if upload.edited_path else None' in lib
    assert "_draw_missing_covers(ws, items, uploads, titles)" in lib
