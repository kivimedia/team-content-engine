"""The visual hooks proved on the owner's own takes (T-25210, 25 and 26 Nov 2026: the first ten; T-26347,
28 Nov 2026: window grows, from a reel he sent; 29 Nov 2026: outline title behind you, from another reel).

A hook is in this list only after its proof clip rendered from one of his recorded
takes and passed a frame check (timing, safe area, contrast). The ones still waiting
for that proof are in WAITING (T-26347, 28 Nov 2026: six from the first round plus
four from a reel he sent): the Hooks page lists them so he knows what take each
needs, and none can be picked for a video until it moves up into HOOKS.

`fits` is the plain rule TCE uses to put a picked hook on one of the week's
videos: words in the topic that make this opening the natural one. A hook with no
rule fits any opening line. The match always says why in one line, and he can move
it to another video.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

PREVIEW_DIR = Path(__file__).resolve().parent / "previews"


@dataclass(frozen=True)
class Hook:
    id: str
    name: str
    what: str
    record: str
    fits: tuple[str, ...] = field(default_factory=tuple)
    fit_reason: str = ""
    # Before he presses record (T-25711): where to stand, hands and body, when to move.
    coach: tuple[str, ...] = field(default_factory=tuple)
    # What the first spoken line must give this hook, for the script writer (T-25711).
    script_need: str = ""
    # A waiting hook only (T-26347): what its proof clip still needs, in his words.
    waiting_for: str = ""
    # Inputs the creator explicitly supplies from their footage or permitted assets.
    requires: tuple[str, ...] = field(default_factory=tuple)

    @property
    def preview(self) -> Path:
        return PREVIEW_DIR / f"{self.id}.mp4"


HOOKS: tuple[Hook, ...] = (
    Hook(
        "word-behind",
        "Word behind you",
        "A big word sits in the frame and you end up in front of it, so the word is behind your head.",
        "Hold the camera a little further away so there is room above your head. Say the key word clearly.",
        coach=(
            "Stand two steps back, centered, with room above your head.",
            "Hands low and still, so nothing crosses the word.",
            "Say the key word clearly and stay in your spot for the first two seconds.",
        ),
        script_need="one short, strong key word in the first line that can sit big behind his head",
    ),
    Hook(
        "punch-in",
        "Punch-in zoom on the key word",
        "The picture snaps in close on the one word that matters, then back out.",
        "Say the hook line straight to the lens, as written; the edit zooms in on the key word.",
        coach=(
            "Stand at arm's length, eyes on the lens.",
            "Keep your hands below your chin so the close frame stays clean.",
            "Say the key word clearly, as written; the edit zooms in on it.",
        ),
        script_need="one key word in the first line worth zooming in on",
    ),
    Hook(
        "word-by-word",
        "Headline word by word",
        "Your opening line appears one word at a time, in time with your voice.",
        "Leave room above your head and say the line clearly, in one breath.",
        coach=(
            "Stand at arm's length with a little room above your head.",
            "Hands relaxed and low; the words appear over that space.",
            "Say the line clearly in one breath, no pause in the middle.",
        ),
        script_need="a first line short enough to read word by word, under twelve words",
    ),
    Hook(
        "whip-in",
        "Whip into the first line",
        "A fast blurred slide with a whoosh lands you on your first word.",
        "Start talking the moment you press record, no pause.",
        coach=(
            "Be in your spot and framed before you press record.",
            "Hands ready, no reaching for the phone after you press.",
            "Start talking the moment you press record, no pause.",
        ),
        script_need="a first word that is already the point, with no warm-up words before it",
    ),
    Hook(
        "freeze-stamp",
        "Freeze frame with a stamp",
        "The picture freezes on the key word, a short label stamps on, then it plays on.",
        "Say the key word clearly, as written; the edit freezes on it and stamps the label.",
        fits=(r"\bmistakes?\b", r"\bwrong\b", r"\bstop\b", r"\bnever\b", r"\bdon'?t\b", r"\bmyths?\b",
              r"\bnot\b", r"\bfail", r"\btrap"),
        fit_reason="it calls something out, and the stamp names it",
        coach=(
            "Stand at arm's length, face well lit.",
            "Say the key word clearly, as written.",
            "Carry straight on; the edit freezes the picture on the word.",
        ),
        script_need="an early word that names the mistake or the wrong belief, short enough for a two or three word stamp",
    ),
    Hook(
        "split-screen",
        "Split screen: before and after",
        "Two moments side by side, the before and the after, then the after takes the screen.",
        "Read the opening as written: the Before line, then the After line. TCE puts the two side by side.",
        fits=(r"\bbefore\b", r"\bafter\b", r"\bused to\b", r"\binstead\b", r"\bvs\.?\b", r"\bversus\b",
              r"\bagain\b", r"\bfrom .{1,40} to\b"),
        fit_reason="it has a before and an after to put side by side",
        coach=(
            "Stay in the same spot and framing for the whole take.",
            "Read the Before line, then the After line, word for word.",
            "Carry straight on with the script; TCE puts the two side by side.",
        ),
        script_need="two spoken lines word for word: “Before: ” and the problem, “After: ” and the result",
    ),
    Hook(
        "big-number",
        "Big number",
        "Your number fills the screen on the word, with a ding, then you are back.",
        "Say your number out loud and clearly. TCE takes it from your script, and you can change it.",
        fits=(r"\d[\d,.]*(?:\s?%|\s?percent)?", r"\b(two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million|percent)\b"),
        fit_reason="it has a number to put on the screen",
        # 1-Dec (QC call): "If 80 is the number, what if the number is 7 million? What does it
        # have to do with my hands?" No finger counting here: the number comes from the script
        # (hook_number.py), he can type another, and the edit puts it on the screen.
        coach=(
            "Say the number and its unit clearly in your opening line.",
            "TCE puts the figure on screen when you say it.",
        ),
        script_need="a specific number said out loud in the first line, taken from the evidence, never invented",
    ),
    Hook(
        "bw-to-color",
        "Black and white to color",
        "The opening is black and white and snaps to color on the key word.",
        "Nothing special: say the key word clearly.",
        coach=(
            "Stand at arm's length in good light; color shows best in daylight.",
            "Hands relaxed.",
            "Say the key word clearly; the color comes on with it.",
        ),
        script_need="one key word in the first line where the picture can snap to color",
    ),
    Hook(
        "proof-pop",
        "Proof pops in under you",
        "Your own screenshot or result pops up on the claim, and your picture lifts to make room.",
        "Attach the picture that proves it to the take, and say the claim it proves.",
        fits=(r"\bproof\b", r"\bprove", r"\bresults?\b", r"\bscreenshots?\b", r"\bdone\b", r"\bbuilt\b",
              r"\bshipped\b", r"\bworks?\b", r"\bdemo\b"),
        fit_reason="it makes a claim a picture of yours can prove",
        coach=(
            "Stand a little higher in the frame; the picture pops in under you.",
            "Say the claim as written; the proof pops in under you on it.",
            "Attach the picture that proves it to the take, and say the claim it proves.",
        ),
        script_need="a claim in the first lines that one of his own screenshots or results can prove",
    ),
    Hook(
        "background-jump",
        "Background jump",
        "You stay where you are and the room behind you changes on the key word.",
        "Stay in one spot for the first two seconds; a plain background helps.",
        fits=(r"\btravel", r"\bplaces?\b", r"\brooms?\b", r"\bstage\b", r"\boffice\b", r"\bworld\b",
              r"\bmove\b", r"\bstudio\b", r"\bhome\b"),
        fit_reason="it takes you somewhere, and the room can change with it",
        coach=(
            "Stand in front of a plain wall or background.",
            "Keep hands close to your body so the edge around you stays clean.",
            "Stay still in one spot for the first two seconds.",
        ),
        script_need="a place, or a change of place, named in the first line",
    ),
    Hook(
        "window-grow",
        "Window grows to full screen",
        "You start in a small rounded window on black under a two-line title, the window grows a step on each word and fills the screen as the title leaves.",
        "Nothing special: say your first line straight to the lens, with a beat on each word.",
        coach=(
            "Stand at arm's length, centered, so your head sits in the middle of the frame.",
            "Hands relaxed and low.",
            "Say your first line straight to the lens, with a beat on each word; the window grows on every one.",
        ),
        script_need="a first line of six to ten words said with a beat on each, and a two-line title of a few words each for above the window",
    ),
    Hook(
        "outline-behind-title",
        "Outline title behind you",
        "A big two-word title sits mid-frame just under your chin, yellow behind you with a pink outline copy on top, so it still reads where your chin covers it; small captions follow your words.",
        "Nothing special: say your first line straight to the lens, your chin a little above the middle of the frame.",
        coach=(
            "Stand at arm's length, centered, your chin a little above the middle of the frame.",
            "Hands low and still; the title sits just under your chin.",
            "Say your first line straight to the lens; the small captions follow each word.",
        ),
        script_need="a two-word title of short words for behind his head, and a first line of eight to twelve words for the small captions",
    ),
)

NEW_OPENINGS = (
    Hook("comment-answer", "Answer a viewer comment", "An approved viewer question appears over your immediate answer.",
         "Choose the question you have permission to show. Start with your answer.",
         coach=("Remove the viewer's name unless you have permission.", "Look at the lens and answer on your first breath."),
         script_need="a direct answer to the creator's supplied question", requires=("comment",)),
    Hook("payoff-rewind", "Show the payoff, then rewind", "Your real finished result opens the video before a rewind to the first step.",
         "Film the finished result and mark where it starts in this cut.",
         coach=("Hold the finished result steady for a second.", "Record the steps that actually made it."),
         script_need="name the result and the process that produced it", requires=("result_s",)),
    Hook("blind-ab", "Blind A/B reveal", "Two moments from your test appear together with A and B labels before the reveal.",
         "Film both options and choose each moment and the winning label.",
         coach=("Keep lighting and framing similar for each option.", "Say how you chose the result."),
         script_need="two distinct real options and an evidence-backed reveal", requires=("a_s", "b_s", "winner")),
    Hook("mistake-replay", "Replay the mistake", "The marked mistake plays, freezes and replays before the correction.",
         "Mark the mistake and the correction in your take.",
         coach=("Leave a beat after the mistake.", "Repeat the same action the corrected way."),
         script_need="name the mistake and the concrete correction", requires=("mistake_s", "correction_s")),
    Hook("hands-sound-first", "Hands and sound first", "A close crop on the hands opens with the original action sound.",
         "Begin with a clearly audible action in the frame, then explain it.",
         coach=("Frame your hands and the object before pressing record.", "Make the sound on camera before your first spoken line."),
         script_need="name the one action from the script to film, then explain it in the next spoken line",
         requires=("action_s", "original_action_audio")),
    Hook("beat-the-clock", "Beat the clock", "A countdown starts over the actual challenge and the result is revealed on time.",
         "Record the timed challenge continuously and mark its start and finish.",
         coach=("Keep the task and timer in view.", "Let the actual result play through."),
         script_need="an honest time limit and the result of the measured challenge", requires=("challenge_start_s", "challenge_end_s")),
)
HOOKS += NEW_OPENINGS
BY_ID: dict[str, Hook] = {h.id: h for h in HOOKS}

# Established hooks with a required input beyond an ordinary spoken take.
PREREQUISITES = {
    "proof-pop": ("proof_picture",), "background-jump": ("background_picture",),
    "split-screen": ("before_s", "after_s"),
    **{h.id: h.requires for h in NEW_OPENINGS},
}

# Not proved yet (T-26347). Never in BY_ID: a waiting hook cannot be picked, starred
# or put on a video. When its proof clip passes the frame check, move it up into HOOKS
# with its preview and, where it has one, its fit rule.
_TAKE = "A fresh take from you: "
WAITING: tuple[Hook, ...] = (
    Hook(
        "hand-title",
        "Hand to the lens with a title",
        "You push your open hand at the lens, a bold title lands on your palm as it fills the screen, then your hand drops and you talk.",
        "Push one open palm slowly at the lens until it fills the frame, then drop it and start talking.",
        coach=(
            "Stand at arm's length with the phone on a stand, so it does not move.",
            "Push one open palm straight at the lens until it fills the frame, then pull it away.",
            "Start your first line the moment your hand drops.",
        ),
        script_need="a bold title of three to five words for the palm, and a first line that follows straight from it",
        waiting_for=_TAKE + "your hand pushed at the lens. The same take can also prove the hand cover.",
    ),
    Hook(
        "color-wipe",
        "Colored wipe between shots",
        "A band in your hook color sweeps across the screen and reveals the next shot.",
        "Nothing special: say your first point, pause for a beat, then say the next one.",
        coach=(
            "Stand at arm's length and keep the same spot for the whole take.",
            "Hands relaxed.",
            "Leave a short pause after your first point; the wipe runs in that pause.",
        ),
        script_need="a first line in two parts, with a natural pause between them where the wipe can run",
        waiting_for="A proof clip only: it can be made from one of your existing takes.",
    ),
    Hook(
        "object-mic",
        "Talking into an object as a mic",
        "You open by talking into something unexpected held like a microphone, a banana or a stapler, then put it down and carry on.",
        "Hold an everyday object like a microphone close to your mouth for the first line.",
        coach=(
            "Stand at arm's length with the object in one hand at chin height.",
            "Talk into it like a microphone for the first line, eyes on the lens.",
            "Put it down on the next line and carry on talking.",
        ),
        script_need="a first line that sounds like an announcement, said into the object",
        waiting_for=_TAKE + "you talking into an object as if it were a microphone.",
    ),
    Hook(
        "title-drop",
        "Title swipes down",
        "Your title slides down from the top of the screen and settles above your head as you start.",
        "Leave room above your head and start with the line the title says.",
        coach=(
            "Stand at arm's length with room above your head.",
            "Hands low, so nothing crosses the title.",
            "Say the title line first, clearly.",
        ),
        script_need="a title of under six words at the very start that can drop in from the top",
        waiting_for="A proof clip only: it can be made from one of your existing takes.",
    ),
    Hook(
        "speed-ramp",
        "Speed ramp walk-in",
        "You walk in fast toward the camera, the picture slows right as you start to talk.",
        "Start a few steps back and walk toward the lens, stopping in your spot on the first word.",
        coach=(
            "Start four or five steps back from your spot.",
            "Walk toward the lens with your arms natural.",
            "Stop in your spot and start talking on the first word.",
        ),
        script_need="a first word that lands the moment he stops walking, with no warm-up",
        waiting_for=_TAKE + "you walking in toward the camera.",
    ),
    Hook(
        "beside-yourself",
        "You beside yourself",
        "A second copy of you appears beside you and reacts to what you say.",
        "Record the reaction as a second short take in the same spot.",
        coach=(
            "Phone on a stand; it must not move between the two takes.",
            "Take one: say your line standing on the left of the frame.",
            "Take two: stand on the right and react to the line.",
        ),
        script_need="a first line worth reacting to, a claim or a question",
        waiting_for=_TAKE + "two short takes in the same spot, the line and the reaction.",
    ),
    Hook(
        "out-of-frame",
        "Stepping out of a frame",
        "You appear inside a picture frame and lean out over its border.",
        "Lean toward the camera on the first word.",
        coach=(
            "Stand at arm's length, centered.",
            "Hands low to start.",
            "Lean toward the lens on the first word.",
        ),
        script_need="a first word strong enough to lean in on",
        waiting_for=_TAKE + "you leaning in toward the lens on the first word.",
    ),
    Hook(
        "throw-catch",
        "Throw to the camera, catch in the next scene",
        "You toss something at the lens, it covers the screen, and the next shot opens with it landing.",
        "Throw an object straight at the lens so it fills the frame; in the next take start with it in your hand.",
        coach=(
            "Phone on a stand, and something soft to throw.",
            "Take one: throw it straight at the lens so it fills the frame.",
            "Take two: start with it in your hand and say your first line.",
        ),
        script_need="a first line that follows a change, a new place or a new idea",
        waiting_for=_TAKE + "two takes, the throw and the catch.",
    ),
    Hook(
        "hand-cover",
        "Hand cover transition",
        "Your palm covers the lens and uncovers into a new place or outfit.",
        "Cover the lens fully with your palm at the end of take one, start take two covered.",
        coach=(
            "Phone on a stand at the same height for both takes.",
            "End take one by covering the lens fully with your palm.",
            "Start take two with the lens covered, then pull your hand away and talk.",
        ),
        script_need="a first line that follows a change, a new place or a new look",
        waiting_for=_TAKE + "two takes, ending and starting with your palm on the lens.",
    ),
    Hook(
        "beat-high-five",
        "High five on the beat, with music",
        "A trending sound plays and you high five or clap right on its beat to open.",
        "Play the sound while recording and hit the gesture on the beat.",
        coach=(
            "Stand at arm's length with the sound playing out loud.",
            "Hands ready at chest height.",
            "High five or clap right on the beat, then start talking.",
        ),
        script_need="a first line short enough to land right after the beat",
        waiting_for=_TAKE + "you clapping or high fiving on the beat of a sound.",
    ),
)


# T-28622 (11-Dec-2026). Ziv rejected "do something with your hand so you know which
# is before and which is after": he points at a hook, TCE does the homework. Every
# opening is the exact words he says; the edit does the visual part.
SPOKEN_ONLY = (
    "Write only the exact words he says out loud. Never a gesture, a stage direction or an "
    "instruction for him to work out: whatever the hook needs (a before and an after, a number, "
    "a key word) is in the spoken words themselves. If this script has nothing real for the hook, "
    "build it from the script's own facts, never invent one."
)
SPLIT_EXAMPLE = (
    "The shape only, never its facts: “Before: seven sections and three questions, just to "
    "approve one post. After: the caption, the photos, a time, and one word. Approve.”"
)

# A direction in place of words: anything in brackets or stars, or a body cue. Spoken
# phrases that only sound like one ("hold up", "this points to") are left alone.
_STAGE = re.compile(
    r"[\[(*][^\])*]{1,80}[\])*]"
    r"|\b(?:gestures?|stage directions?|use your hands?|raise (?:your|one|a) hand|point down"
    r"|(?:point|nod|wave|gesture|look)(?:s|ing)? (?:at|to|toward|into) the (?:camera|lens|screen))\b",
    re.I,
)
# A label opening a spoken line: "Before: ..." in any language ("Avant : ...").
_LABEL = re.compile(r"(?:^|(?<=[.!?\u2026]))\s*([^\s:.!?,]{2,20})\s?:\s+")


def before_after(text: str) -> tuple[str, str] | None:
    """The Before line and the After line of a split-screen opening, or None.

    Two labelled spoken lines with different labels, the first label opening the
    text: "Before: seven sections. After: one word." Any language's labels count."""
    line = (text or "").strip()
    found = list(_LABEL.finditer(line))
    if len(found) < 2 or found[0].start() != 0:
        return None
    first, second = found[0], found[1]
    before = line[first.end():second.start()].strip()
    after = line[second.end():(found[2].start() if len(found) > 2 else len(line))].strip()
    if first.group(1).casefold() == second.group(1).casefold() or not before or not after:
        return None
    return before, after


