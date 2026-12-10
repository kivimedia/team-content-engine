"""French captions split a word at its apostrophe or hyphen (8-Dec, IH4U, T-14573).

Joanne's French test take showed "d 'acheter", "l 'appartement", "étapes -là", and a
caption line broke between "d" and "'un", while her transcript said "d'acheter",
"l'appartement", "étapes-là". The recogniser (faster-whisper) starts a new word at a
lone apostrophe or hyphen, so those words reach the captions in two parts. In a French
workspace every caption builder (word boxes, plain subtitles, Creatorz) and the caption
checks join them back. English and Hebrew captions are byte for byte what they were.
Synthetic data.
"""

from __future__ import annotations

import hashlib
import json

from tce.production import qc, wordbox
from tce.production.creatorz import reels
from tce.production.creatorz.engine.creatorz_reel import compose_plan
from tce.production.retakes import build_cues, join_split_words, to_ass, to_srt

# Her sentence as the recogniser heard it: each word with its own timing.
HEARD = ["Je", "viens", "d", "'acheter", "l", "'appartement,", "et", "toutes", "ces", "étapes", "-là",
         "font", "partie", "d", "'un", "plan."]
WRITTEN = ["Je", "viens", "d'acheter", "l'appartement,", "et", "toutes", "ces", "étapes-là",
           "font", "partie", "d'un", "plan."]
KEEP = [[0.0, 3.27], [3.29, 60.0]]  # one cut, between two words


def timed(texts: list[str], start: float = 0.0, step: float = 0.3) -> list[dict]:
    out, t = [], start
    for w in texts:
        out.append({"text": w, "start": round(t, 3), "end": round(t + step - 0.05, 3)})
        t += step
    return out


def _split_off(text: str) -> bool:
    return text[:1] in ("'", "’", "-")


def test_french_word_box_captions_split_at_apostrophes_and_hyphens():
    words = timed(HEARD)
    on_edit = wordbox.on_edit_timeline(words, KEEP, language="fr")
    pages = wordbox.pages(on_edit, "fr")
    shown = [w["text"] for p in pages for w in p.words]
    assert shown == WRITTEN
    # The joined word starts when its first part starts and ends when its last part ends.
    by_text = {w["text"]: w for p in pages for w in p.words}
    assert (by_text["d'acheter"]["start"], by_text["d'acheter"]["end"]) == (words[2]["start"], words[3]["end"])
    assert (by_text["étapes-là"]["start"], by_text["étapes-là"]["end"]) == (words[9]["start"], words[10]["end"])
    # What the render writes beside the file says the same words.
    assert [w["text"] for w in qc.caption_data(on_edit, pages, [])["words"]] == WRITTEN


def test_a_french_caption_line_never_breaks_between_d_and_un():
    words = timed(["Elle", "parle", "beaucoup", "d", "'un", "projet."])
    lines = [[w["text"] for w in line] for p in wordbox.pages(words, "fr") for line in p.lines]
    assert "d'un" in [t for line in lines for t in line]
    for line in lines:
        assert line[-1] not in ("d", "l", "qu"), lines
        assert not any(_split_off(t) for t in line), lines


def test_french_subtitles_split_at_apostrophes_and_hyphens():
    cues = build_cues({"words": timed(HEARD), "keep": KEEP}, "fr")
    text = " ".join(line for c in cues for line in c["lines"])
    assert text.split() == WRITTEN
    srt, ass = to_srt(cues), to_ass(cues, 1080, 1920)
    for broken in ("d 'acheter", "l 'appartement", "étapes -là", "d 'un"):
        assert broken not in srt and broken not in ass
    # No subtitle line ends on the first part of a split word.
    assert all(line.split()[-1] not in ("d", "l") for c in cues for line in c["lines"])


def test_an_elided_word_ending_in_an_apostrophe_joins_the_word_after_it():
    words = timed(["jusqu'", "à", "L'", "école", "qu'", "il", "aujourd", "'hui", "d’", "un", "a", "-t", "-il"])
    assert [w["text"] for w in join_split_words(words, "fr")] == [
        "jusqu'à", "L'école", "qu'il", "aujourd'hui", "d’un", "a-t-il"]
    # A quote, a dash before a number, and a word that is not an elision stay apart.
    kept = timed(["Il", "a", "dit", "'non'", "il", "fait", "-5", "aujourd'hui"])
    assert [w["text"] for w in join_split_words(kept, "fr")] == [w["text"] for w in kept]


