"""Style examples: reels he sent for Jennifer to edit like (8-Dec-2026, T-28115).

On 3 and 4 Dec he sent three Facebook reels "for Jennifer" (the news scout queued them as
news items f445ef63, f37bc99d and 0681c891). On 8 Dec he chose "make Jennifer learn it":
Jennifer studies the three reels and edits his next videos in their style.

What she learned was read off the reels themselves (frames, cuts and sound, 8 Dec), and each
lesson is written in the moments her Creatorz edit can already make (pairs, full-screen cards,
strikes, sounds). What the reels do that her edit cannot make yet is kept as its own list, so
nothing he sent is silently dropped. The rules page shows both, with a link to each reel.

They are his own, so they are listed by workspace: another workspace's videos never get them.
They shape the text, cards and sounds of a video edited in the Creatorz style; a Pill video
keeps its plain captions. A video whose moments were already written keeps them; the style
reaches the moments written from now on.

Pure: data, the prompt block and the page rows. No database, no network.
"""

from __future__ import annotations

import uuid
from typing import Any

VERSION = "style-examples-1"

# Ziv's own workspace (the one the three reels were sent to).
ZIV = "3e8c3f9c-0213-57cd-ab30-173d5700090f"

_EXAMPLES: dict[str, list[dict[str, Any]]] = {
    ZIV: [
        {
            "id": "reel-sound-names",
            "title": "Sound effects, each one named on screen",
            "url": "https://www.facebook.com/share/r/18UJkTNFAJ/",
            "sent": "2026-12-03",
            "seen": "16 seconds, one talking-head shot with no cuts. Every point he makes gets its own sound, "
            "and the caption under it is two lines: a few small handwritten words, then the word that "
            "matters, big, bold and glowing yellow.",
            "lessons": [
                "Use the small-then-big pair often: a few handwritten words lead in and the one word that "
                "matters lands big, in the accent color.",
                "Keep it moving: a new moment about every 2 seconds, not every 3 or 4.",
                "Every pop carries a sound, so the ear gets a beat as often as the eye.",
            ],
            "not_yet": [
                "A card naming the sound that plays, with its waveform.",
                "Meme sounds (a vine boom, a bass impact, right and wrong buzzers): her edit has whoosh, tick, "
                "ding, flash and riser.",
                "A fixed yellow: her edit takes one accent color from the footage.",
            ],
        },
        {
            "id": "reel-sound-per-moment",
            "title": "A sound for every kind of moment",
            "url": "https://www.facebook.com/share/r/1E8Uc45djA/",
            "sent": "2026-12-03",
            "seen": "13 seconds, one talking-head shot with no cuts. It opens on a two-line header (yellow line, "
            "white line) and matches each kind of moment to its own sound: an impact on the hook, a flash "
            "on a turn, a riser into a reveal, a ding on the closing ask.",
            "lessons": [
                "Open on a two-line pair in the first second, before he finishes his first sentence.",
                "Match the sound to the moment: a flash before a turn in the story, a riser that builds into "
                "a reveal, a ding when he asks for the follow or the comment.",
            ],
            "not_yet": [
                "Typing sounds under captions that type on, and a mouth pop on each word that pops.",
                "A follow card at the very end.",
            ],
        },
        {
            "id": "reel-cards-over-face",
            "title": "Cards carry the story, his face opens and closes it",
            "url": "https://www.facebook.com/share/r/1A2xfQ5FR2/",
            "sent": "2026-12-04",
            "seen": "45 seconds, the picture changes about every 3 seconds (15 changes). He is on camera only "
            "at the start and the end; in between, full-screen white cards on a warm blurred background "
            "show what he is saying: a list that fills in one item at a time, a big number, the old idea "
            "struck through, then the new one. It ends on him asking viewers to comment one word.",
            "lessons": [
                "Give the eye a rest from the face with full-screen cards: a checklist that ticks as he names "
                "each item, and one big number for the number that matters.",
                "Strike through the old or wrong idea with a red line just before he gives the new one.",
                "End on the ask as a pair: a small handwritten lead-in and the one word he wants commented, big.",
                "When he added pictures, cut to each one full screen on the word where he talks about it.",
            ],
            "not_yet": [
                "A split opening: a screenshot above, his face below in a rounded frame.",
                "A highlighter sweeping across a phrase on a screenshot.",
                "A number counting up on screen (1 hour to 8 hours).",
            ],
        },
    ],
}


def for_workspace(ws: uuid.UUID | str | None) -> list[dict[str, Any]]:
    """The style examples this workspace's videos follow, oldest first. Empty for any other."""
    return [dict(e) for e in _EXAMPLES.get(str(ws or "").lower(), [])]


# The engine moments each lesson leans on, said once in the block so the writer knows how.
_HOW = (
    "How to do these with what you have: a pair is the small-then-big caption; card_list and card_stat "
    "are the full-screen cards; strike draws the red line; any moment can carry \"sound\" (whoosh, tick, "
    "ding, flash or riser); {\"type\": \"riser\", \"into\": <cue>} builds into a reveal; a flash moment "
    "marks a turn. The pace in these examples replaces the 3 to 4 seconds above: a moment about every "
    "2 seconds. Every other rule above still holds, the caps included."
)


def directive(ws: uuid.UUID | str | None) -> str:
    """The block added to the moments prompt for this workspace, or "" when it has no examples."""
    examples = for_workspace(ws)
    if not examples:
        return ""
    lines = [
        "",
        "",
        f"HIS STYLE EXAMPLES ({len(examples)} reels he chose for you to edit like). Lean this video toward them:",
    ]
    for n, e in enumerate(examples, 1):
        lines.append(f"Reel {n} ({e['title']}):")
        lines.extend(f"- {lesson}" for lesson in e["lessons"])
    lines.append(_HOW)
    return "\n".join(lines)


def for_page(ws: uuid.UUID | str | None) -> list[dict[str, Any]]:
    """The rules page rows: what each reel is, a link to it, what she takes from it and what
    her edit cannot do yet."""
    return [
        {
            "id": e["id"],
            "title": e["title"],
            "url": e["url"],
            "sent": e["sent"],
            "seen": e["seen"],
            "lessons": list(e["lessons"]),
            "not_yet": list(e["not_yet"]),
        }
        for e in for_workspace(ws)
    ]
