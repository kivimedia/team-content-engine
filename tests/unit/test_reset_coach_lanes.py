"""Elad Rosenberg's lane profile, `reset_coach` (17-Dec-2026).

Three lanes, his three pillars: tasty_enough (a real food or nutrition page, then his rule
for the plate), hidden_calories (food and drink in the news) and consistency (questions he
answers from his own life and work). English for American TikTok. Meta's and TikTok's
weight-loss rules are checked in code, and he keeps Shabbat: no schedule of his runs from
Friday afternoon to the end of Saturday. Everyone else is unchanged (their own suites).
Synthetic data.
"""

from __future__ import annotations

import importlib.util
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tce.editorial import idea_lane, lane_packets, lane_profile, lineup
from tce.settings import settings

CHRIS = uuid.UUID("f34e9762-6b7f-4399-afcf-b674db1e28f5")
ELAD = uuid.UUID("596ad561-0e7f-4cff-aeaf-f3f21c66f5b0")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def lanes(monkeypatch):
    monkeypatch.setattr(
        settings,
        "workspace_lane_profiles",
        f"{CHRIS}:clown_poet,{ELAD}:reset_coach",
        raising=False,
    )
    monkeypatch.setattr(settings, "workspace_languages", "", raising=False)


def _seed():
    spec = importlib.util.spec_from_file_location("seed_elad_lanes", ROOT / "scripts" / "seed_elad_lanes.py")
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    return seed


def _clean(phrases: list[str], interviewer: str = "What would you say next?") -> dict:
    return {
        "bullets": ["one", "two", "three", "four", "five"],
        "script_phrases": phrases,
        "facebook_post": " ".join(phrases),
        "interviewer_prompt": interviewer,
        "hook_options": [{"id": f"h{i}", "text": phrases[0]} for i in range(1, 4)],
    }


PLATE_SCRIPT = [
    "One tablespoon of olive oil is 120 calories.",
    "Your healthy salad might have four.",
    "Olive oil is pressed from whole olives.",
    "Healthy, yes.",
    "Low calorie, no.",
    "Good: pour it straight from the bottle.",
    "Better: measure one spoon.",
    "Best: a cooking spray, then lemon.",
]

NEWS_SCRIPT = [
    "There is a new holiday Frappuccino.",
    "It comes with a cookie on top.",
    "Not good for a week you want to lose.",
    "The calories are hiding in the cup.",
    "Good: a cold brew with a splash of milk.",
    "Your body barely notices calories you drink.",
]

CONSISTENCY_SCRIPT = [
    "You ate the pizza.",
    "Now what?",
    "Skip breakfast tomorrow?",
    "Fast until dinner?",
    "[your story here]",
    "Your next meal is a normal meal.",
    "Consistency, not perfection.",
]


def test_elad_gets_reset_coach_and_chris_keeps_his(lanes):
    assert lane_profile.profile_for(ELAD).name == "reset_coach"
    assert lane_profile.profile_for(ELAD).lane_keys == ["tasty_enough", "hidden_calories", "consistency"]
    assert lane_profile.profile_for(CHRIS).name == "clown_poet"


def test_lane_keys_stay_unique_across_profiles():
    keys = [k for p in lane_profile.PROFILES.values() for k in p.lane_keys]
    assert len(keys) == len(set(keys))
    assert lane_profile.profile_for_lane("hidden_calories").name == "reset_coach"


def test_his_lanes_are_his_pillars_with_a_writer_rule_each():
    for lane in lane_profile.RESET_COACH.lanes:
        assert lane.key in lane_packets._LANE_RULES
        assert lineup.LANE_LABELS[lane.key] == lane.label
    assert [lane.label for lane in lane_profile.RESET_COACH.lanes] == [
        "Tasty enough, not too tasty", "The calories you don't see", "Consistency, not perfection",
    ]
    kinds = {lane.key: lane.source_kind for lane in lane_profile.RESET_COACH.lanes}
    assert kinds == {"tasty_enough": "curated_clip", "hidden_calories": "news_item",
                     "consistency": "story_seed"}
    assert lane_profile.RESET_COACH.videos_per_week == 5
    assert lane_profile.RESET_COACH.keeps_shabbat is True


def test_a_consistency_prompt_never_narrates_his_memory():
    raw = {"lane": "consistency", "title": "I remember the night I ate a whole cake", "lesson": "x",
           "public_angle": "y"}
    hit = lane_profile.lane_check(lane_profile.RESET_COACH, raw, ["story_seed"])
    assert hit is not None and hit[:2] == ("no_invented_memory", "invented_memory")


