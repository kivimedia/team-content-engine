"""T-29310 (Ziv, 15-Dec-2026): the interviewer's voice in a good, better, best edit.

He never hears or reads the interviewer while recording; the edit adds an ElevenLabs
voice asking about each quality before its round. No time is inserted (the render's keep
stays the one clock): the question goes into the pause he left before "Good", and a pause
too short for it leaves that question out with a sentence saying how long to pause."""

import asyncio
import json
import math
import os
import shutil
import struct
import subprocess
import wave
from dataclasses import replace
from pathlib import Path

import pytest

from tce.hooks import format_edit, format_library, formats, trend_voice
from tce.production.creatorz import reels

GBB = formats.GOOD_BETTER_BEST
LINES = {
    "open": "No AI agent wins every job.",
    "good": "Good: a chat assistant.",
    "better": "Better: an editor agent.",
    "best": "Best: a terminal agent.",
    "why": "It checks its own work.",
    "good-2": "Good: one writing agent.",
    "better-2": "Better: one with style notes.",
    "best-2": "Best: one that read your posts.",
    "why-2": "Your posts carry your voice.",
    "close": "Pick per job.",
}
ASKS = {"good": "What about coding?", "good-2": "And writing?"}


def _fmt():
    return replace(GBB, approved_lines=tuple(LINES.items()), approved_asks=tuple(ASKS.items()))


def _words(pause_before_round1=3.0, pause_before_round2=0.5):
    """One continuous take: each line's words 0.3 s apart, 0.4 s between lines, and the
    given pauses before each round's Good."""
    out, t = [], 0.5
    for step in ("open", "good", "better", "best", "why", "good-2", "better-2", "best-2", "why-2", "close"):
        if step == "good":
            t += pause_before_round1
        elif step == "good-2":
            t += pause_before_round2
        else:
            t += 0.4
        for word in LINES[step].split():
            out.append({"text": word, "start_s": round(t, 3), "end_s": round(t + 0.25, 3)})
            t += 0.3
    return out


def _tight(words):
    """What the tight cut keeps: each line alone, its pause cut out (a pause over 0.28 s is a jump cut)."""
    keep, cur = [], None
    for w in words:
        if cur and w["start_s"] - cur[1] <= 0.28:
            cur[1] = w["end_s"] + 0.08
        else:
            if cur:
                keep.append(cur)
            cur = [w["start_s"] - 0.05, w["end_s"] + 0.08]
    keep.append(cur)
    return [[round(a, 3), round(b, 3)] for a, b in keep]


def test_questions_come_from_the_approved_script_only():
    assert [(a.step, a.round, a.text) for a in trend_voice.asks(_fmt())] == [
        ("good", 1, "What about coding?"), ("good-2", 2, "And writing?")]
    assert trend_voice.asks(GBB) == []  # no approved script, no voice
    assert trend_voice.asks(None) == []


def test_format_on_reads_the_questions_beside_the_lines(monkeypatch):
    pick = {"script": {"state": "approved", "lines": dict(LINES),
                       "post": {k: {"asks": v, "icon": "robot"} for k, v in ASKS.items()} | {"better": {"asks": "", "icon": "x"}}}}
    monkeypatch.setattr(format_library, "format_on", lambda *a, **k: (GBB, pick))
    fmt = format_edit.format_on("ws", "cand")
    assert dict(fmt.approved_asks) == ASKS
    pick["script"]["state"] = "draft"
    assert format_edit.format_on("ws", "cand").approved_asks == ()


def test_the_question_goes_into_his_pause_and_a_short_pause_says_so():
    words = _words(3.0, 0.5)
    keep = _tight(words)
    wanted = trend_voice.asks(_fmt())
    at = trend_voice.line_starts(_fmt(), words, keep, wanted)
    assert words[at["good"]]["text"] == "Good:" and words[at["good-2"]]["text"] == "Good:"
    assert at["good"] < at["good-2"]
    lengths = {"What about coding?": 1.4, "And writing?": 1.1}
    files = {t: f"/x/{n}.mp3" for n, t in enumerate(lengths)}
    new, holds, left = trend_voice.make_room(keep, words, at, wanted, lengths, files)
    good = words[at["good"]]["start_s"]
    # round 1: the range that starts with Good now reaches back into his pause, by the question and its air
    assert [h.step for h in holds] == ["good"]
    assert holds[0].start == pytest.approx(good - (trend_voice.LEAD_S + 1.4 + trend_voice.TAIL_S), abs=1e-3)
    j = next(j for j, (a, b) in enumerate(new) if a <= good < b)
    assert new[j][0] == holds[0].start and new[j][1] == keep[j][1]
    # never into his previous word, and nothing else in the keep moved
    prev_end = max(w["end_s"] for w in words if w["end_s"] <= good)
    assert holds[0].start >= prev_end + trend_voice.GUARD_S
    assert [r for k, r in enumerate(new) if k != j] == [r for k, r in enumerate(keep) if k != j]
    # round 2: a half-second pause cannot carry a 1.1 s question; said plainly, nothing invented
    assert len(left) == 1 and "round 2" in left[0] and "Pause about" in left[0]
    assert trend_voice.said(holds, left, "").startswith("The interviewer asks before the first round.")


