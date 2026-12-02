"""The number on a number hook comes from the script, and he can change it (1-Dec QC call).

Ziv on the old Big number recipe ("Hold up the number with your fingers if it is
small, otherwise hands low"): "If 80 is the number, what if the number is 7 million?
What does it have to do with my hands?" The number is the system's job, not his
fingers': TCE reads it from the script ("we recommend the number is X, it's in the
script, would you like to change it?"), he can type another, and when the script
has no number that fits, it says so and offers to rewrite the opening around a real
number or to switch to another hook.

Pure functions, so the recording queue, the hooks API and the tests share them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

_SMALL = dict(
    zip(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),
        range(20),
    )
)
_TENS = dict(
    zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10))
)

# The hooks whose opening shows a number on screen.
NUMBER_HOOKS = frozenset({"big-number"})
# The opening plus the first lines: where the edit looks for the spoken number.
OPENING_LINES = 2
MAX_LEN = 24

_SCALE = ("thousand", "million", "billion")
_WORDS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "thousand", "million", "billion", "and", "percent", "percentage",
}
# What he may type: digits first, then an optional unit. "80%", "7 million", "$1,200", "3x".
_TYPED = re.compile(
    r"^([$£€]?)((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s?(%|x|k|m|bn|thousand|million|billion)?$",
    re.IGNORECASE,
)
_MULTIPLIERS = {"k": 1000, "thousand": 1000, "m": 1000000, "million": 1000000,
                "bn": 1000000000, "billion": 1000000000}
_YEAR = re.compile(r"^(19|20)\d\d$")


def clean_number(value: Any) -> str | None:
    """The number he typed, tidied, or None when it is empty. ValueError when it is not a number."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    if len(text) > MAX_LEN or not _TYPED.fullmatch(text):
        raise ValueError("Type the number with digits, for example 80%, 7 million or $1,200.")
    return text


def _clean(token):
    return str(token).strip(".,;:!?\"'()“”‘’").casefold()


def _spoken_number(tokens):
    """Return the literal number shown and the index of its first spoken word."""
    for index, raw in enumerate(tokens):
        token = _clean(raw)
        if _TYPED.fullmatch(token) and len(token) <= MAX_LEN:
            value = token
            if (
                index + 1 < len(tokens)
                and _clean(tokens[index + 1]) in {"percent", "percentage"}
                and not value.endswith("%")
            ):
                value += "%"
            return value, index
        units = []
        for candidate in tokens[index:]:
            split = _clean(candidate).split("-")
            if not all(
                p in _SMALL or p in _TENS or p == "hundred" or p in _SCALE or p == "and"
                for p in split
            ):
                break
            units.extend(split)
        if not units or units[0] == "and":
            continue
        total = group = 0
        for part in units:
            if part in _SMALL or part in _TENS:
                group += _SMALL.get(part, _TENS.get(part, 0))
            elif part == "hundred":
                group = max(1, group) * 100
            elif part in _SCALE:
                total += max(1, group) * _MULTIPLIERS[part]
                group = 0
        end = index
        while end < len(tokens) and all(
            p in _SMALL or p in _TENS or p == "hundred" or p in _SCALE or p == "and"
            for p in _clean(tokens[end]).split("-")
        ):
            end += 1
        suffix = (
            "%" if end < len(tokens) and _clean(tokens[end]) in {"percent", "percentage"} else ""
        )
        return str(total + group) + suffix, index
    return None, None


def _is_number_word(token: str) -> bool:
    return all(part in _WORDS for part in _clean(token).split("-"))


def _numbers(tokens: list[str]):
    """Every number in one line, in order, as (shown value, index of its first word)."""
    start = 0
    while start < len(tokens):
        value, index = _spoken_number(tokens[start:])
        if index is None:
            return
        at = start + index
        end = at + 1
        if _clean(tokens[at])[:1].isdigit() or _clean(tokens[at])[:1] in "$£€":
            # "7 million": the digits and their scale are one number.
            if end < len(tokens) and _clean(tokens[end]) in _SCALE and not value.endswith("%"):
                value = f"{value} {_clean(tokens[end])}"
                end += 1
            if end < len(tokens) and _clean(tokens[end]) in {"percent", "percentage"}:
                end += 1
        else:
            while end < len(tokens) and _is_number_word(tokens[end]):
                end += 1
            digits = value.rstrip("%")
            if digits.isdigit() and int(digits) >= 10000:
                value = f"{int(digits):,}" + ("%" if value.endswith("%") else "")
        yield value, at
        start = end


def _fits(value: str) -> bool:
    """A number worth putting on the screen: not a year, not the word "one"."""
    bare = value.rstrip("%")
    if _YEAR.fullmatch(bare) and not value.endswith("%"):
        return False
    if bare in {"0", "1"} and not value.endswith("%"):
        return False
    return True


def _quantity(value: str) -> tuple | None:
    match = _TYPED.fullmatch(value.lower())
    if not match:
        return None
    currency, digits, unit = match.groups()
    return currency, Decimal(digits.replace(",", "")) * _MULTIPLIERS.get(unit, 1), (unit if unit in {"%", "x"} else "")