def words_problem(hook: Hook, text: str) -> str | None:
    """Why an opening written for `hook` is not ready to read out, or None.

    Every hook: no gesture or stage direction in the words. Split screen: the
    opening is a Before line then an After line, said word for word."""
    line = (text or "").strip()
    stage = _STAGE.search(line)
    if stage:
        return (f"The opening for {hook.name} came back with a direction in it (“{stage.group(0)}”) "
                "instead of only the words to say, so the script kept its opening.")
    if hook.id == "split-screen" and before_after(line) is None:
        others = ", ".join(m["name"] for m in menu(line, current=hook.id))
        return ("This script has no real before and after to say, so the script kept its opening. "
                + (f"Hooks that fit it: {others}." if others else "Choose another hook."))
    return None


def matches(hook: Hook, text: str) -> str | None:
    """The first words in `text` that make this hook fit, or None."""
    low = (text or "").lower()
    for pattern in hook.fits:
        found = re.search(pattern, low)
        if found:
            return found.group(0).strip()
    return None


def menu(text: str, current: str | None = None, limit: int = 3) -> list[dict[str, str]]:
    """A short menu of other hooks for one video (1-Dec QC call): "like a fancy
    restaurant: point at a dish, send it back, get another".

    Hooks whose rule fits words in `text` come first, each with why; then hooks that
    fit any opening. Hooks that need a picture, a marked moment or a viewer comment
    are left out, so every dish on the menu is one tap."""
    fitted: list[dict[str, str]] = []
    open_any: list[dict[str, str]] = []
    for hook in HOOKS:
        if hook.id == current or PREREQUISITES.get(hook.id):
            continue
        item = {"id": hook.id, "name": hook.name, "what": hook.what}
        if hook.fits:
            word = matches(hook, text)
            if word:
                reason = hook.fit_reason or "it fits this script"
                fitted.append({**item, "why": f"{reason[:1].upper()}{reason[1:]} (“{word}”)."})
        else:
            open_any.append({**item, "why": "It fits any opening."})
    return (fitted + open_any)[:limit]
