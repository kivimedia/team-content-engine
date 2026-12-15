"""Named spoken hooks: the words of an opening, not its picture (T-26443).

A visual hook (tce.hooks.catalog.HOOKS) is what the viewer SEES in the first
seconds. A spoken hook is the shape of the first thing he SAYS. The script writer
gets these by name, so an opening can be written in one of them and say which.

The rule in voice.HOOK_RULE still holds for every opening: plain, no question, no
tease, never withholding the subject. A named spoken hook is an allowed shape for
ONE of the openings, not a replacement for the rule, and it must name the solution
plainly: when the line ends on "this", the very next phrase says what it is.

First one, from a reel Ziv picked on 29-Nov-2026
(https://www.facebook.com/share/r/1E716eXBGU/): outcome, three pains back to
back, then the solution. In the reel: "If you want a dog who will quietly sit and
wait like this, instead of jumping up, getting distracted or demand barking, you
are going to love this behavior."
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Part:
    id: str
    label: str
    does: str


@dataclass(frozen=True)
class SpokenHook:
    id: str
    name: str
    template: str
    parts: tuple[Part, ...]
    example: str  # for his audience: an event business owner
    source_example: str  # the line from the reel it was taken from
    source: str
    rationale_prefix: str  # how an opening written in it says so

    def prompt_entry(self) -> str:
        steps = "; ".join(f"{p.label}: {p.does}" for p in self.parts)
        return (
            f'"{self.name}". Template: {self.template} Parts, in this order: {steps}. '
            f'Example for an event business owner: "{self.example}"'
        )


OUTCOME_PAIN = SpokenHook(
    id="outcome-three-pains",
    name="Outcome and three pains",
    template=(
        "If you want [the outcome they want], instead of [pain one], [pain two] or "
        "[pain three], you are going to love [the solution, named]."
    ),
    parts=(
        Part("outcome", "Outcome", "the result the viewer wants, in their words, said first"),
        Part(
            "pains",
            "Three pains",
            "three short, concrete things going wrong for them today, back to back in one breath",
        ),
        Part(
            "solution",
            "The solution",
            "the thing the video teaches; if the line ends on 'this', the next phrase names it",
        ),
    ),
    example=(
        "If you want a party where every kid stays busy - instead of chaos at the cake, "
        "bored older kids, or parents checking the clock - you will love this"
    ),
    source_example=(
        "If you want a dog who will quietly sit and wait like this, instead of jumping up, "
        "getting distracted or demand barking, you are going to love this behavior"
    ),
    source="https://www.facebook.com/share/r/1E716eXBGU/",
    rationale_prefix="Outcome and three pains: ",
)

def _shape(id: str, name: str, template: str, steps: tuple[Part, ...], example: str) -> SpokenHook:
    return SpokenHook(id, name, template, steps, example, "", "", name + ": ")


RESULT_MECHANISM = _shape(
    "result-mechanism", "Result and mechanism", "[Real result] happened because [specific action].",
    (Part("result", "Result", "state the verified outcome"), Part("mechanism", "Mechanism", "name the action that produced it")),
    "The line cleared when we opened the second check-in desk.")
MISTAKE_CORRECTION = _shape(
    "mistake-correction", "Mistake and correction", "[Specific mistake] causes [visible issue]. [Specific correction].",
    (Part("mistake", "Mistake", "show the issue"), Part("correction", "Correction", "give the action that fixes it")),
    "Putting the speaker behind the microphone creates feedback. Move it in front.")
DIRECT_ANSWER = _shape(
    "direct-answer", "Direct answer", "[Answer the viewer's exact question]. [Concrete evidence or demonstration].",
    (Part("answer", "Answer", "state the answer immediately"), Part("proof", "Proof", "show the real reason")),
    "Use a weighted base outdoors. Watch the unweighted stand move in this breeze.")

SPOKEN_HOOKS: tuple[SpokenHook, ...] = (OUTCOME_PAIN, RESULT_MECHANISM, MISTAKE_CORRECTION, DIRECT_ANSWER)
BY_ID: dict[str, SpokenHook] = {h.id: h for h in SPOKEN_HOOKS}


# The scene goes first since 15-Dec-2026. Instagram's own numbers for his 33 videos:
# openings that were a flat correction ("Your X is not...") lost about 74 of 100 viewers
# in 3 seconds, the ones that began with something that happened about 64. The first
# opening is the one a script gets by default, so the order decides what he says.
STYLES = ("Story", "Curiosity", "Authority")

# The order is a generation contract, never inferred for a saved or imported script.
STYLE_RULE = """
For a new trio, write three genuinely different ways into the same lesson in this order.
1. Story. Start inside one moment: somebody asked something, something broke, a decision
   had to be made. Name the subject and the problem in that same sentence, in calm, plain
   words. Claim personal experience, elapsed time or results only with direct evidence.
   Otherwise use a clearly hypothetical scene (Suppose...) or a conditional restart
   (If I were starting over...). Never invent a client or pass a scenario off as fact.
