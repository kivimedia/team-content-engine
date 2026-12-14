"""While Jennifer re-listens, the card's line is read by the client: plain words.

14-Dec, James on the new-client test: "Listening again to stretch 1 of 1 the first pass may
have misheard ("...not with the..." stands on its own)" reads like system notes. The line
says what is being checked, with the time as the player shows it, never the recogniser's
reasons or what it misheard.
"""

from tce.production import relisten

TECH = ("stretch", "first pass", "stands on its own", "hearing its line", "runs long",
        "false start", "both takes", "is whole", "heard \"")


def plain(line: str) -> None:
    low = line.lower()
    assert not [t for t in TECH if t in low], line
    assert ".25" not in line and ".00" not in line, line  # 0:17, never 0:17.25


def test_each_line_is_plain():
    lines = [
        relisten.note_misheard(1, 3),
        relisten.note_language(2, 1, 2),
        relisten.note_restart(17.25, 1, 1),
        relisten.note_false_start("Today", 32.0, 1, 2),
        relisten.note_whole_word("Today", 32.4),
    ]
    for line in lines:
        plain(line)
    assert lines[0] == "Double-checking a few words it may have misheard (1 of 3)"
    assert lines[2] == "Checking where you started a line again, at 0:17 (1 of 1)"


async def test_the_false_start_check_says_it_plainly():
    words = [{"text": "Today", "start": 1.0, "end": 1.6}]
    lead = relisten.Lead(index=0, start=0.8, end=1.6, runs=[(1.1, 1.3)])
    said: list[str] = []

    async def hear(a, b, why):
        said.append(why)
        return {"words": [{"word": "To"}, {"word": "Today"}]} if len(said) == 1 else {"words": [{"word": "Today"}]}

    cuts = await relisten.find_cuts(words, [lead], hear)
    assert cuts and said
    for line in said:
        plain(line)
    assert said[0] == 'Checking whether you started "Today" twice, at 0:00 (1 of 1)'
