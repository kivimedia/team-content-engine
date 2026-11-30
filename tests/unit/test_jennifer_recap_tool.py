"""T-22610: on "that's all" Jennifer reads his notes with tce_video_notes, never tce_video_moment.

On the 30-Nov test call (20261130T164333Z, video screen on Sonnet 5.5) she called tce_video_moment on
"that's all" and spoke no recap: her brief named no tool for the recap, and tce_video_moment says
START HERE. The last passing call (29-Nov 08:43Z, on Opus) read tce_video_notes and recapped.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEAT = json.loads((ROOT / "deploy" / "voice-seat" / "tce.json").read_text(encoding="utf-8"))
TOOLS = (ROOT / "mcp-server" / "tools" / "video.mjs").read_text(encoding="utf-8")


def _description(name):
    m = re.search(r"server\.tool\(\s*'" + name + r"',\s*((?:'(?:[^'\\]|\\.)*'\s*\+?\s*)+),", TOOLS)
    assert m, name
    return "".join(re.findall(r"'((?:[^'\\]|\\.)*)'", m.group(1))).replace("\\'", "'")


def test_the_recap_sentence_names_the_notes_tool():
    video = SEAT["contexts"]["video"]
    recap = video[video.index("When he says that's all"):]
    recap = recap[: recap.index("ask once whether to make it")]
    assert "tce_video_notes" in recap
    assert "never tce_video_moment" in recap


def test_the_moment_tool_turns_the_recap_away():
    d = _description("tce_video_moment")
    assert "Never for that's all, I'm done or what have you got" in d
    assert "tce_video_notes" in d.split("Never for that's all")[1]


def test_the_notes_tool_says_it_is_the_recap():
    assert "Read it for the recap when he says that's all" in _description("tce_video_notes")


def test_no_dashes_in_what_she_reads():
    for text in (SEAT["contexts"]["video"], _description("tce_video_moment"), _description("tce_video_notes")):
        assert "—" not in text and "–" not in text and "--" not in text