def test_a_lane_idea_cites_its_own_lane_evidence():
    raw = {"lane": "tasty_enough", "title": "Cottage cheese, good better best", "lesson": "x", "public_angle": "y"}
    assert lane_profile.lane_check(lane_profile.RESET_COACH, raw, ["curated_clip"]) is None
    hit = lane_profile.lane_check(lane_profile.RESET_COACH, raw, ["news_item"])
    assert hit is not None and hit[1] == "lane_evidence"


@pytest.mark.parametrize("title", [
    "Are you overweight? Start with your plate",
    "Tired of being fat after the holidays",
    "Before and after: thirty days of lean protein",
    "Lose 10 pounds in a week with this swap",
    "My client lost 20 kilos with the twin",
    "You're so out of shape, here is the fix",
    "Hate your belly? Try this",
])
def test_an_idea_that_breaks_the_weight_loss_ad_rules_is_refused(title):
    raw = {"lane": "tasty_enough", "title": title, "lesson": "x", "public_angle": "y"}
    hit = lane_profile.lane_check(lane_profile.RESET_COACH, raw, ["curated_clip"])
    assert hit is not None and hit[:2] == ("safe_subject", "weight_ad_rules"), title


@pytest.mark.parametrize("title", [
    "I lost 68 kilos and kept it off for almost 16 years",
    "Fatty cuts against lean cuts of steak",
    "Fat has nine calories a gram",
    "Trim the white fat before you cook it",
    "Weigh in once a week, not every morning",
    "Good, better, best: three yogurts",
])
def test_his_own_story_and_talk_about_dietary_fat_stay_legal(title):
    raw = {"lane": "tasty_enough", "title": title, "lesson": "x", "public_angle": "y"}
    assert lane_profile.lane_check(lane_profile.RESET_COACH, raw, ["curated_clip"]) is None, title


def test_the_ad_rules_are_his_alone():
    raw = {"lane": "typewriter_poetry", "title": "Are you overweight? A poem", "lesson": "x", "public_angle": "y"}
    assert lane_profile.lane_check(lane_profile.CLOWN_POET, raw, ["curated_clip"]) is None
    assert "weight_ads" not in lane_profile.CLOWN_POET.code_checks


def test_his_scripts_pass_and_a_body_line_is_refused():
    assert lane_packets.lane_errors(_clean(PLATE_SCRIPT), "tasty_enough") == []
    assert lane_packets.lane_errors(_clean(NEWS_SCRIPT), "hidden_calories") == []
    shamed = _clean([*PLATE_SCRIPT[:-1], "You're overweight because of the oil."])
    errors = lane_packets.lane_errors(shamed, "tasty_enough")
    assert any(e.startswith("breaks Meta's and TikTok's weight-loss rules") for e in errors)
    reveal = _clean([*NEWS_SCRIPT[:-1], "Here is my before and after."])
    assert any("weight-loss rules" in e for e in lane_packets.lane_errors(reveal, "hidden_calories"))


def test_consistency_script_needs_his_story_slot():
    ok = _clean(CONSISTENCY_SCRIPT, "What do you tell people the morning after a pizza night?")
    assert lane_packets.lane_errors(ok, "consistency") == []
    no_slot = _clean(
        [p if p != "[your story here]" else "Everyone slips." for p in CONSISTENCY_SCRIPT],
        "What do you tell people the morning after a pizza night?",
    )
    errors = lane_packets.lane_errors(no_slot, "consistency")
    assert "a consistency script has exactly one line [your story here] where his own story goes" in errors


def test_money_stays_out_of_his_scripts():
    assert lane_profile.RESET_COACH.code_checks == frozenset({"money", "weight_ads"})
    priced = _clean([*PLATE_SCRIPT[:-1], "My program costs less than $5 a day."])
    assert any(e.startswith("mentions money") for e in lane_packets.lane_errors(priced, "tasty_enough"))


def test_writer_prompt_is_his_for_his_lanes():
    his = lane_packets.system_prompt("tasty_enough", None)
    assert "TikTok" in his and "THIS IDEA'S LANE: tasty_enough" in his
    assert "Meta and TikTok weight-loss rules" in his
    assert "good, better, best" in his
    assert "typewriter" not in his and "flower shop" not in his and "Israeli event" not in his
    seed = lane_packets.system_prompt("consistency", None)
    assert "[your story here]" in seed and "150 to 250 calories" in seed


