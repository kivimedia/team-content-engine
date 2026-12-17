"""Israel Home For You (IH4U), 17-Dec-2026: Joanne's and Malki's lane profiles.

`ih4u_joanne` (French) and `ih4u_malki` (Hebrew): three story-seed lanes each, the
pillars of their 7-Dec plan as they approved and corrected it. Three lanes share one
evidence kind, so a seed names its lane in its source meta ("lane") and the lane check,
the lane of a topic and its "why this is yours" read that tag. Every other profile has
one kind per lane and behaves as before (checked below). Synthetic workspace ids.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tce.editorial import idea_lane, lane_packets, lane_profile, lineup
from tce.settings import settings

JOANNE = uuid.UUID("0a1e0000-0000-4000-8000-00000000f001")
MALKI = uuid.UUID("0a1e0000-0000-4000-8000-00000000f002")
CHRIS = uuid.UUID("f34e9762-6b7f-4399-afcf-b674db1e28f5")
ROOT = Path(__file__).resolve().parents[2]

JOANNE_LANES = ["joanne_decision", "joanne_why_alyah", "joanne_questions"]
MALKI_LANES = ["malki_buying_steps", "malki_projects", "malki_after_keys"]


@pytest.fixture
def lanes(monkeypatch):
    monkeypatch.setattr(
        settings,
        "workspace_lane_profiles",
        f"{JOANNE}:ih4u_joanne,{MALKI}:ih4u_malki,{CHRIS}:clown_poet",
        raising=False,
    )
    monkeypatch.setattr(settings, "workspace_languages", f"{JOANNE}:fr,{MALKI}:he", raising=False)


def _seed():
    spec = importlib.util.spec_from_file_location("seed_ih4u_lanes", ROOT / "scripts" / "seed_ih4u_lanes.py")
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    return seed


def _clean(phrases: list[str], interviewer: str) -> dict:
    return {
        "bullets": ["un", "deux", "trois", "quatre", "cinq"],
        "script_phrases": phrases,
        "facebook_post": " ".join(p for p in phrases if not p.startswith("[")),
        "interviewer_prompt": interviewer,
        "hook_options": [{"id": f"h{i}", "text": phrases[0]} for i in range(1, 4)],
    }


JOANNE_SCRIPT = [
    "Beaucoup de familles françaises hésitent avant de dire oui.",
    "Où en était cette famille au début ?",
    "Qu'est-ce qui la faisait hésiter ?",
    "[votre histoire ici]",
    "Le oui ne vient pas en un jour.",
    "C'est un chemin que chaque famille fait elle-même.",
]
JOANNE_ASK = "Quelle famille avez-vous accompagnée, et à quel moment le oui est-il venu ?"

MALKI_SCRIPT = [
    "הצעד הראשון הוא חשבון בנק בישראל.",
    "למה דווקא הוא קודם?",
    "מה משפחות מצרפת שואלות אותי עליו?",
    "[הסיפור שלך כאן]",
    "צעד נכון בהתחלה חוסך הרבה בהמשך.",
]
MALKI_ASK = "איזה לקוח פתח חשבון לפני הכול, ומה זה חסך לו?"


# --------------------------------------------------------------------------- profiles


def test_each_gets_her_profile_and_chris_keeps_his(lanes):
    assert lane_profile.profile_for(JOANNE).name == "ih4u_joanne"
    assert lane_profile.profile_for(JOANNE).lane_keys == JOANNE_LANES
    assert lane_profile.profile_for(MALKI).name == "ih4u_malki"
    assert lane_profile.profile_for(MALKI).lane_keys == MALKI_LANES
    assert lane_profile.profile_for(CHRIS).name == "clown_poet"


def test_lane_keys_stay_unique_across_profiles():
    keys = [k for p in lane_profile.PROFILES.values() for k in p.lane_keys]
    assert len(keys) == len(set(keys))
    assert lane_profile.profile_for_lane("joanne_questions").name == "ih4u_joanne"
    assert lane_profile.profile_for_lane("malki_projects").name == "ih4u_malki"


def test_their_lanes_are_their_pillars_with_a_writer_rule_each():
    for profile in (lane_profile.IH4U_JOANNE, lane_profile.IH4U_MALKI):
        assert profile.shared_kinds == frozenset({"story_seed"})
        assert profile.evergreen_kinds == ("story_seed",)
        assert profile.videos_per_week == 3
        assert profile.code_checks == frozenset()
        for lane in profile.lanes:
            assert lane.source_kind == "story_seed" and lane.target == 5
            assert lane.key in lane_packets._LANE_RULES
            assert lineup.LANE_LABELS[lane.key] == lane.label
    assert [lane.label for lane in lane_profile.IH4U_JOANNE.lanes] == [
        "La décision", "Pourquoi l'Alyah, et pourquoi maintenant", "Les questions des familles françaises",
    ]
    assert [lane.label for lane in lane_profile.IH4U_MALKI.lanes] == [
        "תהליך הרכישה בישראל, צעד אחר צעד", "הפרויקטים שמשפחות מצרפת אוהבות", "אחרי המפתח: הלקוחות שלנו בישראל",
    ]
    assert lane_profile.IH4U_JOANNE.story_slot == "[votre histoire ici]"
    assert lane_profile.IH4U_MALKI.story_slot == lane_packets.SLOT


def test_other_profiles_share_no_kind_and_read_as_before():
    for profile in lane_profile.PROFILES.values():
        if profile.name.startswith("ih4u_"):
            continue
        assert profile.shared_kinds == frozenset(), profile.name
        assert "\"lane\" field" not in profile.lanes_prompt(10)
        for lane in profile.lanes:
            # Untagged citations still name their lane by kind alone.
            assert profile.lane_for_kind(lane.source_kind) is lane
            assert profile.owns(lane, lane.source_kind, None)
    assert "\"lane\" field" in lane_profile.IH4U_MALKI.lanes_prompt(15)


# --------------------------------------------------------------------------- lane check


def test_a_seed_counts_only_for_the_lane_it_names():
    p = lane_profile.IH4U_JOANNE
    raw = {"lane": "joanne_questions", "title": "Et la sécurité ?", "lesson": "x", "public_angle": "y"}
    assert lane_profile.lane_check(p, raw, ["story_seed"], ["joanne_questions"]) is None
    other = lane_profile.lane_check(p, raw, ["story_seed"], ["joanne_decision"])
    assert other is not None and other[1] == "lane_evidence"
    mixed = lane_profile.lane_check(p, raw, ["story_seed", "story_seed"], ["joanne_questions", "joanne_decision"])
    assert mixed is not None and mixed[1] == "lane_evidence"
    untagged = lane_profile.lane_check(p, raw, ["story_seed"], [None])
    assert untagged is not None and untagged[1] == "lane_evidence"


def test_lane_for_kind_needs_the_tag_for_a_shared_kind():
    p = lane_profile.IH4U_MALKI
    assert p.lane_for_kind("story_seed", "malki_projects").key == "malki_projects"
    assert p.lane_for_kind("story_seed") is None
    assert p.lane_for_kind("story_seed", "joanne_decision") is None
    assert not p.owns(p.lane("malki_projects"), "story_seed", "malki_after_keys")


def test_the_unpublished_project_is_never_an_idea():
    raw = {"lane": "malki_projects", "title": "אשדוד, העיר שמשפחות מצרפת אוהבות",
           "lesson": "הפרויקט רובע ישראל", "public_angle": "y"}
    hit = lane_profile.lane_check(lane_profile.IH4U_MALKI, raw, ["story_seed"], ["malki_projects"])
    assert hit is not None and hit[:2] == ("safe_subject", "never_say")
    raw_fr = {"lane": "joanne_why_alyah", "title": "Le projet Ahim Israël", "lesson": "x", "public_angle": "y"}
    hit = lane_profile.lane_check(lane_profile.IH4U_JOANNE, raw_fr, ["story_seed"], ["joanne_why_alyah"])
    assert hit is not None and hit[1] == "never_say"
    city = dict(raw, lesson="למה משפחות מצרפת אוהבות את אשדוד")
    assert lane_profile.lane_check(lane_profile.IH4U_MALKI, city, ["story_seed"], ["malki_projects"]) is None


def test_her_prompt_never_narrates_her_memory():
    raw = {"lane": "joanne_decision", "title": "Je me souviens de cette famille", "lesson": "x",
           "public_angle": "y"}
    hit = lane_profile.lane_check(lane_profile.IH4U_JOANNE, raw, ["story_seed"], ["joanne_decision"])
    assert hit is not None and hit[:2] == ("no_invented_memory", "invented_memory")


# --------------------------------------------------------------------------- scripts


def test_joanne_script_needs_her_french_slot():
    assert lane_packets.lane_errors(_clean(JOANNE_SCRIPT, JOANNE_ASK), "joanne_decision") == []
    no_slot = [p if not p.startswith("[") else "Chaque famille est différente." for p in JOANNE_SCRIPT]
    errors = lane_packets.lane_errors(_clean(no_slot, JOANNE_ASK), "joanne_decision")
    assert any("exactly one line [votre histoire ici]" in e for e in errors)


def test_joanne_script_never_tells_her_memory():
    told = [*JOANNE_SCRIPT[:-1], "J'ai accompagné une famille de Lyon l'an dernier."]
    errors = lane_packets.lane_errors(_clean(told, JOANNE_ASK), "joanne_why_alyah")
    assert any(e.startswith("narrates an event as her") for e in errors)


def test_malki_script_needs_her_hebrew_slot_and_questions():
    assert lane_packets.lane_errors(_clean(MALKI_SCRIPT, MALKI_ASK), "malki_buying_steps") == []
    flat = [p for p in MALKI_SCRIPT if "?" not in p]
    errors = lane_packets.lane_errors(_clean(flat, "ספרי על לקוח"), "malki_buying_steps")
    assert "a malki_buying_steps script is built from questions: at least two lines ask" in errors
    assert "interviewer_prompt must be the memory question she answers" in errors


def test_prices_are_her_subject_but_the_project_never_is():
    priced = [*MALKI_SCRIPT[:-1], "דירות 4 חדרים מתחילות ב-2,100,000 ₪."]
    assert lane_packets.lane_errors(_clean(priced, MALKI_ASK), "malki_projects") == []
    named = [*MALKI_SCRIPT[:-1], "הפרויקט אחים ישראל באשדוד."]
    errors = lane_packets.lane_errors(_clean(named, MALKI_ASK), "malki_projects")
    assert "names 'אחים ישראל', which must never be published" in errors


def test_writer_prompts_are_theirs():
    fr = lane_packets.system_prompt("joanne_decision", None)
    assert "THIS IDEA'S LANE: joanne_decision" in fr and "French" in fr
    assert "never a rabbi" in fr.lower()
    he = lane_packets.system_prompt("malki_projects", None)
    assert "THIS IDEA'S LANE: malki_projects" in he and "Hebrew" in he
    assert "checks them before each shoot" in he
    assert "Fire Guy" not in he and "typewriter" not in he


# --------------------------------------------------------------------------- research, tabs, topics


def test_they_ask_research_by_their_lanes(lanes):
    assert idea_lane.kinds_for(JOANNE) == ("any", *JOANNE_LANES)
    assert idea_lane.kinds_for(MALKI) == ("any", *MALKI_LANES)
    for key in (*JOANNE_LANES, *MALKI_LANES):
        assert idea_lane.KIND_SOURCES[key] == ("story_seed",)
        assert key in idea_lane.EVERGREEN_KINDS


def test_a_find_by_lane_reads_only_that_lanes_seeds(lanes):
    clause = idea_lane.lane_tag_filter(MALKI, "malki_projects")
    assert clause is not None
    assert "malki_projects" in str(clause.compile(compile_kwargs={"literal_binds": True}))
    assert idea_lane.lane_tag_filter(MALKI, "any") is None
    assert idea_lane.lane_tag_filter(CHRIS, "parent_artist") is None


def test_their_topics_tabs_are_their_lanes(lanes):
    from tce.editorial import inbox

    keys, labels = inbox.filters_for(JOANNE, owner=False)
    assert keys == ("best", *JOANNE_LANES, "later", "away")
    assert labels["joanne_decision"] == "La décision"
    keys, labels = inbox.filters_for(MALKI, owner=False)
    assert keys == ("best", *MALKI_LANES, "later", "away")
    assert labels["malki_after_keys"] == "אחרי המפתח: הלקוחות שלנו בישראל"


def _idea(ws: uuid.UUID, tag: str | None, **kw):
    cite = {"source_kind": "story_seed", **({"lane": tag} if tag else {})}
    base = dict(
        workspace_id=ws, title="t", audience="both", lesson="l", public_angle="a",
        freshness_role="evergreen", citations_private=[cite],
        reasons_to_care=[], public_safety_notes="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_a_topic_lands_in_the_lane_its_seed_names(lanes):
    assert lineup.lane_for(_idea(JOANNE, "joanne_questions")) == "joanne_questions"
    assert lineup.lane_for(_idea(MALKI, "malki_after_keys")) == "malki_after_keys"
    assert lineup.lane_for(_idea(MALKI, None)) == "other"


def test_their_ideas_reach_topics_in_their_language(lanes):
    from tce.editorial import briefs

    fr = briefs.seed_brief(_idea(JOANNE, "joanne_why_alyah"))
    assert fr["why_this_is_yours"] == (
        "Le lien avec vous : votre pilier « Pourquoi l'Alyah, et pourquoi maintenant »."
    )
    assert briefs.is_inbox_eligible(fr)
    he = briefs.seed_brief(_idea(MALKI, "malki_projects"))
    assert he["why_this_is_yours"] == "הקשר אליך: עמוד התווך שלך, הפרויקטים שמשפחות מצרפת אוהבות."
    assert briefs.is_inbox_eligible(he)


def test_their_anchors_file_holds_no_terms():
    from tce.news.anchors import parse_curated_file

    assert parse_curated_file(ROOT / "docs" / "news-anchors-ih4u.md") == []


# --------------------------------------------------------------------------- the seed script


@pytest.mark.parametrize("who", ["joanne", "malki"])
def test_seed_script_holds_fifteen_approved_ideas(who):
    seed = _seed()
    seed.validate_all(who)
    items = seed.lane_items(who)
    assert len(items) == 15
    assert len({i.key for i in items}) == 15
    profile = lane_profile.PROFILES[seed.WHO[who]["profile"]]
    for lane in profile.lane_keys:
        assert sum(1 for i in items if i.meta["lane"] == lane) == 5
    for item in items:
        assert item.kind == "story_seed"
        assert item.language == ("fr" if who == "joanne" else "he")
        assert item.lesson.rstrip().endswith("?")
    assert seed.WHO[who]["strategy"].startswith("<!-- tce-strategy: replace -->")


def test_seed_script_keeps_their_corrections():
    seed = _seed()
    joanne = " ".join(f"{i.title} {i.lesson}" for i in seed.lane_items("joanne")).lower()
    assert "nos enfants nous ont tirés vers israël" in joanne
    assert "rabbin" not in joanne and "rabbi " not in joanne
    malki = seed.lane_items("malki")
    text = " ".join(f"{i.title} {i.lesson}" for i in malki)
    assert "נתניה" not in text and "Netanya" not in text
    for name in lane_profile.IH4U_NEVER_SAY:
        assert name.casefold() not in text.casefold()
    projects = [i for i in malki if i.meta["lane"] == "malki_projects"]
    assert projects and all(i.meta.get("check_before_shoot") for i in projects)
    assert any(i.meta.get("record_first") for i in malki)


def test_seed_script_schedule_is_jerusalem_weekly(capsys):
    seed = _seed()
    seed.print_live_steps(str(JOANNE))
    out = capsys.readouterr().out
    assert '"timezone":"Asia/Jerusalem"' in out and "weekly-content" in out
    assert "daily-evidence" not in out.replace("No daily-evidence schedule", "")
    assert seed.VIDEOS_PER_WEEK == 3