def test_the_voice_moment_lands_on_the_shot_that_opens_in_the_pause():
    words = _words(3.0, 3.0)
    keep = _tight(words)
    wanted = trend_voice.asks(_fmt())
    at = trend_voice.line_starts(_fmt(), words, keep, wanted)
    lengths = {"What about coding?": 1.4, "And writing?": 1.1}
    files = {t: f"/x/{n}.mp3" for n, t in enumerate(lengths)}
    new, holds, left = trend_voice.make_room(keep, words, at, wanted, lengths, files)
    assert len(holds) == 2 and left == []
    shots = reels.shots_for(new, words)
    added = trend_voice.moments(holds, shots)
    assert [m["file"] for m in added] == ["/x/0.mp3", "/x/1.mp3"]
    for m, h in zip(added, holds):
        shot = next(s for s in shots if s["pick"] == m["at"]["pick"])
        # the question starts inside his kept pause and ends before his Good
        q0 = shot["out_in"] + trend_voice.LEAD_S
        good_out = next(w["s"] for s in shots for w in s["owords"] if w["text"] == "Good:" and s["out_in"] >= shot["out_in"])
        assert q0 + h.seconds <= good_out - trend_voice.TAIL_S + 0.05
        assert not [w for s in shots for w in s["owords"] if q0 - 0.01 < w["s"] < q0 + h.seconds]  # nothing he says under it


def test_each_question_is_bought_once_and_kept(tmp_path):
    calls = []

    async def speak(text, path):
        calls.append(text)
        path.write_bytes(b"ID3fake")
        return 1.25

    wanted = trend_voice.asks(_fmt())
    files, lengths, failed = asyncio.run(trend_voice.voice_files(wanted, tmp_path, "v", "m", speak))
    assert failed == "" and calls == ["What about coding?", "And writing?"]
    again = asyncio.run(trend_voice.voice_files(wanted, tmp_path, "v", "m", speak))
    assert calls == ["What about coding?", "And writing?"] and again[0] == files and again[1] == lengths

    async def down(text, path):
        raise RuntimeError("401 unauthorized")

    files, lengths, failed = asyncio.run(trend_voice.voice_files(wanted, tmp_path / "other", "v", "m", down))
    assert files == {} and "was not added" in failed


def _tone(path, seconds, freq, amp, rate=48000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * n / rate)))
                               for n in range(int(seconds * rate))))


