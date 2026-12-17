"""The Ashdod project a developer asked IH4U not to publish is never named (17-Dec, T-29855).

Malki, 14-Dec: Ashdod the city may be named; the Ahim Israel quarter project never, in French
or Hebrew. Checked in code on a new idea, a script and an approved idea being loaded.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tce.editorial import lane_packets, lane_profile

ROOT = Path(__file__).resolve().parents[2]
FR, HE = lane_profile.FAMILY_HOME_FR, lane_profile.FAMILY_HOME_HE


def _loader():
    spec = importlib.util.spec_from_file_location(
        "seed_pillar_ideas_never_say", ROOT / "scripts" / "seed_pillar_ideas.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _data() -> dict:
    lengths = ["short", "medium", "regular"]
    return {
        "workspace": "0f0f0f0f-0000-4000-8000-000000000002", "profile": "family_home_he",
        "language": "he", "author": "test", "approved": "אושר", "story_word": "ספרי: ",
        "videos_per_week": 3, "strategy": "<!-- tce-strategy: replace -->\n# x",
        "why": {"1": "א", "2": "ב", "3": "ג"},
        "ideas": [
            {"key": f"i{p}{n}", "pillar": p, "length": lengths[n], "title": f"רעיון {p}.{n}",
             "lesson": "אשדוד: העיר שהצרפתים אוהבים.", "question": "איזו משפחה?"}
            for p in (1, 2, 3) for n in range(3)
        ],
        "prompts": [{"key": f"q{p}", "pillar": p, "question": f"מה הן מחפשות {p}?"} for p in (1, 2, 3)],
    }


def _clean(phrases: list[str]) -> dict:
    return {
        "bullets": ["un", "deux", "trois", "quatre", "cinq"], "script_phrases": phrases,
        "facebook_post": "Un couple avance à son rythme.",
        "interviewer_prompt": "Quelle famille vous a marquée ?",
        "hook_options": [{"id": f"h{i}", "text": phrases[0]} for i in range(1, 4)],
    }


def test_both_of_them_carry_the_name_and_nobody_else_does():
    for profile in (FR, HE):
        assert "Ahim Israel" in profile.never_say and "אחים ישראל" in profile.never_say
    others = [p for p in lane_profile.PROFILES.values() if p not in (FR, HE)]
    assert others and all(p.never_say == () for p in others)


@pytest.mark.parametrize("profile,lane,title", [
    (HE, "homes_they_love", "רובע האחים ישראל באשדוד: הפרויקט החדש"),
    (FR, "family_decision", "Le quartier Ahim Israël à Ashdod"),
    (HE, "homes_they_love", "ahim israel, the new project"),
])
def test_a_new_idea_that_names_the_project_is_refused(profile, lane, title):
    kind = profile.lane(lane).source_kind
    raw = {"lane": lane, "title": title, "lesson": "x", "public_angle": "y"}
    hit = lane_profile.lane_check(profile, raw, [kind])
    assert hit is not None and hit[:2] == ("safe_subject", "never_say")


def test_ashdod_the_city_is_still_fine():
    raw = {"lane": "homes_they_love", "title": "אשדוד: העיר שהצרפתים אוהבים", "lesson": "x",
           "public_angle": "y"}
    assert lane_profile.lane_check(HE, raw, ["pillar_two"]) is None


def test_a_script_that_names_the_project_is_refused():
    bad = _clean(["On parle d'Ashdod.", "Le projet Ahim Israel est magnifique.", "Et on avance."])
    assert any(e.startswith("names 'Ahim Israel'") for e in lane_packets.lane_errors(bad, "family_decision"))
    ok = _clean(["On parle d'Ashdod.", "La ville que les familles aiment.", "Et on avance."])
    assert not any(e.startswith("names ") for e in lane_packets.lane_errors(ok, "family_decision"))


def test_another_workspace_may_say_the_words():
    clean = _clean(["Ahim Israel.", "Deux.", "Trois."])
    assert not any(e.startswith("names ") for e in lane_packets.lane_errors(clean, "teaching"))


def test_the_loader_refuses_an_approved_idea_that_names_it_but_not_her_note():
    seed = _loader()
    data = _data()
    data["ideas"][3]["note"] = "לא להזכיר את רובע האחים ישראל: היזם ביקש לא לפרסם אותו."
    seed.check(data)
    data["ideas"][3]["lesson"] = "מלכי מספרת על רובע האחים ישראל."
    with pytest.raises(SystemExit, match="must never be published"):
        seed.check(data)