def test_elad_asks_research_by_his_lanes(lanes):
    assert idea_lane.kinds_for(ELAD) == ("any", "tasty_enough", "hidden_calories", "consistency")
    assert idea_lane.resolve_kind(ELAD, "news") == "hidden_calories"
    assert idea_lane.resolve_kind(CHRIS, "news") == "creative_life"
    assert idea_lane.KIND_SOURCES["tasty_enough"] == ("curated_clip",)
    assert idea_lane.KIND_SOURCES["consistency"] == ("story_seed",)


def test_his_topics_tabs_are_his_lanes(lanes):
    from tce.editorial import inbox

    keys, labels = inbox.filters_for(ELAD, owner=False)
    assert keys == ("best", "tasty_enough", "hidden_calories", "consistency", "later", "away")
    assert [labels[k] for k in keys[1:4]] == [
        "Tasty enough, not too tasty", "The calories you don't see", "Consistency, not perfection",
    ]


def _idea(kind: str, **kw):
    base = dict(
        workspace_id=ELAD, title="t", audience="both", lesson="l", public_angle="a",
        freshness_role="evergreen", citations_private=[{"source_kind": kind}],
        reasons_to_care=[], public_safety_notes="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_his_lane_ideas_reach_topics(lanes):
    from tce.editorial import briefs

    page = briefs.seed_brief(_idea("curated_clip"))
    assert page["why_this_is_yours"] == "It came out of the plate you teach."
    assert briefs.is_inbox_eligible(page)
    seed = briefs.seed_brief(_idea("story_seed"))
    assert seed["why_this_is_yours"] == "It came out of a question about how you stay consistent."
    assert briefs.is_inbox_eligible(seed)


def test_his_news_card_names_how_he_coaches(lanes):
    from tce.editorial import briefs

    news = _idea("news_item", freshness_role="news", citations_private=[
        {"source_kind": "news_item", "source_title": "Starbucks brings back a holiday Frappuccino"},
        {"source_kind": "standing_fact"},
    ])
    assert briefs.seed_brief(news)["why_this_is_yours"] == (
        "Starbucks brings back a holiday Frappuccino touches the way you coach."
    )


def test_his_briefs_name_his_audience(lanes):
    from tce.editorial import briefs

    for code in ("both", "event_owners", "coaches"):
        assert briefs.seed_brief(_idea("curated_clip", audience=code))["audience"] == (
            "Americans who want to lose weight and keep it off without a punishing diet"
        )


def test_his_week_line_keeps_his_pillar_names(lanes):
    line = lineup.lane_mix(ELAD, {"consistency": 2, "tasty_enough": 1})
    assert "Tasty enough, not too tasty" in line and "Consistency, not perfection" in line


def test_his_news_has_his_own_editor(lanes):
    from tce.news import appraise
    from tce.news.appraise import AppraisalInput

    data = AppraisalInput(
        title="Dunkin' adds protein coffees to its winter menu", publisher="Example",
        published_at=None, primary_url="https://example.com/a", document="text",
        anchors=[{"kind": "client_solution", "term": "protein coffees"}], recent_evidence=[],
    )
    req = appraise.build_request(data, workspace_id=ELAD, news_item_id=uuid.uuid4())
    assert req.system.startswith("You are Elad Rosenberg's editor")
    assert req.prompt_version == f"{appraise.PROMPT_VERSION}.reset_coach"
    assert "Ozempic" in req.system  # drug stories are his first ground to reject


# --------------------------------------------------------------------------- Shabbat


def _schedule(ws: uuid.UUID, *, cadence: str = "daily", at: str = "07:15", weekday: int = 0):
    from tce.models.content_run import EditorialSchedule

    return EditorialSchedule(workspace_id=ws, name="daily-evidence", enabled=True, timezone="Asia/Jerusalem",
                             weekday=weekday, local_time=at, catchup_days=2, cadence=cadence)


@pytest.mark.parametrize(("local", "rest"), [
    (datetime(2026, 12, 18, 13, 59), False),  # Friday before 14:00
    (datetime(2026, 12, 18, 14, 0), True),    # Friday afternoon
    (datetime(2026, 12, 19, 7, 15), True),    # Saturday morning
    (datetime(2026, 12, 19, 23, 59), True),   # Saturday night
    (datetime(2026, 12, 20, 0, 0), False),    # Sunday
    (datetime(2026, 12, 17, 21, 0), False),   # Thursday evening
])
def test_shabbat_is_friday_afternoon_to_the_end_of_saturday(local, rest):
    assert lane_profile.on_shabbat(local) is rest


def test_his_daily_run_skips_shabbat_and_runs_the_other_days(lanes):
    from tce.api.routers import content_runs as api

    daily = _schedule(ELAD)
    # Friday 08:00 Israel (06:00 UTC): Friday 07:15 runs.
    assert api.due_occurrence(daily, datetime(2026, 12, 18, 6, 0, tzinfo=UTC)) is not None
    # Saturday 12:00 Israel: Saturday 07:15 is Shabbat, nothing.
    assert api.due_occurrence(daily, datetime(2026, 12, 19, 10, 0, tzinfo=UTC)) is None
    # Sunday 06:00 Israel, before 07:15: the latest occurrence is Saturday's, still nothing.
    assert api.due_occurrence(daily, datetime(2026, 12, 20, 4, 0, tzinfo=UTC)) is None
    # Sunday 08:00 Israel: Sunday 07:15 runs.
    key, _due, _late = api.due_occurrence(daily, datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    assert key.startswith("2026-12-20T07:15")
    # A Friday evening schedule never fires for him.
    evening = _schedule(ELAD, at="18:00")
    assert api.due_occurrence(evening, datetime(2026, 12, 18, 17, 0, tzinfo=UTC)) is None


def test_his_weekly_run_is_sunday_morning(lanes):
    from tce.api.routers import content_runs as api

    seed = _seed()
    weekly = _schedule(ELAD, cadence="weekly", at="07:30", weekday=seed.WEEKLY_WEEKDAY)
    key, _due, _late = api.due_occurrence(weekly, datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    assert key.startswith("2026-12-20T07:30")


def test_shabbat_never_touches_anyone_else(lanes):
    from tce.api.routers import content_runs as api

    saturday = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    for ws in (CHRIS, uuid.uuid4()):
        assert api.due_occurrence(_schedule(ws), saturday) is not None


# --------------------------------------------------------------------------- news anchors


def _anchor_kinds() -> dict[str, str]:
    text = (ROOT / "docs" / "news-anchors-reset-coach.md").read_text(encoding="utf-8")
    kinds: dict[str, str] = {}
    kind = None
    for line in text.splitlines():
        if line.startswith("## "):
            kind = line[3:].strip()
        elif line.startswith("- ") and kind:
            kinds[line[2:].strip()] = kind
    return kinds


def test_every_anchor_is_citable_with_the_same_kind():
    facts = {term: k for k, term, _lesson in _seed().STANDING_FACTS}
    kinds = _anchor_kinds()
    assert kinds and set(kinds) <= set(facts)
    assert all(facts[term] == kind for term, kind in kinds.items())


def test_no_standing_fact_anchor_twice_once_spelled_the_same_way():
    # 17-Dec: the live --apply refused "high-protein" next to "high protein": the store
    # normalizes a term before it checks for doubles, so a hyphen twin is the same anchor.
    from tce.news.standing import normalize_term

    terms = [f"{k}:{normalize_term(term)}" for k, term, _lesson in _seed().STANDING_FACTS]
    assert sorted({t for t in terms if terms.count(t) > 1}) == []
    anchors = [normalize_term(term) for term in _anchor_kinds()]
    assert sorted({t for t in anchors if anchors.count(t) > 1}) == []


def test_no_broad_word_and_nothing_about_bodies_or_drugs_is_an_anchor():
    kinds = _anchor_kinds()
    strong = {t for t, k in kinds.items() if k == "client_solution"}
    assert not strong & {"diet", "food", "drink", "drinks", "protein", "healthy", "coffee", "menu", "snack"}
    assert not set(kinds) & {"weight", "weight loss", "obesity", "obese", "fat", "ozempic", "wegovy", "glp-1",
                             "diabetes", "starbucks", "dunkin"}


def _anchors() -> list:
    return [SimpleNamespace(kind=kind, term=term, id=None, weight=1.0) for term, kind in _anchor_kinds().items()]


@pytest.mark.parametrize("headline", [
    # 17-Dec feed probe: the kinds of items his lane is for.
    "Starbucks' new holiday Frappuccino comes topped with a festive cookie shaped like a bow",
    "Dunkin' adding banana drinks, protein coffees to Florida winter menus",
    "We Asked 3 Dietitians Which Frozen Chicken Nuggets They'd Buy",
    "Why Kirkland protein bars may be better off left on the shelf",
    "10 fast food items you can order on a diet and 10 to never eat",
    "High protein pizza bowl with cottage cheese",
])
def test_food_and_drink_stories_are_his_news(headline):
    from tce.news import matcher

    assert matcher.match_item(title=headline, anchors=_anchors()).matched


@pytest.mark.parametrize("headline", [
    "Wegovy pill approved for weight loss in adults",
    "3 Restaurant Stocks for 2027 as Diners Look for Better Value at Meals",
    "Coffee prices hit a record as drought hits Brazil",
    "Countryfile star shares emotional message after cancer battle",
])
def test_drugs_money_and_tragedy_stay_out(headline):
    from tce.news import matcher

    assert not matcher.match_item(title=headline, anchors=_anchors()).matched


def test_his_bing_feeds_are_date_ordered():
    seed = _seed()
    bing = [url for _name, url, *_rest in seed.FEEDS if "bing.com" in url]
    assert bing and all("sortbydate" in url for url in bing)
    assert len({url for _name, url, *_rest in seed.FEEDS}) == len(seed.FEEDS)


# --------------------------------------------------------------------------- seed


def test_elad_seed_validates():
    seed = _seed()
    seed.validate_all()
    items = seed.lane_items()
    assert {i.kind for i in items} == {"curated_clip", "story_seed"}
    clips = [i for i in items if i.kind == "curated_clip"]
    assert len(clips) >= 30
    assert all(i.url.startswith("https://en.wikipedia.org/wiki/") for i in clips)
    assert all(i.lesson.rstrip().endswith("?") for i in items if i.kind == "story_seed")
    assert len({i.key for i in items}) == len(items)
    assert seed.TIMEZONE == "Asia/Jerusalem"
    assert seed.WEEKLY_WEEKDAY == 6 and seed.VIDEOS_PER_WEEK == 5
    assert seed.ELAD_WORKSPACE == str(ELAD)


def _public_seed_text(seed) -> str:
    """Everything of the seed that can reach a script: pages, prompts, standing facts."""
    text = " ".join(f"{t} {lesson}" for _k, t, _u, lesson in seed.PAGES)
    text += " " + " ".join(q for _k, q in seed.STORY_SEEDS)
    text += " " + " ".join(lesson for _k, _t, lesson in seed.STANDING_FACTS)
    return text


def test_his_seed_breaks_no_guard():
    """17-Dec guards: never a client's name, weight or health details; nothing about money,
    prices or legal matters; Meta's and TikTok's weight-loss rules."""
    seed = _seed()
    text = _public_seed_text(seed)
    low = text.lower()
    for word in ("ozempic", "wegovy", "glp-1", "diabetes", "disease", "medication", "lawyer", "lawsuit", "legal",
                 "court", "price", "prices", "$", "shekel", "overweight", "obese", "before and after", "ziv",
                 "kivi", "angel"):
        assert word not in low, word
    assert lane_profile.weight_ads_hit(text) is None
    assert lane_packets._MONEY.search(text) is None
    assert "\u2014" not in text and "\u2013" not in text and "--" not in text
    # A client is never named: the prompts speak of "people" and "someone", and the only
    # capitalized words inside a sentence are "I" and the diets he tried.
    for _key, question in seed.STORY_SEEDS:
        for sentence in re.split(r"(?<=[.?!])\s+", question):
            inner = re.findall(r"\b[A-Z][a-z]*\b", " ".join(sentence.split()[1:]))
            assert set(inner) <= {"I", "Monday", "Atkins"}, (question, inner)


def test_his_public_voice_lines_break_no_guard():
    sql = (ROOT / "scripts" / "seed_elad_profiles.sql").read_text(encoding="utf-8")
    samples = sql[sql.index('"phrases"'):sql.index('"avoided_words"')]
    assert lane_profile.weight_ads_hit(samples) is None and lane_packets._MONEY.search(samples) is None
    assert "596ad561-0e7f-4cff-aeaf-f3f21c66f5b0" in sql
    profiles = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    assert "\u2014" not in profiles and "\u2013" not in profiles


def test_the_guards_are_in_his_prompts_brief_and_strategy():
    seed = _seed()
    brief = (ROOT / "deploy" / "voice-seat" / "tce-elad-brief.md").read_text(encoding="utf-8")
    for text in (lane_profile.RESET_COACH_SYSTEM_PROMPT, lane_profile.RESET_COACH_WRITER_PROMPT,
                 seed.STRATEGY_MD, brief):
        low = " ".join(text.lower().split())
        assert "client's name, weight" in low, text[:60]
        assert "overweight or fat" in low
        assert "before and after" in low
        assert "scale" in low
        assert "money" in low and "legal" in low
        assert "weight-loss drug" in low or "weight-loss drugs" in low