2. Curiosity. State a specific unexpected fact, an early warning sign, or the check
   to make before investing. Name the subject and the finding in the first breath.
3. Authority. A direct correction or disputed belief. Say what is true before what is
   false, and talk about the work, not the viewer: avoid opening with "Your X is not",
   "You are doing it wrong" or any line that scolds.
The calm version wins: a colleague noticing a problem, never an announcer. Keep all three
grounded in the supplied material. No questions, hype, vague promises,
secrets or withheld subjects. Each must set up the actual payoff. Do not speak the
style names. A locked creator line always takes precedence over the first style.
"""

_TEASE = re.compile(
    r"^(?:pov\b|stop scrolling\b|here(?: is|['’]s) why\b|the (?:secret|truth)\b|"
    r"you (?:won['’]t|will never) believe\b|this (?:one (?:thing|trick|hack)|changes everything)\b)",
    re.I,
)
# Loud words that are never his, anywhere in an opening (15-Dec-2026).
_LOUD = re.compile(
    r"\b(?:game[ -]chang(?:er|ing)|cheat codes?|blow(?:s|n)? (?:your|my) mind|mind[ -]blowing|"
    r"sky[ -]?rocket\w*|insane(?:ly)?|secret (?:sauce|weapon)|(?:hidden|ultimate) (?:gem|hack|trick)|"
    r"crush(?:ing)? it|10x|explode your|dominate)\b",
    re.I,
)


def assign_styles(options: list[dict]) -> None:
    """Tag only freshly requested roles. A pinned line remains the creator's own."""
    seen = set()
    for style, option in zip(STYLES, options, strict=True):
        line = str(option.get("text") or "").strip()
        words = tuple(re.findall(r"\w+", line.casefold()))
        if not words or words in seen:
            raise ValueError("Write three distinct opening lines.")
        seen.add(words)
        if option.get("written_by") == "owner":
            continue
        if "?" in line or _TEASE.match(line):
            raise ValueError(f"State the subject directly in the {style} opening.")
        if _LOUD.search(line):
            raise ValueError(f"Say it calmly in the {style} opening, without hype words.")
        option["opening_style"] = style


def prompt_rule() -> str:
    """The lines the script writer gets, appended under the hook rule."""
    entries = "\n".join(f"  * {h.prompt_entry()}" for h in SPOKEN_HOOKS)
    return (
        "\n- Named spoken hooks: AT MOST ONE opening may use one of these shapes instead of a "
        "flat statement, when evidence supports every part of that shape "
        "in it, and never the first (selected) opening: he picks it when he wants it. Use the viewer's own outcome and pains from the idea, never invented ones, "
        "and if the line ends on \"this\", the very next script phrase names the solution. "
        "Start that opening's rationale with the hook's name and a colon, like \"" + OUTCOME_PAIN.rationale_prefix.strip() + "\".\n"
        + entries
    )


CRITIC_RULE = (
    "\n\nAn opening whose rationale starts with the name of a named spoken hook ("
    + ", ".join(h.name for h in SPOKEN_HOOKS)
    + ") is a shape he chose on purpose: judge it using its named parts, with "
    "concrete evidence for each part, and do "
    "not mark the script down for it."
)


def named_in(rationale: str | None) -> SpokenHook | None:
    """The spoken hook an opening says it uses, from its rationale, or None."""
    text = (rationale or "").strip().lower()
    for hook in SPOKEN_HOOKS:
        if text.startswith(hook.rationale_prefix.strip().lower()):
            return hook
    return None
