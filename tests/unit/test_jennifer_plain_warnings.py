"""Jennifer's warnings are read by the client, so they are said in everyday words.

Ziv, 14 Dec: "that language is not human-friendly ... make sure that warnings are always
human-friendly". James's example on the Library card was "the loudness is -15.5 LUFS where
-14 is the target, and the render could not correct it". No sound-meter units, no
"render", no "audio check": what the person would notice, and where.
"""

from tce.production import qc

TECH = ("lufs", " db", "target", "ceiling", "render", "audio check", "audio times",
        "corresponding", "consecutive", "checking only")


def plain_enough(text: str) -> None:
    low = text.lower()
    assert not [t for t in TECH if t in low], text


def details(found):
    return [p["detail"] for p in found["problems"]]


def test_a_quiet_video_says_the_voice_is_too_quiet():
    found = qc.check_loudness({"lufs": -15.5, "true_peak_db": -3.0}, 45)
    assert found["problems"][0]["kind"] == "loudness"
    (detail,) = details(found)
    plain_enough(detail)
    assert "too quiet" in detail
    assert found["problems"][0]["lufs"] == -15.5  # the number stays in the data, off the card


def test_a_loud_video_says_it_is_too_loud():
    (detail,) = details(qc.check_loudness({"lufs": -11.0, "true_peak_db": -3.0}, 45))
    plain_enough(detail)
    assert "too loud" in detail


def test_a_peak_over_the_limit_says_it_may_crackle():
    found = qc.check_loudness({"lufs": -14.0, "true_peak_db": 0.4}, 45)
    assert found["problems"][0]["kind"] == "peak"
    (detail,) = details(found)
    plain_enough(detail)
    assert "crackle" in detail


def test_a_caption_the_voice_does_not_say_is_said_plainly():
    boxes = [{"text": t, "start": n * 0.25, "end": n * 0.25 + 0.24}
             for n, t in enumerate("the answer he was asking to feel in control".split())]
    heard = [w for w in boxes if w["text"] not in {"he", "was", "asking"}]
    found = qc.caption_playback({"boxes": boxes, "mode": "wordbox"}, heard)
    assert found["problems"][0]["kind"] == "caption_audio_mismatch"
    for detail in details(found):
        plain_enough(detail)
        assert detail[0].islower() and not detail.endswith(".")  # it sits inside her one line


def test_the_held_line_reads_as_one_plain_sentence():
    loud = qc.check_loudness({"lufs": -15.5, "true_peak_db": -3.0}, 45)
    verdict = qc.decide({"loudness": loud}, round_no=1)
    assert verdict["state"] == "held"
    plain_enough(verdict["line"])
    assert verdict["line"].startswith("Jennifer is holding this video: your voice came out too quiet")
    assert ".." not in verdict["line"]


def test_the_check_only_line_says_what_she_did_in_plain_words():
    loud = qc.check_loudness({"lufs": -15.5, "true_peak_db": -3.0}, 45)
    verdict = qc.decide({"loudness": loud}, round_no=0, mode="report")
    plain_enough(verdict["line"])
    assert verdict["line"].startswith("Jennifer spotted 1 thing and left it as it is")