def test_the_caption_check_reads_french_words_as_the_captions_show_them():
    words = timed(HEARD)
    on_edit = wordbox.on_edit_timeline(words, KEEP, language="fr")
    pages = wordbox.pages(on_edit, "fr")
    data = qc.caption_data(on_edit, pages, build_cues({"words": words, "keep": KEEP}, "fr"))
    # What the edit keeps comes from the plan, split as it was heard; so does the second listen.
    expected = [{"text": w["text"], "start": w["start"]} for w in wordbox.on_edit_timeline(words, KEEP)]
    check = qc.check_captions(data, expected, "fr")
    assert check["state"] == "pass" and check["captioned"] == len(WRITTEN), check
    heard = wordbox.on_edit_timeline(words, KEEP)
    assert qc.caption_playback(data, heard, "fr")["state"] == "pass"


def test_creatorz_captions_split_at_apostrophes_and_hyphens():
    plan_words = timed(HEARD, start=1.0)
    keep = [[0.95, 6.0]]
    words = reels.engine_words(plan_words, "fr")
    assert [w["text"] for w in words] == WRITTEN
    caps = compose_plan.captions(reels.shots_for(keep, words), "fr", gap_s=0.35)
    text = " ".join(c["text"] for c in caps)
    assert text.split() == WRITTEN
    assert [w["text"] for w in reels.engine_words(plan_words)] == HEARD  # English path, as before


def test_a_word_a_caption_note_starts_on_stays_its_own():
    words = timed(HEARD)
    mid = round((words[2]["start"] + words[2]["end"]) / 2, 3)
    anchors = [{"text": "d", "word_s": mid, "at_s": words[2]["start"]}]
    on_edit = wordbox.on_edit_timeline(words, KEEP, anchors, language="fr")
    texts = [w["text"] for w in on_edit]
    assert texts[2:4] == ["d", "'acheter"] and "caption_anchor" in on_edit[2]
    assert "l'appartement," in texts  # every other word is still joined
    assert [w["text"] for w in reels.engine_words(words, "fr", anchors)][2:4] == ["d", "'acheter"]


# ------------------------------------------------- English and Hebrew, exactly as before

EN = ["I", "don't", "think", "the", "students'", "books", "will", "tell", "'em", "it's", "a", "rock", "'n'",
      "roll", "thing."]
HE = ["אמרתי", "לו", "ג'ירפה", "וכו'", "בסוף", "צ'יפס", "עובד."]
# sha256 of every caption output below, computed on 1b4b0cfa (before this change).
BEFORE = {
    "en": "c1233b80631b6dd5d17bb6825a05e5b5f9e127b705276ea674cc80ac1753d6a4",
    "he": "acc793c35becac4c4bfd0140a1a8c6991bc724da376ed4d657b72bb591e1c19d",
}


def _fingerprint(texts: list[str], language: str) -> str:
    words = timed(texts)
    on_edit = wordbox.on_edit_timeline(words, KEEP, language=language)
    pages = wordbox.pages(on_edit, language)
    page_dump = [[p.start, p.end, [[[w["text"], w["start"], w["end"]] for w in line] for line in p.lines]]
                 for p in pages]
    cues = build_cues({"words": words, "keep": KEEP}, language)
    data = qc.caption_data(on_edit, pages, cues)
    expected = [{"text": w["text"], "start": w["start"]} for w in on_edit]
    blob = json.dumps(
        {"on_edit": on_edit, "pages": page_dump, "srt": to_srt(cues), "ass": to_ass(cues, 1080, 1920),
         "data": data, "check": qc.check_captions(data, expected, language),
         "play": qc.caption_playback(data, on_edit, language)},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def test_english_and_hebrew_captions_are_byte_for_byte_unchanged():
    assert _fingerprint(EN, "en") == BEFORE["en"]
    assert _fingerprint(HE, "he") == BEFORE["he"]
    # Why the join is French only: in English "don't" is one word already, and
    # "students' books" and "tell 'em" are two words each; Hebrew "וכו'" ends a word.
    shown = [w["text"] for p in wordbox.pages(timed(EN), "en") for w in p.words]
    assert shown == EN
    assert [w["text"] for w in join_split_words(timed(HE), "he")] == HE