def display_number(tokens: list[str], preferred: str = "") -> tuple[str | None, int | None]:
    """The number to recommend, render and time against its original spoken word."""
    first = (None, None)
    target = _quantity(preferred) if preferred else None
    for value, at in _numbers(tokens):
        if target is not None and _quantity(value) == target:
            return value, at
        if first[1] is None and _fits(value):
            first = value, at
            if target is None:
                break
    return first


def uses_number(line: str, expected: str) -> bool:
    target = _quantity(expected)
    return target is not None and any(_quantity(value) == target for value, _ in _numbers(line.split()))


NO_SOURCE = ("Your script and its attached sources have no figure for this opening. "
             "Choose another hook or enter a number you can verify.")


@dataclass(frozen=True)
class GroundedNumber:
    value: str
    source: str
    source_line: str
    allowed: frozenset[tuple]

    def problem(self, opening: str, following=()) -> str | None:
        if not uses_number(opening, self.value):
            return (f"The suggested opening did not use {self.value}. "
                    "Your script is unchanged. Choose another hook or try the rewrite again.")
        for line in (opening, *following):
            for value, _ in _numbers(line.split()):
                if value not in {"0", "1"} and _quantity(value) not in self.allowed:
                    return ("The writer added a figure outside this video's script and sources. "
                            "Choose another hook or enter a number you can verify.")
        return None


def ground_number(packet: Any, inputs: dict, sources: list[str]) -> GroundedNumber | None:
    opening = opening_text(packet)
    script = list(getattr(packet, "script_phrases", None) or [])
    selected = number_for("big-number", inputs, opening, script)
    value, source, source_line = selected["value"], selected["source"], selected["from_line"]
    if not value:
        found = find_number(sources)
        if not found:
            return None
        value, source, source_line = found["value"], "evidence", found["line"]
    allowed = {_quantity(n) for line in [opening, *script, *sources]
               for n, _ in _numbers(line.split())}
    allowed.discard(None)
    allowed.add(_quantity(value))
    return GroundedNumber(value, source, source_line, frozenset(allowed))


def find_number(lines: list[str]) -> dict[str, Any] | None:
    """The first number in these lines that fits the hook, with the line it is in."""
    for index, line in enumerate(lines):
        tokens = str(line or "").split()
        value, at = display_number(tokens)
        if at is not None:
            return {"value": value, "line": str(line).strip(), "line_index": index}
    return None


def number_for(
    hook_id: str, inputs: dict[str, Any] | None, opening: str | None, script_phrases: list[str] | None,
) -> dict[str, Any] | None:
    """What the studio shows under a number hook: the recommended number, where it is
    in the script, his own number when he typed one, or why there is none.

    None for a hook that shows no number."""
    if hook_id not in NUMBER_HOOKS:
        return None
    phrases = [str(p) for p in (script_phrases or []) if str(p or "").strip()]
    early = [line for line in [opening or "", *phrases[:OPENING_LINES]] if line.strip()]
    found = find_number(early)
    in_opening = found is not None
    if found is None:
        found = find_number(phrases[OPENING_LINES:])
    try:
        owner = clean_number((inputs or {}).get("number"))
    except ValueError:
        owner = None
    recommended = found["value"] if found else ""
    out = {
        "value": owner or recommended,
        "recommended": recommended,
        "from_line": found["line"] if found else "",
        "in_opening": in_opening,
        "source": "owner" if owner else ("script" if found else "none"),
    }
    if owner:
        say = f"You set the number to {owner}."
        if recommended and recommended != owner:
            say += f" Your script says {recommended}, so say {owner} out loud when you record."
        else:
            say += " Say it out loud when you record."
    elif found and in_opening:
        say = (f"We recommend {recommended}. It is in your script: “{found['line']}”. "
               "Want a different number? Type it below.")
    elif found:
        say = (f"Your opening has no number. Your script says {recommended} later on: “{found['line']}”. "
               "Rewrite the opening around it, type another number, or pick another hook.")
    else:
        say = ("Your script has no number that fits this hook. Type one you can stand behind, "
               "let TCE rewrite the opening around a real number, or pick another hook.")
    out["say"] = say
    out["needs_attention"] = not owner and not in_opening
    return out


def opening_text(packet: Any) -> str:
    """The spoken opening this packet records with (the selected hook option)."""
    options = list(getattr(packet, "hook_options", None) or [])
    chosen = str(getattr(packet, "selected_hook_id", "") or "")
    hit = next((o for o in options if str(o.get("id")) == chosen), options[0] if options else None)
    return str((hit or {}).get("text") or "")


def attach(hooks: list[dict[str, Any]], packet: Any) -> list[dict[str, Any]]:
    """Add to each visual hook on a video its number (number hooks only) and the short
    menu of other hooks he can swap to, both read from this video's script."""
    from tce.hooks.catalog import menu

    opening = opening_text(packet)
    phrases = list(getattr(packet, "script_phrases", None) or [])
    text = " ".join([opening, *map(str, phrases)])
    for hook in hooks:
        number = number_for(hook["id"], hook.get("inputs"), opening, phrases)
        if number is not None:
            hook["number"] = number
        hook["menu"] = menu(text, current=hook["id"])
    return hooks
