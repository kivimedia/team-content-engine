"""Per-workspace French (8-Dec): a French client workspace works like the Hebrew one.

Its speech is recognised as French, a stretch heard again is compared with French
(never marked "NOT ENGLISH" and cut as an aside), the captions draw every French
letter and leave French fillers out, the auto-edit knows French fillers, stopwords
and negations, and every LLM job asks for spoken French. Hebrew and English
workspaces behave exactly as before. Synthetic data.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tce.db import workspace_filter
from tce.db.workspace_filter import set_workspace_context
from tce.settings import settings

FR_WS = uuid.UUID("5f1a7c2e-0b3d-4e8f-9a61-2c4d6e8f0a13")
HE_WS = uuid.UUID("40c0f179-7d5e-4397-b4de-b0b2f3e96fc2")
OWNER_WS = uuid.UUID("30c13a7e-432f-4c3a-bade-52483262d793")


@pytest.fixture
def french_on(monkeypatch):
    monkeypatch.setattr(settings, "workspace_languages", f"{HE_WS}:he,{FR_WS}:fr", raising=False)
    yield
    set_workspace_context(None)


def said(text: str, start: float = 0.0, step: float = 0.3) -> list[dict]:
    out, t = [], start
    for w in text.split():
        out.append({"text": w, "start_s": round(t, 3), "end_s": round(t + step - 0.05, 3),
                    "precision": "word"})
        t += step
    return out


def timed(text: str, start: float = 0.0, step: float = 0.3) -> list[dict]:
    out, t = [], start
    for w in text.split():
        out.append({"text": w, "start": round(t, 3), "end": round(t + step - 0.05, 3)})
        t += step
    return out


def _window(words):
    from tce.production import relisten

    last = len(words) - 1
    return [relisten.Window(float(words[0]["start_s"]), float(words[-1]["end_s"]), 0, last, ["test"],
                            [(0, last)])]


# ---------------------------------------------------------------- 1. the setting


def test_the_setting_keeps_a_french_workspace_french(french_on):
    assert workspace_filter.workspace_language(FR_WS) == "fr"
    assert workspace_filter.workspace_language(HE_WS) == "he"
    assert workspace_filter.workspace_language(OWNER_WS) == "en"
    set_workspace_context(FR_WS)
    assert workspace_filter.workspace_language() == "fr"


# ---------------------------------------------------------------- 2. speech recognition


def test_speech_recognition_and_the_second_listen_ask_for_french(french_on, monkeypatch, tmp_path):
    from tce.api.routers import production as prod

    monkeypatch.setattr(prod.settings, "production_transcribe_language", "", raising=False)
    assert prod._asr_language(FR_WS) == "fr"
    assert prod._asr_language(HE_WS) == "he" and prod._asr_language(OWNER_WS) is None  # as before
    french = [{"text": t} for t in "Bonjour à tous, je suis Joanne".split()]
    assert prod._main_language(FR_WS, french) == "fr"
    assert prod._main_language(OWNER_WS, french) == "en"  # an owner's Latin words, as before
    assert prod._clip_language(FR_WS) == {"language": "fr"}
    assert prod._clip_language(OWNER_WS) == {}

    asked: list = []

    async def fake_clip(path, a, b, **kw):
        asked.append(kw.get("language", "MISSING"))
        return {"words": [{"word": "bonjour", "start": 0.0, "end": 0.4}]}

    monkeypatch.setattr(prod.settings, "production_qc_listen", True, raising=False)
    monkeypatch.setattr(prod.settings, "production_transcribe_ws_url", "ws://x", raising=False)
    monkeypatch.setattr(prod.media, "transcribe_clip", fake_clip)
    asyncio.run(prod._qc_listen(tmp_path / "x.mp4", 1.0, ws=FR_WS))
    asyncio.run(prod._qc_listen(tmp_path / "x.mp4", 1.0, ws=OWNER_WS))
    assert asked == ["fr", None]


def test_a_french_take_heard_again_is_never_marked_not_english(french_on):
    """The bug (scoping, 7-Dec): a French workspace was English, so every French
    stretch the second listen heard was tagged another language and shown to the
    editor as NOT ENGLISH, to be cut as an aside."""
    from tce.api.routers import production as prod
    from tce.production import autoedit, relisten

    words = said("Bonjour je suis Joanne et je vous explique tout")
    main = prod._main_language(FR_WS, words)
    heard = [{"words": [], "language": "fr", "language_probability": 1.0}]
    out, report = relisten.merge(words, _window(words), heard, main_language=main)
    assert not any(w.get("lang") for w in out)
    assert report[0]["result"] == "same"
    assert "NOT ENGLISH" not in autoedit.review_transcript(out, language=main)


def test_the_second_listen_marks_a_stretch_against_the_main_language():
    from tce.production import relisten

    words = said("Bonjour à tous")
    aside = {"words": [], "language": "he", "language_probability": 0.91}
    out, report = relisten.merge(words, _window(words), [aside], main_language="fr")
    assert {w.get("lang") for w in out} == {"he"} and report[0]["result"] == "not French"
    french = {"words": [], "language": "fr", "language_probability": 0.97}
    out, report = relisten.merge(words, _window(words), [french], main_language="fr")
    assert not any(w.get("lang") for w in out)
    # An English workspace, exactly as before: French is another language there.
    out, report = relisten.merge(words, _window(words), [french], main_language="en")
    assert {w.get("lang") for w in out} == {"fr"} and report[0]["result"] == "not English"
    assert relisten.heard_in(french, "fr") and not relisten.heard_in(french, "en")
    assert relisten.english({"language": "en", "language_probability": 0.9})


def test_the_editor_reads_a_marked_stretch_as_not_french():
    from tce.production import autoedit

    words = said("Bonjour à tous")
    words[2]["lang"] = "he"
    fr = autoedit.review_transcript(words, language="fr")
    assert "(NOT FRENCH - heard as 'he')" in fr and "NOT ENGLISH" not in fr
    assert "(NOT ENGLISH - heard as 'he')" in autoedit.review_transcript(words)  # as before
    prompt = autoedit.review_prompt(words, "ctx", language="fr")
    assert "NOT FRENCH" in prompt and autoedit.review_prompt(words, "ctx") == autoedit.review_prompt(
        words, "ctx", language="en")


# ---------------------------------------------------------------- 3. the editor's instructions


def test_jennifer_review_in_french_drops_the_english_only_rules():
    from tce.production import autoedit, qc

    fr = autoedit.review_system(["Maple"], language="fr")
    assert "English with an Israeli accent" not in fr and "NOT ENGLISH" not in fr
    assert "spoken French" in fr and "NOT FRENCH" in fr and "written in French" in fr
    assert autoedit.review_system(["Maple"]) == autoedit.review_system(["Maple"], language="en")
    fr_q = qc.asides_system(["Maple"], language="fr")
    assert "English with an Israeli accent" not in fr_q and "French is never an aside" in fr_q
    assert qc.asides_system(["Maple"]) == qc.asides_system(["Maple"], language="en")


def test_a_french_client_review_is_about_her_in_french():
    from tce.editorial.persona import Persona
    from tce.production import autoedit, qc

    joanne = Persona(workspace_id=FR_WS, name="Joanne", full_name="Joanne Test", language="fr")
    text = autoedit.review_system([], language="fr", persona=joanne)
    assert "You edit Joanne's walking videos." in text and "Ziv" not in text
    assert "English with an Israeli accent" not in text and "dogs" not in text
    assert "French is never an aside" in text
    asides = qc.asides_system([], language="fr", persona=joanne)
    assert "Joanne films" in asides and "Ziv" not in asides and "in Hebrew too" not in asides
    assert "French is never an aside" in asides


def test_review_request_follows_the_french_workspace():
    from tce.api.routers import production as prod

    words = said("Bonjour à tous")
    words[0]["lang"] = "en"
    prompt, system = prod._review_request(words, "", language="fr")
    assert "NOT FRENCH" in system and "NOT ENGLISH" not in system
    assert "(NOT FRENCH - heard as 'en')" in prompt


# ---------------------------------------------------------------- 4. captions

pytest.importorskip("PIL")

FRENCH_LETTERS = "àâæçéèêëîïôœùûüÿ ÀÂÆÇÉÈÊËÎÏÔŒÙÛÜŸ « » ’ € …"


def test_every_french_letter_draws_in_the_french_caption_font():
    from tce.production import wordbox

    words = timed("« Œuvre » cœur, Ÿ À É È Ç Ô Æ æ ’ l’été … 3 €")
    assert wordbox.usable(words, language="fr")
    assert not wordbox.usable(timed("cœur Œuvre"))  # the English path, exactly as before
    assert wordbox.font_path("fr").exists() and wordbox.font_path("en") == wordbox.FONT_PATH
    from PIL import Image, ImageDraw

    font = wordbox._Layout(1080, 1920, language="fr").font(116)

    def drawn(char: str) -> bytes:
        image = Image.new("L", (240, 240))
        ImageDraw.Draw(image).text((40, 180), char, font=font, fill=255, anchor="ls")
        return image.tobytes()

    missing = drawn(chr(0xE000))  # a private-use code point: the font's empty box
    blank = [c for c in FRENCH_LETTERS.replace(" ", "") if drawn(c) == missing]
    assert blank == []
    roboto = wordbox._Layout(1080, 1920).font(116)  # why French draws in Heebo: Roboto has no Ÿ
    image = Image.new("L", (240, 240))
    ImageDraw.Draw(image).text((40, 180), chr(0x178), font=roboto, fill=255, anchor="ls")
    nothing = Image.new("L", (240, 240))
    ImageDraw.Draw(nothing).text((40, 180), chr(0xE000), font=roboto, fill=255, anchor="ls")
    assert image.tobytes() == nothing.tobytes()


def test_a_french_caption_band_draws_left_to_right(tmp_path):
    from PIL import Image

    from tce.production import wordbox

    pages = wordbox.pages(timed("Le cœur « Très » Œuvre"), language="fr")
    layout = wordbox._Layout(1080, 1920, language="fr")
    _size, placed = layout.place(pages[0])
    xs = [x for x, y, _w in placed if y == placed[0][1]]
    assert xs == sorted(xs) and not layout.rtl
    band = wordbox.render_band(pages, 1080, 1920, tmp_path, 3.0, language="fr")
    pngs = sorted(Path(tmp_path).glob("p0000-w*.png"))
    assert band["states"] >= 2 and pngs and Image.open(pngs[0]).getbbox() is not None


def test_french_fillers_leave_the_captions_only_in_the_french_workspace():
    from tce.production import wordbox

    words = timed("Euh alors ben du coup on y va, hein?")
    kept = [w["text"] for p in wordbox.pages(words, language="fr") for w in p.words]
    assert kept == ["alors", "on", "y", "va,"]
    assert len([w for p in wordbox.pages(words) for w in p.words]) == 9  # English, as before
    # A name and a real "coup" stay.
    named = [w["text"] for p in wordbox.pages(timed("On a vu Ben hier."), language="fr") for w in p.words]
    assert named == ["On", "a", "vu", "Ben", "hier."]
    blow = [w["text"] for p in wordbox.pages(timed("un vrai coup de foudre, du coup de foudre"), language="fr")
            for w in p.words]
    assert blow[-4:] == ["du", "coup", "de", "foudre"]


def test_the_caption_check_counts_french_fillers_as_unspoken():
    from tce.production import qc

    words = [{"text": t} for t in "euh alors on y va".split()]
    assert [w["text"] for w in qc.spoken(words, "fr")] == ["alors", "on", "y", "va"]
    assert len(qc.spoken(words)) == 5  # English, as before


# ---------------------------------------------------------------- 5. auto-edit


def test_french_hesitations_are_cut_only_in_the_french_workspace():
    from tce.production.retakes import plan_edit

    words = said("Alors euh on commence.")
    fr = plan_edit(words, [], language="fr")
    en = plan_edit(words, [])
    assert fr["stats"]["fillers"] == 1 and "euh" not in fr["kept_text"]
    assert en["stats"]["fillers"] == 0


def test_common_french_words_are_not_content():
    from tce.production import retakes

    with retakes.language_scope("fr"):
        assert retakes.lost_content_words("les des une est pour avec dans très déjà", "") == []
    assert retakes.lost_content_words("les des une est pour avec dans", "") != []  # English, as before


def test_a_french_negation_counts_as_a_negation():
    from tce.production import retakes

    with retakes.language_scope("fr"):
        assert retakes.negations_in("ce n'est pas cher, jamais sans vous") == ["pas", "jamais", "sans"]
    assert retakes.negations_in("ce n'est pas cher") == []  # English, as before


# ---------------------------------------------------------------- 6. LLM jobs


def _req(ws, system="You write posts.", version="v1"):
    from tce.llm import LLMRequest

    return LLMRequest(job_type="t", agent_name="a", messages=[{"role": "user", "content": "x"}],
                      system=system, prompt_version=version, workspace_id=ws)


def test_every_prompt_in_the_french_workspace_asks_for_spoken_french(french_on):
    from tce.llm.provider import FRENCH_STYLE, HEBREW_STYLE, job_workspace, localize_request

    req = localize_request(_req(FR_WS))
    assert FRENCH_STYLE in req.system and "spoken French" in req.system
    assert req.system.startswith("You write posts.") and HEBREW_STYLE not in req.system
    assert req.prompt_version == "v1.fr"
    again = localize_request(req)  # a replayed job is not changed twice
    assert again.system == req.system and again.prompt_version == req.prompt_version
    assert job_workspace(FR_WS) == FR_WS
    he = localize_request(_req(HE_WS))  # Hebrew, exactly as before
    assert he.system == f"You write posts.\n\n{HEBREW_STYLE}" and he.prompt_version == "v1.he"
    owner = _req(OWNER_WS)
    assert localize_request(owner) is owner


def test_a_french_clients_assistant_and_post_writer_speak_french():
    from tce.editorial import conversation
    from tce.editorial.persona import Persona
    from tce.production import publishing

    joanne = Persona(workspace_id=FR_WS, name="Joanne", full_name="Joanne Test", language="fr")
    assert "Answer Joanne in French" in conversation.system_for(joanne)
    assert "Write in natural spoken French" in publishing.copy_system(joanne)
    english = Persona(workspace_id=OWNER_WS, name="Connie", full_name="Connie Test")
    assert "French" not in conversation.system_for(english) and "French" not in publishing.copy_system(english)


def test_why_this_is_yours_reads_in_french(french_on):
    from tce.editorial import briefs

    def idea(ws, *kinds):
        return SimpleNamespace(
            workspace_id=ws, title="t", audience="both", lesson="l", public_angle="a",
            freshness_role="evergreen", citations_private=[{"source_kind": k} for k in kinds],
            reasons_to_care=["Les taux baissent."], public_safety_notes="",
        )

    fr = briefs.seed_brief(idea(FR_WS, "standing_fact", "spoken_idea"))["why_this_is_yours"]
    assert fr == "Le lien avec vous : votre travail, une idée que vous avez dite vous-même. Les taux baissent."
    owner = briefs.seed_brief(idea(OWNER_WS, "spoken_idea"))["why_this_is_yours"]
    assert owner == "It came out of an idea you said yourself. Les taux baissent."  # as before


def test_a_french_reel_is_planned_in_french():
    from tce.production.creatorz import reels

    shots = [{"pick": 0, "out_in": 0.0, "out_out": 3.5, "text": "Bonjour à tous"}]
    assert reels.moments_prompt(shots, "fr").startswith("Language: French.")
    assert reels.moments_prompt(shots, "he").startswith("Language: Hebrew.")
    assert reels.moments_prompt(shots, "en").startswith("Language: English.")


def test_french_frames_are_read_in_french_when_the_box_has_it():
    from tce.production import frame_text

    assert frame_text.ocr_languages("fr", {"eng", "heb", "fra"}) == "fra+eng"
    assert frame_text.ocr_languages("fr", {"eng", "heb"}) == "eng"  # no French model: as English
    assert frame_text.ocr_languages("he", {"eng", "heb"}) == "heb+eng"
    assert frame_text.ocr_languages("en", {"eng", "heb", "fra"}) == "eng"


# ---------------------------------------------------------------- 7. invented memories


@pytest.mark.parametrize(
    "text",
    [
        "אני זוכרת את הלקוחה הראשונה שלי",
        "Je me souviens d'un couple de Lyon",
        "Je me rappelle ce jour-là",
        "je m’en souviens très bien",
        "Un jour, j'ai rencontré une famille de Paris",
        "Ça m’est arrivé l'an dernier",
        "L'année dernière j'ai aidé un couple",
        "J'ai accompagné une famille à Netanya",
    ],
)
def test_the_invented_memory_check_catches_feminine_hebrew_and_french(text):
    from tce.editorial import lane_packets, lane_profile

    assert lane_profile._INVENTED_MEMORY.search(text), text
    assert lane_packets._MEMORY_HE.search(text) or lane_profile._INVENTED_MEMORY.search(text)


@pytest.mark.parametrize(
    "text",
    ["אני זוכרת את הלקוחה הראשונה שלי", "Je me souviens d'un couple", "Un jour, j'ai signé"],
)
def test_a_packet_never_narrates_her_memory(text):
    from tce.editorial import lane_packets

    assert lane_packets._INVENTED_EVENT.search(text) or lane_packets._EVENT_HE.search(text), text


@pytest.mark.parametrize(
    ("seat", "person", "language"),
    [("tce-malki", "Malki", "Hebrew"), ("tce-joanne", "Joanne", "French")],
)
def test_each_ih4u_seat_speaks_her_language_in_her_words(seat, person, language):
    import json
    import re

    folder = Path(__file__).resolve().parents[2] / "deploy" / "voice-seat"
    brief = (folder / f"{seat}-brief.md").read_text(encoding="utf-8")
    assert f"{person} speaks {language}: speak {language} to her on every call" in brief
    assert f"8. Speak {language}, unless she asks for English." in brief
    assert not re.search(r"\b(he|his|him|Ziv|Connie)\b", brief)
    connie = json.loads((folder / "tce-connie.json").read_text(encoding="utf-8"))
    assert json.loads((folder / f"{seat}.json").read_text(encoding="utf-8")) == connie


@pytest.mark.parametrize(
    "text",
    [
        "Vous souvenez-vous de votre premier appartement ?",
        "Une fois que vous avez signé, que se passe-t-il ?",
        "Si j'étais vous, je comparerais deux banques.",
        "מה את זוכרת מהדירה הראשונה שלך?",
        "What would you tell a family moving this year?",
    ],
)
def test_questions_and_advice_stay_legal(text):
    from tce.editorial import lane_packets, lane_profile

    assert not lane_profile._INVENTED_MEMORY.search(text), text
    assert not lane_packets._INVENTED_EVENT.search(text), text