def _rms(wav, t0, t1):
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-ss", str(t0), "-to", str(t1), "-ac", "1", "-ar", "48000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    vals = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    return math.sqrt(sum(v * v for v in vals) / max(1, len(vals))) / 32768


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_engine_mixes_the_question_into_his_silence(tmp_path):
    """The engine's own mix stage: his voice is silent from 1 to 3 s, the question plays at 1.2 s."""
    from tce.production.creatorz.engine.creatorz_reel import compose_plan, measure, mix

    work = tmp_path
    voice = work / "voice.wav"
    # his voice: a tone, then 2 s of silence (the pause), then a tone
    with wave.open(str(voice), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        frames = []
        for n in range(4 * 48000):
            t = n / 48000
            on = t < 1.0 or t >= 3.0
            frames.append(struct.pack("<h", int(0.3 * 32767 * math.sin(2 * math.pi * 220 * t)) if on else 0))
        w.writeframes(b"".join(frames))
    question = work / "ask.wav"
    _tone(question, 1.2, 660, 0.3)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=64x112:r=25:d=4", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(work / "overlay.mp4")], check=True)
    shots = [{"pick": 0, "src_in": 0.0, "src_out": 1.0, "out_in": 0.0, "out_out": 1.0, "owords": [], "face": None},
             {"pick": 1, "src_in": 1.0, "src_out": 4.0, "out_in": 1.0, "out_out": 4.0, "owords": [], "face": None}]
    (work / "edit.json").write_text(json.dumps({"duration": 4.0, "shots": shots}))
    plan = {"work": str(work), "out": str(work / "reel.mp4"), "bed": None,
            "moments": [{"type": "voice", "at": {"pick": 1, "at": "start", "offset": 0.2}, "file": str(question), "gain": -1}]}
    voices = []
    for m in plan["moments"]:
        voices.append((round(compose_plan.resolve(m["at"], shots), 3), m["file"], float(m["gain"])))
    (work / "events.json").write_text(json.dumps({"sfx": [], "voices": voices}))
    mix.run(plan)
    mixed = work / "mix.wav"
    assert _rms(mixed, 1.4, 2.2) > 0.02          # the question is heard in his pause
    assert _rms(mixed, 2.6, 2.9) < 0.01           # and it has ended before he speaks again
    assert _rms(mixed, 0.2, 0.8) > 0.02 and _rms(mixed, 3.2, 3.8) > 0.02
    # the pause the question fills is not counted as dead air
    sd = subprocess.run(["ffmpeg", "-i", str(voice), "-af", "silencedetect=noise=-35dB:d=0.3", "-f", "null", "-"],
                        capture_output=True, text=True).stderr
    assert measure._pauses(sd, []) and measure._pauses(sd, voices) == []


def test_the_engine_plan_refuses_a_voice_with_no_file(tmp_path):
    from tce.production.creatorz.engine.creatorz_reel import plan as planmod

    base = {"schema": planmod.SCHEMA, "source": str(tmp_path / "a.mp4"), "words": str(tmp_path / "w.json"),
            "picks": [{"span": [0, 1]}]}
    with pytest.raises(planmod.PlanError, match="voice"):
        planmod.normalize({**base, "moments": [{"type": "voice", "at": 1.0, "file": str(tmp_path / "gone.mp3")}]})
    ok = tmp_path / "q.mp3"
    ok.write_bytes(b"x")
    assert planmod.normalize({**base, "moments": [{"type": "voice", "at": 1.0, "file": str(ok)}]})["moments"]


def test_the_render_makes_room_and_says_what_it_did(tmp_path, monkeypatch):
    """The Creatorz render's own step: the voice made once per question, the keep reaching into his pause."""
    from tce.api.routers import production
    from tce.services import tts

    made = []

    class FakeTTS:
        def __init__(self, api_key, voice_id="", model="", output_dir="/tmp"):
            self.out = Path(output_dir)

        async def generate(self, segments, **_):
            text = segments[0]["narratorText"]
            made.append(text)
            folder = self.out / str(len(made))
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "voiceover.mp3"
            path.write_bytes(b"ID3fake")
            return tts.TTSResult(str(path), 1.2, 7, "v", "m", 0.0)

    monkeypatch.setattr(tts, "TTSService", FakeTTS)
    monkeypatch.setattr(production.settings, "elevenlabs_api_key", "k")
    monkeypatch.setattr(production.settings, "interviewer_voice_id", "v")
    said = []

    async def report(text):
        said.append(text)

    words = _words(3.0, 0.5)
    keep = _tight(words)
    src = tmp_path / "take.mp4"
    new, holds, note = asyncio.run(production._interviewer_room(_fmt(), keep, words, src, report))
    assert made == ["What about coding?", "And writing?"] and said == ["Making the interviewer's 2 questions"]
    assert len(holds) == 1 and Path(holds[0].file).exists() and holds[0].file.startswith(str(tmp_path / ".take-interviewer"))
    assert note.startswith("The interviewer asks before the first round.") and "round 2" in note
    assert new != keep
    # a video with no questions is untouched, and with no voice set up nothing is bought
    assert asyncio.run(production._interviewer_room(GBB, keep, words, src, report)) == (keep, [], "")
    monkeypatch.setattr(production.settings, "elevenlabs_api_key", "")
    kept, none, why = asyncio.run(production._interviewer_room(_fmt(), keep, words, src, report))
    assert kept == keep and none == [] and "no voice is set up" in why and len(made) == 2
