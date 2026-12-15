"""The interviewer's voice in a trend edit (T-29310, Ziv 15-Dec-2026).

For good, better, best Jennifer adds an interviewer's voice that asks about each quality
before its round. He never hears or reads it while recording: he only says good, better,
best and the answers. The writer already stores each question beside its line
(script.post[step].asks, never on the prompter); this puts it in the edit.

No time is inserted. The render's keep is the one clock his notes, the subtitles and
Jennifer's check read, so the question goes into the pause he really left before
"Good" (the coach tells him to leave a beat there). The tight cut takes that pause out;
here the kept range that starts the round reaches back into it, as far as the question
needs and never into a word. A pause too short for the question leaves that question out,
and the receipt says how long to pause next time.

The voice is ElevenLabs (stock interviewer voice from settings), one short file per
question, kept beside the upload so a second render does not pay again.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tce.hooks.formats import Format

LEAD_S = 0.2   # from the start of the kept pause to the question
TAIL_S = 0.3   # from the end of the question to his "Good"
GUARD_S = 0.08  # never reach closer than this to his previous word
GAIN_DB = -1.0


@dataclass(frozen=True)
class Ask:
    step: str
    round: int
    text: str


@dataclass(frozen=True)
class Hold:
    """One question placed: the kept range now starts at `start` (source seconds)."""

    step: str
    round: int
    text: str
    file: str
    seconds: float
    start: float


def asks(fmt: Format | None) -> list[Ask]:
    """The questions on this video's approved script, in script order."""
    if fmt is None:
        return []
    said = dict(getattr(fmt, "approved_asks", ()) or ())
    out = []
    for step in fmt.steps:
        text = " ".join(str(said.get(step.id) or "").split())
        if step.asks and text:
            out.append(Ask(step.id, step.round, text))
    return out


def _token(raw: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(raw).casefold()) if c.isalnum())


def _kept(t: float, keep: list[list[float]]) -> int | None:
    for j, (a, b) in enumerate(keep):
        if a - 0.06 <= t < b:
            return j
    return None


def line_starts(fmt: Format, words: list[dict[str, Any]], keep: list[list[float]], wanted: list[Ask]) -> dict[str, int]:
    """step id -> index into `words` where his line for that step starts in the kept take.
    The approved line's first words are searched in order through the kept words; a line he
    changed falls back to the next "good" that starts a sentence."""
    approved = dict(fmt.approved_lines)
    kept = [(n, _token(w["text"])) for n, w in enumerate(words) if _kept(float(w["start_s"]), keep) is not None]
    kept = [(n, t) for n, t in kept if t]
    out: dict[str, int] = {}
    cursor = -1
    for ask in wanted:
        step = next(s for s in fmt.steps if s.id == ask.step)
        line = [t for t in (_token(x) for x in str(approved.get(step.id) or "").split()) if t][:3]
        found = None
        if line:
            for k in range(len(kept) - len(line) + 1):
                if kept[k][0] > cursor and [t for _, t in kept[k:k + len(line)]] == line:
                    found = kept[k][0]
                    break
        if found is None and step.word:
            for k, (n, t) in enumerate(kept):
                before = str(words[n - 1]["text"]) if n > 0 else ""
                starts = n == 0 or before.rstrip("\"')”’").endswith((".", "!", "?", ":"))
                if n > cursor and t == _token(step.word) and starts:
                    found = n
                    break
        if found is not None:
            out[ask.step] = found
            cursor = found
    return out


def make_room(
    keep: list[list[float]], words: list[dict[str, Any]], at: dict[str, int], wanted: list[Ask],
    lengths: dict[str, float], files: dict[str, str],
) -> tuple[list[list[float]], list[Hold], list[str]]:
    """The keep with each round's opening range reaching back into his pause, the questions
    placed, and one plain sentence per question left out."""
    new = [list(r) for r in keep]
    holds: list[Hold] = []
    left: list[str] = []
    for ask in wanted:
        name = "the first round" if ask.round <= 1 else f"round {ask.round}"
        if ask.step not in at:
            left.append(f"No question before {name}: its first line is not in this take.")
            continue
        if ask.text not in lengths:
            continue  # the voice itself failed; said once by the caller
        n = at[ask.step]
        word_start = float(words[n]["start_s"])
        j = _kept(word_start, new)
        need = LEAD_S + lengths[ask.text] + TAIL_S
        prev_end = max((float(w["end_s"]) for w in words if float(w["end_s"]) <= word_start + 1e-6 and w is not words[n]),
                       default=0.0)
        floor = max(prev_end + GUARD_S, new[j - 1][1] + 0.01 if j else 0.0)
        start = word_start - need
        mid_range = new[j][0] < prev_end  # his previous word is in the same kept range: no pause was kept
        if mid_range or start < floor:
            room = max(0.0, word_start - floor)
            left.append(
                f"No question before {name}: the pause before your line is {room:.1f} s and the question needs "
                f"{need:.1f} s. Pause about {round(need + 0.4)} seconds before “Good” next time."
            )
            continue
        new[j][0] = round(min(new[j][0], start), 3)
        holds.append(Hold(ask.step, ask.round, ask.text, files[ask.text], lengths[ask.text], new[j][0]))
    return new, holds, left


def moments(holds: list[Hold], shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One "voice" moment per question, at the first shot of the range that now starts in the pause."""
    out = []
    for h in holds:
        shot = min(shots, key=lambda s: abs(float(s["src_in"]) - h.start), default=None)
        if shot is None or abs(float(shot["src_in"]) - h.start) > 0.05:
            continue
        out.append({"type": "voice", "at": {"pick": shot["pick"], "at": "start", "offset": LEAD_S},
                    "file": h.file, "gain": GAIN_DB})
    return out


Speak = Callable[[str, Path], Awaitable[float]]


async def voice_files(wanted: list[Ask], folder: Path, voice_id: str, model: str, speak: Speak) -> tuple[
        dict[str, str], dict[str, float], str]:
    """text -> file and text -> seconds for each question, made once and kept; and one plain
    sentence when the voice could not be made (the render goes on without it)."""
    files: dict[str, str] = {}
    lengths: dict[str, float] = {}
    folder.mkdir(parents=True, exist_ok=True)
    for ask in wanted:
        if ask.text in files:
            continue
        key = hashlib.sha256(f"{voice_id}|{model}|{ask.text}".encode()).hexdigest()[:20]
        path = folder / f"ask-{key}.mp3"
        seconds_file = path.with_suffix(".seconds")
        try:
            if path.exists() and path.stat().st_size and seconds_file.exists():
                seconds = float(seconds_file.read_text())
            else:
                seconds = float(await speak(ask.text, path))
                seconds_file.write_text(f"{seconds:.3f}")
        except Exception as exc:  # noqa: BLE001 - a voice that fails never costs the video
            return {}, {}, f"The interviewer's voice was not added: the voice service did not answer ({str(exc)[:80]})."
        if seconds <= 0:
            return {}, {}, "The interviewer's voice was not added: the voice file came back empty."
        files[ask.text], lengths[ask.text] = str(path), seconds
    return files, lengths, ""


def said(holds: list[Hold], left: list[str], failed: str) -> str:
    """One plain sentence for the render's status and Jennifer."""
    parts = []
    if holds:
        rounds = [("the first round" if h.round <= 1 else f"round {h.round}") for h in holds]
        joined = rounds[0] if len(rounds) == 1 else ", ".join(rounds[:-1]) + " and " + rounds[-1]
        parts.append(f"The interviewer asks before {joined}.")
    if failed:
        parts.append(failed)
    parts.extend(left)
    return " ".join(parts)
