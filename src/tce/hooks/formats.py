"""Trend formats: a whole video shape, not only its first two seconds (T-25834).

A hook is how a video opens. A format is how the whole video goes: a known shape
people are watching right now, that a topic is poured into. Each format here
carries what the hook studio needs end to end:

    why       why the shape holds viewers, said plainly (the examples are real
              videos from the trending lookup, never described from memory)
    steps     the script template, one step per beat, each with what that part of
              the script does, two or three lines on camera for the recording
              cards, a drawing, and what the edit puts on screen there
    word      the spoken word the edit finds in the take to put a beat on screen
    song      whether the shape needs a song (a trending song is only offered after
              its rights are checked for the platform; this one needs none)

First format: good, better, best. Three ways to do one thing, the best one last,
one word on screen for each point. Easiest to coach and to edit, and it works with
no song.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Step:
    id: str
    label: str
    does: str  # what this part of the script does, for him and for the writer
    coach: tuple[str, ...]  # on camera: where to sit or stand, where to look, hands
    screen: str = ""  # what the edit shows on this step, in plain words
    word: str = ""  # the spoken word the edit puts on screen ("" for none)
    lean: bool = False  # the drawing: leaning in toward the lens
    # T-29310 (Ziv, 15-Dec-2026): a trend that repeats a set (good, better, best once per
    # quality) numbers its rounds. A step in a later round is optional: a script may stop
    # after any whole round, and a script written before rounds existed stays valid.
    round: int = 0
    optional: bool = False
    # What the interviewer's voice asks just before this line. It is added in the edit
    # (an ElevenLabs voice) and never shown on the prompter: he never hears or reads it
    # while recording. "" for a line with no question before it.
    asks: str = ""


@dataclass(frozen=True)
class Example:
    """A real creator doing the trend, picked by hand and checked by eye (T-26074).

    Ziv, 27-Nov-2026: "Find a video of someone doing it ... so I understand what it
    is and even a link to the actual video." The YouTube word search for a format
    mostly finds other things (for good, better, best: a football coach's chant), so
    the example he sees first is one a person looked at, not the search's top hit."""

    video_id: str
    channel: str
    title: str
    watch: str  # what to look for in it, one plain sentence

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/shorts/{self.video_id}"


@dataclass(frozen=True)
class Format:
    id: str
    name: str
    what: str
    why: str
    example_query: str
    song: str
    edit: str
    steps: tuple[Step, ...] = field(default_factory=tuple)
    real: tuple[Example, ...] = field(default_factory=tuple)  # hand-picked, first one plays on the card
    asset_mode: str = "native"
    source_credit: str = ""
    approved_lines: tuple[tuple[str, str], ...] = ()
    # T-29310: the interviewer's question before a step, from the approved script's post part.
    approved_asks: tuple[tuple[str, str], ...] = ()
    # Where the edit puts a beat word: "chest" takes the caption line for one beat,
    # "top" sits above his head so he can point up at it (T-29310).
    word_place: str = "chest"
    # What only the edit adds, for Jennifer: the interviewer's voice, the titles and the
    # icons. Never on the prompter. "" for a format with nothing added after recording.
    post: str = ""
    # For a format with rounds, one sentence on what repeats ("" for none).
    repeat: str = ""

    @property
    def required(self) -> tuple[Step, ...]:
        """The steps every script of this format has."""
        return tuple(s for s in self.steps if not s.optional)

    @property
    def rounds(self) -> dict[int, tuple[Step, ...]]:
        """Round number -> its steps, for a format that repeats a set."""
        out: dict[int, list[Step]] = {}
        for s in self.steps:
            if s.round:
                out.setdefault(s.round, []).append(s)
        return {n: tuple(steps) for n, steps in sorted(out.items())}

    @property
    def beats(self) -> tuple[Step, ...]:
        """The steps the edit puts a word on screen for, in order."""
        return tuple(s for s in self.steps if s.word)

    @property
    def script_need(self) -> str:
        first = [s for s in self.beats if s.round <= 1]
        words = ", ".join(f"one line that starts with “{s.word.capitalize()}”" for s in first)
        if self.rounds:
            return (
                "an opening line that names the one thing without saying the three words, then two or three "
                f"rounds, one per quality, each with {words} and one line on why best wins, then one closing line"
            )
        return (
            "an opening line that names the one thing without saying the three words, then "
            + words
            + ", then one closing line"
        )

    def accent(self, step: Step) -> bool:
        """The beat word drawn in his color: the last of its round (BEST every round)."""
        if not step.word:
            return False
        same = [s for s in self.beats if s.round == step.round]
        return bool(same) and same[-1] is step


def _gbb_round(n: int) -> tuple[Step, ...]:
    """One set of good, better, best for one quality, then one line on why best wins.

    Ziv, 15-Dec-2026: he looks at the camera and says good, better, best a few times,
    once per quality, with one line of reasoning between each set. The interviewer's
    voice asks about each quality before its set, in the edit only."""
    tag = "" if n == 1 else f"-{n}"
    later = n > 1
    first = (
        "Stay in your spot, eyes on the lens.",
        "Start with “Good” and name the first option.",
        "One short line, then a beat of pause.",
    ) if n == 1 else (
        "Same spot, same framing as the round before.",
        "Start with “Good” and name the first option for this quality.",
        "One short line, then a beat of pause.",
    )
    return (
        Step(
            f"good{tag}", "Good" if n == 1 else f"Good, round {n}",
            "The way most people do it for this quality. It works, but only just. Start the line with the word good.",
            first,
            screen="GOOD above your head, with an icon for this option.",
            word="good",
            round=n,
            optional=later,
            asks="The interviewer asks about this round's quality, in a few words.",
        ),
        Step(
            f"better{tag}", "Better" if n == 1 else f"Better, round {n}",
            "A step up: what people who care do. Start the line with the word better.",
            (
                "Use the same framing as the first option.",
                "Point up at the word, say “Better” and show what improved.",
                "One short line, then a beat of pause.",
            ),
            screen="BETTER above your head, with an icon for this option.",
            word="better",
            round=n,
            optional=later,
        ),
        Step(
            f"best{tag}", "Best" if n == 1 else f"Best, round {n}",
            "The one you would choose for this quality. Start the line with the word best.",
            (
                "Look up into the lens and slow down: this is the one they waited for.",
                "Point up at the word, say “Best” and name the option you prefer.",
                "One short line.",
            ),
            screen="BEST above your head in your color, with an icon for this option.",
            word="best",
            round=n,
            optional=later,
        ),
        Step(
            f"why{tag}", "Why best wins" if n == 1 else f"Why best wins, round {n}",
            "One line of reasoning: why best wins on this quality. No new option here.",
            (
                "Stay on the lens, hands down.",
                "Say why best wins, in one line.",
                "Then hold still two seconds before the next “Good”: a question goes there in the edit.",
            ),
            screen="Your words as captions.",
            round=n,
            optional=True,
        ),
    )


GOOD_BETTER_BEST = Format(
    id="good-better-best",
    name="Good, better, best",
    what="Three ways to do one thing, from fine to the best, with one word on screen for each: GOOD, BETTER, BEST.",
    why="People stay to the end to see which one is best, and each point is one short line, so it is easy to follow "
        "and to save. It needs no song and no props.",
    example_query="good better best",
    song="No song needed. The words on screen carry it.",
    edit="The edit puts GOOD, BETTER and BEST above your head as you say them, every round, BEST in your color.",
    word_place="top",
    post="Added in the edit, never on your prompter: an interviewer's voice asks about each quality before "
         "its round, GOOD, BETTER and BEST sit above your head as you point to them, and each option gets an icon.",
    repeat="Good, better, best and the line on why best wins repeat once per quality: two or three rounds.",
    real=(
        Example(
            "Q5eGlbwsn0M", "@editingwtaylor", "Is this valid???",
            "She holds up three choices, one at a time, and each gets its word on screen: good, then better, then best.",
        ),
        Example(
            "5h72Dgz5EKo", "@R2RMarketingChesapeake", "Good, Better, Best Pricing",
            "A business owner talks to the camera about offering a good, a better and a best price.",
        ),
    ),
    steps=(
        Step(
            "open", "The topic",
            "One line that names the one thing, without the three words yet. For example: three ways to price a package.",
            (
                "Sit or stand at arm's length, centered, with a little room above your head.",
                "Look straight into the lens.",
                "Name what you are comparing in one breath, then hold still two seconds before “Good”.",
            ),
            screen="Your words as captions.",
        ),
        *(
            step
            for n in (1, 2, 3)
            for step in _gbb_round(n)
        ),
        Step(
            "close", "The close",
            "One line: which one you use, or what to do next. Then stop.",
            (
                "Look into the lens.",
                "Tell the viewer which option you use.",
                "Say it in one line and stop; no goodbye.",
            ),
            screen="Your words as captions.",
        ),
    ),
)

# T-26418 (29-Nov-2026, Ziv: "Need more trends on trends page. It has one"). Each
# example below was found on YouTube, checked through YouTube's own oEmbed (it exists
# and may be embedded) and looked at frame by frame (its hq1, hq2 and hq3 stills)
# before it went in. The "watch" sentence says what those frames show.

BOOK_ALPHABET = Format(
    id="book-alphabet",
    name="A book for every letter",
    what="Someone calls out the letters one by one and you answer each with a book you have read that starts "
         "with it, holding it up or saying it fast: A, then B, then C.",
    why="Viewers play along in their heads and wait for the hard letters, so they stay to the end. It shows "
        "what you have read without saying you are well read, and every book is a reason to comment.",
    example_query="book for every letter of the alphabet",
    song="No song needed. A light beat under it helps the pace, never over your words.",
    edit="Each approved letter and title appears together while you say it, even across cuts.",
    real=(
        Example(
            "CbLcktSjfNE", "@LillianGraceReads", "Seeing if I have a book for all the letters of the alphabet!",
            "She holds up one book at a time, each starting with the next letter, so the list moves fast.",
        ),
        Example(
            "37-6cjXVS8Q", "@Oreabook", "Book Title Alphabet Challenge",
            "The challenge's name stays on screen while a hand shows one book after another, letter by letter.",
        ),
        Example(
            "mV_z49wS-OI", "@walangmagawasijerms", "Doing the alphabet book challenge",
            "A reader pulls books off a shelf one by one, a business book among them.",
        ),
    ),
    steps=(
        Step(
            "open", "The challenge",
            "One line that sets the game: a book for every letter, and which kind of books (for example, books "
            "that changed how I run my business).",
            (
                "Stand by your shelf or a pile of your books, at arm's length, centered.",
                "Look straight into the lens.",
                "Say the challenge in one breath.",
            ),
            screen="Your words as captions.",
        ),
        Step(
            "first", "The first letters",
            "Say one pair as A for followed by the full title. End the sentence. "
            "Give your reason in a separate sentence. Use only books named in the topic or script.",
            (
                "Hold each book up to the lens as you name it, then put it down.",
                "Hold one book still for two seconds while you read its title.",
                "Eyes back on the lens between books.",
            ),
            screen="The letter and the book's title, one at a time.",
        ),
        Step(
            "middle", "The middle letters",
            "Say the next letter, then for, then one complete title. Pause before your reason.",
            (
                "Lean in a little for the one that matters most.",
                "Hold it up a beat longer than the others.",
                "Then back to the quick pace.",
            ),
            screen="The letter and the book's title, one at a time.",
            lean=True,
        ),
        Step(
            "last", "The last letter",
            "Say the last letter, then for, then one full title. Say why in a separate sentence.",
            (
                "Slow down for the last one.",
                "Hold the book next to your face, looking into the lens.",
                "Say why in one line.",
            ),
            screen="The letter and the book's title.",
        ),
        Step(
            "close", "The close",
            "One line asking which letter they would have answered differently. Then stop.",
            (
                "Put the book down.",
                "Hands low.",
                "Say it in one line and stop; no goodbye.",
            ),
            screen="Your words as captions.",
        ),
    ),
)

EXPECTATION_REALITY = Format(
    id="expectation-reality",
    name="What they think vs the reality",
    what="Two short shots side by side in time: what people think your work looks like, then what it really "
         "looks like, with the words EXPECTATION and REALITY on screen.",
    why="Everyone who does your kind of work nods along, and everyone else learns something true about it. "
        "It is often funny, and the reality shot is real proof of the work behind the result.",
    example_query="what people think I do vs what I actually do",
    song="A song helps here but is not needed. A trending song is only used after its rights are checked.",
    edit="The edit puts EXPECTATION on the first shot and REALITY, in your color, on the second, as you say them.",
    real=(
        Example(
            "3blmCBFsF_c", "@DreaLinasworld", "The Reality of Running a Balloon Decor Business",
            "A balloon decorator answers \"when somebody says they need balloons\" from the back of a packed van.",
        ),
        Example(
            "iwY-yhwr-DM", "@MountainValleyPainting", "What People Think Painting Company Owners Do vs What We Actually Do",
            "A company owner fans out cash for what people think, then shops for supplies and works the phone.",
        ),
        Example(
            "9ZTzTVmr6kI", "@anuswethaachuthan3945", "What people think a business owner does vs. what we ACTUALLY do",
            "A business owner sits calmly at a desk, then is on the factory floor with a tool in her hand.",
        ),
    ),
    steps=(
        Step(
            "open", "The question",
            "One line naming your work: what people think running it looks like.",
            (
                "Look into the lens with a small smile; you know the answer.",
                "Centered, at arm's length.",
                "Say it in one breath.",
            ),
            screen="Your words as captions.",
        ),
        Step(
            "expectation", "Expectation",
            "What people picture: the nice part, a little too nice. Start the line with the word expectation.",
            (
                "Film this where it looks calm and tidy.",
                "Sit back, relaxed, like it is easy.",
                "One short line.",
            ),
            screen="EXPECTATION in big letters on the word.",
            word="expectation",
        ),
        Step(
            "reality", "Reality",
            "What it really takes, said honestly and with a smile. Start the line with the word reality.",
            (
                "Film this in the middle of real work: the van, the set-up, the late-night prep.",
                "Lean in toward the lens.",
                "One short line, then show the work for a beat.",
            ),
            screen="REALITY in your color on the word.",
            word="reality", lean=True,
        ),
        Step(
            "close", "The close",
            "One line on why you still love it, or what the client gets because of it. Then stop.",
            (
                "Back to the lens.",
                "Hands down.",
                "Say it in one line and stop; no goodbye.",
            ),
            screen="Your words as captions.",
        ),
    ),
)

DAY_IN_THE_LIFE = Format(
    id="day-in-the-life",
    name="A day in my life",
    what="One working day in quick clips, each with its time on screen: the morning, getting there, the job "
         "itself, and the end of the day.",
    why="People love seeing a real day behind a job they only see the end of. The times on screen make it "
        "move fast, and the job itself is the proof of what you do.",
    example_query="day in the life of a party entertainer",
    song="A light song under it helps. A trending song is only used after its rights are checked.",
    edit="The edit puts the time you say at the start of each clip on screen, with your words as captions.",
    real=(
        Example(
            "wcPGsZjfMow", "@princessjess1198", "Party Princess Day in My Life!!",
            "A party performer's day in clips with the time on each: getting to the studio, a stop for snacks, the party.",
        ),
        Example(
            "PJkkTsoEjHQ", "@DecorbyJess", "Day in the life of a balloon artist",
            "A balloon artist loads a van, sets up a balloon wall, and says on screen: 4 events, 3 cities, 6 and a half hours.",
        ),
        Example(
            "-Ntx0JVjUn0", "@MagicalKatrina", "My life as a kid's party magician",
            "A magician walks to the party in costume, then performs for a circle of children.",
        ),
    ),
    steps=(
        Step(
            "open", "The morning",
            "The time, then one line on what today is (for example: 7 am, three parties today).",
            (
                "Hold the phone at arm's length, a little above your eyes.",
                "Film it where your day really starts.",
                "Say the time first, then the line.",
            ),
            screen="The time, then your words as captions.",
        ),
        Step(
            "prep", "Getting ready",
            "The time, then one line on the part nobody sees: packing, loading, driving.",
            (
                "Film your hands doing the work, then turn the lens to you for the line.",
                "Keep it to a few seconds.",
                "Say the time first.",
            ),
            screen="The time, then your words as captions.",
        ),
        Step(
            "job", "The job itself",
            "The time, then one line at the best moment of the job (only what really happened that day).",
            (
                "Film the moment the client or the children react.",
                "Never film a child's face without the parents' yes.",
                "Your line can be said over the shot afterwards.",
            ),
            screen="The time, then your words as captions.",
            lean=True,
        ),
        Step(
            "close", "The end of the day",
            "The time, then one line on how the day went. Then stop.",
            (
                "Back on yourself, tired and happy is fine.",
                "Look into the lens.",
                "Say it in one line and stop; no goodbye.",
            ),
            screen="The time, then your words as captions.",
        ),
    ),
)

WHAT_IT_COSTS = Format(
    id="what-it-costs",
    name="What it really costs",
    what="You show one finished job and break its price down item by item, with each price on screen as you "
         "say it.",
    why="People wonder what things cost and rarely get a straight answer, so they watch to the end and save "
        "it. It answers the price question before a client asks, and shows why the work is worth it.",
    example_query="how much does it cost balloon decor breakdown",
    song="No song needed. Your voice and the prices carry it.",
    edit="Prices and the total appear as you say them. Name each attached photo after the item to show it beside the price.",
    real=(
        Example(
            "Rf4GaqxFvTE", "@TurquoiseSkyEvents", "Pricing Balloon Decor: How I Set My Rates",
            "A finished set-up with a price label on each piece: the balloons, the backdrop, the sign, the delivery.",
        ),
        Example(
            "CEkHWuzswVA", "@bashifyeventco", "Let's talk about how much a custom balloon backdrop costs",
            "He talks to the camera in front of pictures of the finished backdrops he is pricing.",
        ),
    ),
    steps=(
        Step(
            "open", "The question",
            "One line: how much a job like this costs. Show the finished job.",
            (
                "Stand beside the finished job, the whole thing in the frame.",
                "Look into the lens.",
                "Say the question in one breath.",
            ),
            screen="Your words as captions.",
        ),
        Step(
            "items", "Item by item",
            "Each part and what it costs, one short line each. Only prices that are in the topic or script; "
            "where none are given, write the item with a blank price for you to fill.",
            (
                "Say each item and its price. If you attach a photo, use the same item name.",
                "One breath for each item.",
                "Keep the camera still; you move, it does not.",
            ),
            screen="Each price next to its item.",
        ),
        Step(
            "total", "The total",
            "The total, and the one thing in it people forget (set-up time, travel, the hours before).",
            (
                "Back beside the whole job.",
                "Lean in a little for the total.",
                "Say it plainly; no apology for the price.",
            ),
            screen="The total in your color.",
            lean=True,
        ),
        Step(
            "close", "The close",
            "One line on what the client gets for it. Then stop.",
            (
                "Look into the lens.",
                "Hands down.",
                "Say it in one line and stop; no goodbye.",
            ),
            screen="Your words as captions.",
        ),
    ),
)

NEVER_AGAIN = Format(
    id="never-again",
    name="Things I would never do again",
    what="Straight to camera, three things you stopped doing in your business, counted one, two, three, each "
         "said in one line with the lesson.",
    why="A lesson that cost someone money is worth a viewer's minute, and people stay to hear all three. It "
        "makes you the experienced one without bragging.",
    example_query="things I would never do again as a business owner",
    song="No song needed. The numbers on screen carry it.",
    edit="The edit puts ONE, TWO and THREE in big letters on the words as you say them, THREE in your color.",
    real=(
        Example(
            "FDDl85zYRCA", "@jeredwilliams", "Things i will never do as a business owner",
            "A business owner says each rule in one line, with the rule on screen: never name your business after your name.",
        ),
        Example(
            "kZJwT3LZ-Rg", "@sarahohappy", "5 things I will never do again as a business owner",
            "She sits at a microphone and counts them off, the title on screen from the first second.",
        ),
        Example(
            "-OtdR8nYDjw", "@matt_goes", "5 things I'd NEVER do again building an online business",
            "A business mentor talks to the camera with the list's title on screen the whole time.",
        ),
    ),
    steps=(
        Step(
            "open", "The promise",
            "One line: three things you would never do again in your work. Do not say the first one yet.",
            (
                "Sit or stand at arm's length, centered.",
                "Look straight into the lens.",
                "Say it in one breath.",
            ),
            screen="Your words as captions.",
        ),
        Step(
            "one", "One",
            "The first thing you stopped, and what it cost you, in one line. Start the line with the word one.",
            (
                "Say “One” and name the first mistake.",
                "Eyes on the lens.",
                "One short line, then a beat of pause.",
            ),
            screen="ONE in big letters on the word.",
            word="one",
        ),
        Step(
            "two", "Two",
            "The second thing, and what you do instead. Start the line with the word two.",
            (
                "Say “Two” and explain what you do differently now.",
                "Give one concrete example.",
                "One short line, then a beat of pause.",
            ),
            screen="TWO in big letters on the word.",
            word="two",
        ),
        Step(
            "three", "Three",
            "The one that mattered most, and the lesson. Start the line with the word three.",
            (
                "Slow down: this is the one they waited for.",
                "Say “Three” before the final mistake.",
                "Say the lesson in one line.",
            ),
            screen="THREE in your color on the word.",
            word="three",
        ),
        Step(
            "close", "The close",
            "One line asking which one they still do. Then stop.",
            (
                "Look into the lens.",
                "Ask which habit the viewer wants to change.",
                "Say it in one line and stop; no goodbye.",
            ),
            screen="Your words as captions.",
        ),
    ),
)

SEARCH_DEMO = Format(
    id="search-demo",
    name="Answer a search with a demo",
    what="Start with a question people ask, show the exact action, and show the result in the same frame.",
    why="The viewer can try the answer immediately and check it against a visible result.",
    example_query="how to fold a fitted sheet",
    song="Your recorded voice carries the demonstration.",
    edit="QUESTION, TRY and RESULT land on your spoken cues.",
    steps=(
        Step("open", "The search", "Say the actual question; begin with Question.",
             ("Keep the result in reach.", "Look into the lens."),
             screen="QUESTION on your spoken cue.", word="question"),
        Step("method", "The demonstration", "Begin with Try and demonstrate the one action in close-up.",
             ("Point the phone at your hands.", "Leave the important motion in frame."),
             screen="TRY on your spoken cue.", word="try"),
        Step("close", "The answer", "Begin with Result and show the finished example.",
             ("Match the opening camera angle.", "Hold the result still long enough to see."),
             screen="RESULT on your spoken cue.", word="result"),
    ),
    real=(
        Example("VSF8gdFNDZ4", "@AbbyOrganizes", "How to fold a fitted sheet",
                "Watch the full sheet turn into a manageable fold in her hands."),
        Example("TvxWYKBNmCg", "@RealSimple", "How to fold a fitted sheet",
                "The presenter brings the corners together and finishes at the table."),
    ),
)


COMMENT_TEST = Format(
    id="comment-test",
    name="Test a viewer's comment",
    what="Read one real suggestion, try it on camera, and show the outcome.",
    why="The audience sees their question shape the video and can judge the test for themselves.",
    example_query="trying your weird food combinations",
    song="Keep your voice and the sound of the test.",
    edit="COMMENT, TEST and VERDICT appear on cue.",
    steps=(
        Step("open", "The viewer's words", "Begin with Comment, read the question, and omit private details.",
             ("Crop identifying details out of a screenshot.", "Hold the camera still for the question."),
             screen="COMMENT on your spoken cue.", word="comment"),
        Step("test", "The trial", "Begin with Test and do what the viewer suggested.",
             ("Set the camera where the full action is visible.", "Keep the starting condition on screen."),
             screen="TEST on your spoken cue.", word="test"),
        Step("close", "The verdict", "Begin with Verdict and say what happened in this attempt.",
             ("Show the outcome beside the starting point.", "Invite one follow-up question."),
             screen="VERDICT on your spoken cue.", word="verdict"),
    ),
    real=(
        Example("lx8Bb-LmFSI", "@AuthenticTeeCeeVault", "Trying your weird food combinations",
                "The creator tries the audience's ingredient combination and reacts on camera."),
        Example("GC775BkS528", "@youtubecreators", "How to reply to comments with a Short",
                "The presenter shows how a real comment becomes the starting point for a Short."),
    ),
)


PROGRESS_SERIES = Format(
    id="progress-series",
    name="Follow a progress challenge",
    what="Return to the same challenge on camera and show one measurable change per episode.",
    why="A repeatable angle and visible attempt make the next update worth returning for.",
    example_query="day seven handstand challenge progress",
    song="Use consistent room sound so each episode feels connected.",
    edit="DAY, PROGRESS and NEXT mark the checkpoint, result and next attempt.",
    steps=(
        Step("open", "The episode", "Begin with Day, its actual number, and the specific challenge.",
             ("Reuse your earlier camera position.", "Show your real starting point."),
             screen="DAY on your spoken cue.", word="day"),
        Step("update", "Today's attempt", "Begin with Progress and demonstrate the attempt under the same conditions.",
             ("Keep the measuring tool in frame.", "Use the same scale as last time."),
             screen="PROGRESS on your spoken cue.", word="progress"),
        Step("close", "The next checkpoint", "Begin with Next and say exactly what you will try on the next shoot.",
             ("Hold the final position.", "Say when you plan to check in again."),
             screen="NEXT on your spoken cue.", word="next"),
    ),
    real=(
        Example("bZWq9WeR_Ko", "@PureGrindsMachine", "Day 1 of my handstand challenge",
                "The creator states the daily practice time before demonstrating the first exercises."),
        Example("hqYwY2di4zI", "@denyfly", "Handstand day 7",
                "The day number gives this repeated handstand attempt a place in the series."),
    ),
)


SOURCED_REACTION = Format(
    id="sourced-reaction",
    name="React with a source on screen",
    what="Show one claim you can attribute, explain what you see, and demonstrate your own conclusion.",
    why="A viewer sees the source and can distinguish what it shows from your interpretation.",
    example_query="green screen reaction creator clip",
    song="Record your own voice. Use platform audio only in its native editor.",
    edit="Show the cleared image and credit from Source through your response. Finish platform-only remixes in the native editor.",
    steps=(
        Step("open", "The source", "Begin with Source and name the creator or publication and the specific claim.",
             ("Record yourself beside space for the source.", "Attach one cleared picture. With multiple pictures, match its note to the source credit exactly."),
             screen="Your image and credit open on SOURCE.", word="source"),
        Step("response", "Your reading", "Begin with Take and explain the part you can verify.",
             ("Say the detail as written; the edit holds the source beside you.", "Keep your eyes on the lens."),
             screen="On TAKE, your response plays beside the credited source.", word="take"),
        Step("close", "The takeaway", "Say what the viewer should check next.",
             ("Show your own example.", "Keep the source credit legible."),
             screen="Your words as captions."),
    ),
    real=(
        Example("zE1Yn-INYxQ", "@RajshreesGlowGiggles", "Reacting to a prank clip",
                "The creator's reaction shares the vertical frame with the source clip."),
        Example("3DJVPVSuHZ0", "@LittleDreamWorldssrc", "Green screen reaction",
                "Follow the original scene and the reaction text over it."),
    ),
)


BEAT_MONTAGE = Format(
    id="beat-montage",
    name="Build a beat-timed montage",
    what="Capture three distinct views of one transformation and cut between them on a repeating beat.",
    why="The repeated rhythm makes each visual change easy to anticipate.",
    example_query="beat sync photo montage transitions",
    song="TCE adds an original 120 BPM rhythm. Add platform music in its native editor.",
    edit="TCE cuts distinct views on half-second beats and keeps your whole spoken line.",
    steps=(
        Step("open", "The starting shot", "Show the starting state and say Before.",
             ("Start with a wide shot of one action.", "Pause for half a second after your line."),
             screen="BEFORE on your spoken cue.", word="before"),
        Step("process", "The change", "Say Change and show the action from a different angle.",
             ("Move closer so the action fills the frame.", "Pause for half a second after your line."),
             screen="CHANGE on your spoken cue.", word="change"),
        Step("close", "The reveal", "Say After, then hold the final result.",
             ("Switch to a third view and show the result.", "Hold for two seconds so the reveal stays readable."),
             screen="AFTER on your spoken cue.", word="after"),
    ),
    real=(
        Example("Ys9CynNXMHM", "@HazratUllah-e1e", "Beat sync reel edit",
                "Watch the portrait and angle change over the series of cuts."),
        Example("0EqN9GY-HrE", "@VishuDixit-y7q", "Beat sync image edit",
                "The portraits change style and setting from one beat to the next."),
    ),
)


BLIND_COMPARISON = Format(
    id="blind-comparison",
    name="Run a blind A/B comparison",
    what="Hide the labels, judge two options against one criterion, then reveal which was which.",
    why="The viewer can make a prediction before seeing the same evidence you used.",
    example_query="blind taste test french fries",
    song="Keep the test sounds and your reaction. No music is needed.",
    edit="A and B mark each option. REVEAL introduces the result after both have been tried.",
    steps=(
        Step("open", "Set the test", "State the single criterion without naming a brand.",
             ("Hide both labels.", "Show that the test conditions match."),
             screen="Your words as captions."),
        Step("a", "First sample", "Begin with A and describe the first sample.",
             ("Hold up a plain A label.", "Keep it in the same light as the second sample."),
             screen="A on your spoken cue.", word="a"),
        Step("b", "Second sample", "Begin with B and describe the other sample.",
             ("Show its plain B label.", "Repeat exactly the same test."),
             screen="B on your spoken cue.", word="b"),
        Step("close", "The reveal", "Begin with Reveal, name the options and show the winner by your criterion.",
             ("Turn both labels toward the camera.", "Give the viewer time to check them."),
             screen="REVEAL on your spoken cue.", word="reveal"),
    ),
    real=(
        Example("kNg_GnqnsE0", "@maxklymenko", "Blind taste test: Pepsi vs Coca-Cola",
                "Two soda samples set up a choice before the brand is revealed."),
        Example("Ee81uYNvdkg", "@LiveTheDash", "Blind taste test: French fries",
                "A blindfold hides the sample's identity while the taster makes her guess."),
    ),
)


FORMATS: tuple[Format, ...] = (
    GOOD_BETTER_BEST, NEVER_AGAIN, WHAT_IT_COSTS, SEARCH_DEMO,
    EXPECTATION_REALITY, COMMENT_TEST, PROGRESS_SERIES, DAY_IN_THE_LIFE,
    BLIND_COMPARISON, BEAT_MONTAGE, SOURCED_REACTION, BOOK_ALPHABET,
)
BY_ID: dict[str, Format] = {f.id: f for f in FORMATS}

_INK = "#16324f"
_ACCENT = "#1b6fa8"
_SKIN = "#f4dcc8"


def drawing(fmt: Format, step_id: str) -> str | None:
    """A simple line drawing of the step, 9 by 16 like the phone: where he is in the
    frame, the hand, and the word the edit puts on screen. None for an unknown step."""
    step = next((s for s in fmt.steps if s.id == step_id), None)
    if step is None:
        return None
    scale = 1.14 if step.lean else 1.0
    cx, head_y, head_r = 90, 112, 34 * scale
    body = (
        f'<path d="M{cx - 62 * scale:.0f} 320 C{cx - 60 * scale:.0f} 236 {cx - 40 * scale:.0f} {head_y + 62 * scale:.0f} '
        f'{cx} {head_y + 60 * scale:.0f} C{cx + 40 * scale:.0f} {head_y + 62 * scale:.0f} {cx + 60 * scale:.0f} 236 '
        f'{cx + 62 * scale:.0f} 320" fill="#dfe9f3" stroke="{_INK}" stroke-width="3"/>'
    )
    head = f'<circle cx="{cx}" cy="{head_y}" r="{head_r:.0f}" fill="{_SKIN}" stroke="{_INK}" stroke-width="3"/>'
    eyes = (
        f'<circle cx="{cx - 11}" cy="{head_y - 4}" r="3" fill="{_INK}"/>'
        f'<circle cx="{cx + 11}" cy="{head_y - 4}" r="3" fill="{_INK}"/>'
        f'<path d="M{cx - 10} {head_y + 13} Q{cx} {head_y + 20} {cx + 10} {head_y + 13}" fill="none" '
        f'stroke="{_INK}" stroke-width="2.5" stroke-linecap="round"/>'
    )
    hand = (
        f'<path d="M{cx - 40} 300 Q{cx} 290 {cx + 40} 300" fill="none" stroke="{_INK}" stroke-width="3" '
        'stroke-linecap="round"/>'
    )
    word = ""
    if step.word:
        color = _ACCENT if fmt.accent(step) else "#ffffff"
        shadow = _INK
        word = (
            f'<text x="86" y="304" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" '
            f'font-size="30" fill="{color}" stroke="{shadow}" stroke-width="5" paint-order="stroke">'
            f"{step.word.upper()}</text>"
        )
    room = (
        '<path d="M14 40 L166 40" stroke="#9fb6cc" stroke-width="2" stroke-dasharray="6 6"/>'
        '<text x="90" y="32" text-anchor="middle" font-family="Arial, sans-serif" font-size="11" fill="#3d5a75">'
        "room above your head</text>"
    ) if step.id == "open" else ""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 320" width="180" height="320" role="img" '
        f'aria-label="{step.label}: drawing of where to be and what to do">'
        '<rect x="1.5" y="1.5" width="177" height="317" rx="16" fill="#f7fafc" stroke="#9fb6cc" stroke-width="3"/>'
        f"{room}{body}{head}{eyes}{hand}{word}</svg>"
    )
