"""One story order, one shooting order. Only speech steps carry spoken text."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

# Each shot covers a line, except the opening gag, continuous walk and split-screen race.
SHOTS = {
    "handshake": [
        (
            None,
            "Show the reach and handshake in one wide shot. Keep the sign visible. Wait for the handshake before speaking.",
        )
    ],
    "three-tests": [
        (1, "Film the laptop and charger going into the bag."),
        (2, "Show your hand reaching for the keys."),
        (3, "Set the bag down and show what happens."),
    ],
    "show-the-kit": [
        (0, "Show the closed tote."),
        (1, "Unfold the fabric."),
        (2, "Show the phone stand and lamp."),
        (3, "Hold on the real finished photo."),
    ],
    "parallel-race": [
        (
            None,
            "Keep the camera still. On the left, search through your phone for the entire scene.",
        ),
        (
            None,
            "Same framing. On the right, scan a sample order and walk away. Stay on your side of the frame.",
        ),
    ],
    "guess-by-sound": [
        (1, "Film the grinder with its real sound."),
        (2, "Film the milk steaming. Keep the sound clear."),
        (3, "Film the cup touching the counter. Let the tap ring out."),
    ],
    "mystery-pockets": [
        (0, "Show three empty pockets."),
        (1, "Put in the marker and tape."),
        (2, "Add the printed running order."),
        (3, "Add the batteries and pull back to show the whole kit."),
    ],
    "doorway": [
        (
            None,
            "Film a steady walk from the hall into the room. Cross the doorway halfway through. Hold the full view for at least three seconds.",
        )
    ],
}

CUES = {
    "handshake": [
        "Welcome your guest after the handshake.",
        "Keep the doorway visible.",
        "Turn the camera toward the seat on the final word.",
    ],
    "three-frustrations": [
        "Ask the question directly.",
        "Tap a finger for each of the three problems.",
        "Lower your hand as you offer the fix.",
        "Show four fingers and hold.",
    ],
    "good-better-best": [
        "Leave room above your head.",
        "Point to the first spot.",
        "Point to the middle spot.",
        "Point to the last spot and hold.",
    ],
    "essential-or-optional": [
        "Set up the decision.",
        "Wait a beat before your verdict.",
        "Give viewers time to guess.",
        "Pause between the two verdicts.",
    ],
    "grade-and-defend": [
        "Tell viewers how you judge.",
        "Give the grade before the reason.",
        "Brief pause before the grade.",
        "End on your favorite.",
    ],
    "numbered-list": ["Name the total.", *(["Say each item separately, with a short pause."] * 5)],
    "guess-a-b": [
        "Invite a choice.",
        "Look to the left.",
        "Look right and pause for two seconds.",
        "Reveal your pick.",
    ],
    "input-result": ["Point left.", "Point right.", "Point left.", "Point right."],
    "parallel-plans": [
        "Stand centered.",
        "Open both palms.",
        "Keep your hands in place.",
        "Hold still after the last choice.",
    ],
    "two-solutions": [
        "Introduce the decision.",
        "Point once to each side.",
        "Use the same two positions.",
        "Look straight into the lens.",
    ],
    "deny-the-action": [
        "Start beside a parked van.",
        "Stand up as you correct the assumption.",
        "Gesture at the entrance.",
        "Ask the viewer directly.",
    ],
    "tournament": [
        "Show four fingers.",
        "Pick a winner on the left.",
        "Pick a winner on the right.",
        "Let the viewer decide.",
    ],
    "imaginary-brief": [
        "Make it clear this is a sample.",
        "Indicate the window.",
        "Indicate the shelf.",
        "Invite a real example.",
    ],
    "three-intervals": [
        "Face the camera.",
        "Raise one finger.",
        "Raise two fingers.",
        "Raise three fingers.",
    ],
    "missing-letters": [
        "Show the pastry bag.",
        "Point to the gaps.",
        "Give viewers two seconds.",
        "Reveal the pastry.",
    ],
    "two-moves": [
        "Ask the question.",
        "Count the two actions.",
        "Reset and count again.",
        "End on the benefit.",
    ],
    "escalation": [
        "Start relaxed.",
        "Glance at the chart.",
        "Look up in surprise.",
        "Pause, then go calm.",
    ],
    "starting-zero": [
        "Emphasize the constraint.",
        "Start the clock.",
        "Mark the next step.",
        "Finish on the question.",
    ],
    "five-openings": [
        "Introduce the fictional scene.",
        "Keep it quiet.",
        "Smile.",
        "Look into the camera.",
        "Hold eye contact.",
        "Pause before the last sentence.",
    ],
}


@lru_cache(maxsize=1)
def _library():
    data = json.loads(Path(__file__).with_name("story_formats.json").read_text("utf-8"))
    return {row["id"]: row for row in data}


def story(key: str, lines: list[str] | None = None) -> dict:
    item = _library()[key]
    original = item["lines"]
    if lines is None:
        lines = original.copy()
    if len(lines) != len(original):
        raise ValueError("Keep one sentence group per cue.")
    lines = [" ".join(s.split()) for s in lines]
    if not all(0 < len(line) <= 240 and all(c.isprintable() for c in line) for line in lines):
        raise ValueError("Use 1 to 240 characters per cue.")
    steps = []

    def add(kind, name, label, direction, index=None, target=None, sound=False):
        steps.append(
            dict(
                id=name,
                kind=kind,
                label=label,
                text=lines[index] if kind == "speech" else "",
                direction=direction,
                line_index=index,
                target=target,
                sound=sound,
            )
        )

    def say(i, role, direction, target=None):
        add("speech", f"line-{i + 1}", role, direction, i, target)

    expert = "DJ" if lines == original else "Expert"
    film = (
        item["film"].replace("the DJ", "the expert")
        if expert == "Expert" and key == "two-role-sale"
        else item["film"]
    )
    add("action", "setup", "Set up your shot", film)
    if key == "two-role-sale":
        say(0, "Buyer", "Face right. Raise your eyebrows.")
        say(2, "Buyer", "Stay in place and sound less certain.")
        add(
            "reaction",
            "reaction",
            "Silent reaction",
            "Look down at your outfit. Hold for one second. This reaction goes last in the edit.",
        )
        add(
            "action",
            "change",
            "Wardrobe change",
            f"Put on a jacket. Keep the camera still. Look left. You are the {expert} now.",
        )
        say(1, expert, "Ask it like a genuine question.")
        say(3, expert, "Keep a straight face and leave a beat.")
    elif key == "old-vs-new":
        for i in (0, 2):
            say(i, "Old line", "Stay on the left.")
        add("action", "move", "Switch sides", "Move to the right. Leave the camera still.")
        for i in (1, 3):
            say(i, "New line", "Look left toward your other self.")
    elif key == "three-roles":
        say(0, "Question", "Stand in the middle.")
        say(2, "DJ" if lines == original else "Middle", "Remain in the middle.")
        for i, side, role in [(1, "left", "Playlist"), (3, "right", "Host")]:
            add("action", side, "Change position", f"Move to the {side}. Keep the camera still.")
            say(i, role if lines == original else side.title(), f"Stay within the {side} third.")
    else:
        shots = SHOTS.get(key, [])
        for n, (line, cue) in enumerate(shots, 1):
            add(
                "footage",
                f"shot-{n}",
                f"Shot {n} of {len(shots)}",
                cue,
                line,
                sound=key == "guess-by-sound",
            )
        if shots:
            add(
                "action",
                "return",
                "Back to the camera",
                "Now read the lines, one at a time. The edit places your shots automatically.",
            )
        for i in range(len(lines)):
            target = ("Good", "Better", "Best")[i - 1] if key == "good-better-best" and i else None
            note = (
                CUES[key][i] if key in CUES else "Read the line naturally. Leave a beat at the end."
            )
            say(
                i,
                "Narration" if shots and key != "handshake" else f"Line {i + 1} of {len(lines)}",
                note,
                target,
            )
    return {**item, "original_lines": original.copy(), "lines": lines, "steps": steps}


def formats() -> list[dict]:
    return [story(key) for key in _library()]
