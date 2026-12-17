"""Two people of one company, three approved pillars each (17-Dec-2026).

`family_home_fr` films in French, `family_home_he` in Hebrew. Their lanes are the pillars
each approved in her own document, every idea carries a planned length she can filter by,
and both may record without a script. Synthetic data: no client text is in this repository.
"""

from __future__ import annotations

import importlib.util
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tce.api import dashboard, private_access
from tce.editorial import briefs, idea_lane, inbox, lane_packets, lane_profile, lineup, recording_length
from tce.models.workspace_context import WorkspaceStrategy
from tce.settings import settings

FR = uuid.UUID("0f0f0f0f-0000-4000-8000-000000000001")
HE = uuid.UUID("0f0f0f0f-0000-4000-8000-000000000002")
DEMO = uuid.UUID("6e9faea3-412b-4839-90e7-77b67f654808")
ROOT = Path(__file__).resolve().parents[2]
SLOT_FR, SLOT_HE = "[votre histoire ici]", "[הסיפור שלך כאן]"


@pytest.fixture
def lanes(monkeypatch):
    monkeypatch.setattr(settings, "workspace_lane_profiles",
                        f"{FR}:family_home_fr,{HE}:family_home_he,{DEMO}:wedding_coach", raising=False)
    monkeypatch.setattr(settings, "workspace_languages", f"{FR}:fr,{HE}:he", raising=False)


def _loader():
    spec = importlib.util.spec_from_file_location("seed_pillar_ideas", ROOT / "scripts" / "seed_pillar_ideas.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _data(ws=FR, profile="family_home_fr", language="fr") -> dict:
    lengths = ["short", "medium", "regular"]
    return {
        "workspace": str(ws), "profile": profile, "language": language, "author": "test",
        "approved": "Validé", "story_word": "À vous de raconter : ", "videos_per_week": 3,
        "strategy": "<!-- tce-strategy: replace -->\n# x",
        "why": {"1": "un", "2": "deux", "3": "trois"},
        "ideas": [
            {"key": f"i{p}{n}", "pillar": p, "length": lengths[n], "title": f"Idée {p}.{n}",
             "lesson": f"Ce que dit la vidéo {p}.{n}.", "question": "Quelle famille ?",
             **({"first_week": 1} if n == 1 else {})}
            for p in (1, 2, 3) for n in range(3)
        ],
        "prompts": [{"key": f"q{p}", "pillar": p, "question": f"Que cherchent-elles {p} ?"} for p in (1, 2, 3)],
    }


def _idea(ws=FR, kind="pillar_one", length="medium", **kw):
    row = dict(
        workspace_id=ws, id=uuid.uuid4(), title="Quand l'un est prêt", lesson="x", public_angle="y",
        reasons_to_care=["Quelle famille ?"], editor_notes=None, moment_ids=["m1"],
        citations_private=[{"moment_id": "m1", "source_kind": kind, "excerpt_private": "texte"}],
        gates={"_video_format": length} if length else {}, freshness_role="evergreen", audience="both",
        public_safety_notes=None,
    )
    row.update(kw)
    return SimpleNamespace(**row)


def _clean(phrases: list[str], interviewer: str = "Quelle famille vous a marquée ?") -> dict:
    return {
        "bullets": ["un", "deux", "trois", "quatre", "cinq"], "script_phrases": phrases,
        "facebook_post": "Un couple avance à son rythme.", "interviewer_prompt": interviewer,
        "hook_options": [{"id": f"h{i}", "text": phrases[0]} for i in range(1, 4)],
    }


# --------------------------------------------------------------- the lanes


def test_each_person_gets_her_own_pillars(lanes):
    assert lane_profile.profile_for(FR).lane_keys == [
        "family_decision", "why_israel_now", "family_questions", "her_ideas_fr"]
    assert lane_profile.profile_for(HE).lane_keys == [
        "buying_steps", "homes_they_love", "after_the_keys", "her_ideas_he"]
    for profile in (lane_profile.FAMILY_HOME_FR, lane_profile.FAMILY_HOME_HE):
        assert [lane.source_kind for lane in profile.lanes] == [
            "pillar_one", "pillar_two", "pillar_three", "spoken_idea"]
        for lane in profile.lanes:
            assert lane.key in lane_packets._LANE_RULES
            assert lineup.LANE_LABELS[lane.key] == lane.label


def test_a_lane_is_read_off_the_pillar_and_her_own_idea_has_one(lanes):
    assert lineup.lane_for(_idea(kind="pillar_two")) == "why_israel_now"
    assert lineup.lane_for(_idea(HE, "pillar_three")) == "after_the_keys"
    assert lineup.lane_for(_idea(HE, "spoken_idea")) == "her_ideas_he"
    raw = {"lane": "her_ideas_fr", "title": "Une idée", "lesson": "x", "public_angle": "y"}
    assert lane_profile.lane_check(lane_profile.FAMILY_HOME_FR, raw, ["spoken_idea"]) is None


def test_an_idea_never_narrates_her_memory():
    raw = {"lane": "family_decision", "title": "Je me souviens d'une famille", "lesson": "x", "public_angle": "y"}
    hit = lane_profile.lane_check(lane_profile.FAMILY_HOME_FR, raw, ["pillar_one"])
    assert hit is not None and hit[1] == "invented_memory"


def test_topics_tabs_are_the_pillars_in_her_language(lanes):
    keys, labels = inbox.filters_for(FR, owner=False)
    assert keys == ("best", "family_decision", "why_israel_now", "family_questions", "her_ideas_fr", "later", "away")
    assert labels["family_decision"] == "La décision"
    assert inbox.filters_for(HE, owner=False)[1]["buying_steps"] == "הרכישה, צעד אחר צעד"


def test_her_card_says_which_pillar_and_not_her_own_title_twice(lanes):
    idea = _idea()
    why = briefs.seed_brief(idea)["why_this_is_yours"]
    assert why == "Le lien avec vous : votre pilier « La décision ». Quelle famille ?"
    assert "עמוד התווך שלך" in briefs.seed_brief(_idea(HE))["why_this_is_yours"]
    idea.citations_private[0]["source_title"] = idea.title
    assert inbox._provenance(idea) == ""


def test_more_ideas_never_goes_to_the_web(lanes):
    assert idea_lane.resolve_kind(FR, "any") == idea_lane.ALL_PILLARS
    assert idea_lane.resolve_kind(HE, "news") == idea_lane.ALL_PILLARS
    assert idea_lane.resolve_kind(FR, "family_decision") == "family_decision"
    assert idea_lane.resolve_kind(DEMO, "any") == "any"
    assert idea_lane.ALL_PILLARS not in idea_lane.kinds_for(DEMO)
    assert idea_lane.KIND_SOURCES[idea_lane.ALL_PILLARS] == lane_profile.PILLAR_KINDS


# --------------------------------------------------------------- the scripts


def test_the_writer_gets_her_language_her_rule_and_the_length(lanes):
    system = lane_packets.system_prompt("buying_steps", SimpleNamespace(name="Dana", voice_block=lambda: "VOICE"))
    assert "Every public word is in Hebrew" in system and "for Dana," in system and "{" not in system.split("VOICE")[0]
    prompt = lane_packets.build_prompt(_idea(length="regular"), "family_decision")
    assert "LENGTH: REGULAR VIDEO" in prompt and SLOT_FR in prompt
    assert "LENGTH: SHORT VIDEO" in lane_packets.build_prompt(_idea(length="short"), "family_decision")
    assert "LENGTH" not in lane_packets.build_prompt(_idea(length=None), "family_decision")


def test_a_script_holds_its_length_and_one_story_line():
    line = "Chacun avance à son rythme vers le même projet."  # 9 words
    medium = _clean([line] * 6 + [SLOT_FR] + [line] * 6)
    assert lane_packets.lane_errors(medium, "family_decision") == []
    assert lane_packets.length_errors(medium, "family_decision", "medium") == []
    assert lane_packets.length_errors(medium, "family_decision", "regular")[0].startswith(
        "a regular script needs 190-400 spoken words, got 108")
    assert any("has no" in e for e in lane_packets.length_errors(medium, "family_decision", "short"))
    assert any("exactly one line" in e for e in lane_packets.length_errors(
        _clean([line] * 12), "family_decision", "medium"))


@pytest.mark.parametrize("text,bad", [
    ("Des appartements à partir de 1,3 million de shekels.", True),
    ("Une remise de 500 000 ₪ cette semaine.", True),
    ("Un taux de 4,5 % sur vingt ans.", True),
    ("דירות החל מ-1.3 מיליון שקל.", True),
    ("הנחה של 500 אלף ₪ לקונים.", True),
    ("חצי מיליון שקל פחות.", True),
    ("Le prix n'est pas la première question.", False),
    ("המחיר הוא לא השאלה הראשונה.", False),
    ("עשר דקות הליכה מהים.", False),
    ("Un immeuble de 10 étages face à la mer.", False),
    ("À 10 minutes à pied de la mer.", False),
])
def test_a_script_never_states_a_figure(text, bad):
    clean = _clean(["On en parle simplement.", text, "Et on avance."])
    hit = [e for e in lane_packets.lane_errors(clean, "homes_they_love") if e.startswith("states a figure")]
    assert bool(hit) is bad


def test_her_story_is_never_written_for_her():
    told = _clean(["Un jour, j'ai accompagné une famille.", "Elle hésitait.", "Elle a dit oui."])
    assert any(e.startswith("narrates an event as her") for e in lane_packets.lane_errors(told, "family_decision"))
    he = _clean(["אני זוכרת משפחה אחת.", "הם התלבטו.", "ואז הם אמרו כן."], "איזו משפחה זכורה לך?")
    assert any(e.startswith("narrates an event as her") for e in lane_packets.lane_errors(he, "after_the_keys"))


def test_asking_what_they_wrote_to_her_is_not_a_call_to_action():
    ok = _clean(["דצמבר הוא זמן טוב להתחיל.", "מה כתבו לי מנהלי הבנקים?"], "מה כתבו לך?")
    assert lane_packets.lane_errors(ok, "buying_steps") == []
    ask = _clean(["דצמבר הוא זמן טוב להתחיל.", "כתבו לי ואחזור אליכם."], "מה כתבו לך?")
    assert any(e.startswith("no call to action") for e in lane_packets.lane_errors(ask, "buying_steps"))


# --------------------------------------------------------------- lengths on screen


def test_only_these_clients_see_a_length(lanes):
    assert lane_profile.planned_length(_idea(length="short")) == "short"
    assert lane_profile.planned_length(_idea(DEMO, "story_seed", "short")) == ""
    assert recording_length.recording_details(_idea(length="short"), None) == {
        "video_length": "short", "video_format": "short"}
    assert recording_length.recording_details(_idea(length=None), None)["video_length"] is None
    assert recording_length.recording_details(_idea(DEMO, "story_seed", "short"), None) == {"video_length": "regular"}
    assert '"short": ["Courte"' in dashboard._lengths_head(FR)
    assert dashboard._lengths_head(DEMO) == ""


def test_the_screen_shows_lengths_only_with_the_flag(tmp_path):
    js = (ROOT / "src" / "tce" / "api" / "workspace.js").read_text(encoding="utf-8")
    start = js.index("  var lengths = window.TCE_LENGTHS")
    body = js[start:js.index("  // Both forms use the same checked idea pipeline")]
    fn = js[js.index("  function recordingLength(item) {"):js.index("  function lengthControl(item, readOnly) {")]
    run = tmp_path / "t.js"
    run.write_text(
        "var window = JSON.parse(process.argv[2]);\n" + body + fn
        + "process.stdout.write(recordingLength({video_length: 'short'}));", encoding="utf-8")

    def out(flags: str) -> str:
        return subprocess.run(["node", str(run), flags], capture_output=True, text=True, encoding="utf-8").stdout

    assert out('{"TCE_SCOPED": true}') == ""
    assert "Courte" in out('{"TCE_SCOPED": true, "TCE_LENGTHS": {"short": ["Courte", "20 à 30 s"]}}')
    assert "Short" in out("{}")


def test_recording_without_a_script_is_theirs_and_nobody_elses(lanes):
    assert private_access.scoped_path_allowed("/record/solo", FR)
    assert private_access.scoped_path_allowed("/recording-solo.js", HE)
    assert not private_access.scoped_path_allowed("/record/solo", DEMO)
    assert not private_access.scoped_path_allowed("/record/solo", None)


# --------------------------------------------------------------- the loader


def test_the_loader_refuses_a_file_that_does_not_fit():
    seed = _loader()
    seed.check(_data())
    for change in ({"profile": "wedding_coach"}, {"strategy": "x"}):
        with pytest.raises(SystemExit):
            seed.check({**_data(), **change})
    bad = _data()
    bad["ideas"][0]["length"] = "endless"
    with pytest.raises(SystemExit):
        seed.check(bad)


def test_the_list_opens_with_one_idea_of_each_pillar():
    seed = _loader()
    top = seed.order(_data()["ideas"])[:3]
    assert [i["pillar"] for i in top] == [1, 2, 3] and all(i["first_week"] for i in top)


async def test_loading_twice_writes_once_and_topics_filter_by_length(lanes, editorial_sessionmaker):
    seed, data = _loader(), _data()
    async with editorial_sessionmaker() as db:
        await db.run_sync(lambda s: WorkspaceStrategy.__table__.create(s.get_bind(), checkfirst=True))
        await db.commit()
    async with editorial_sessionmaker() as db:
        first = await seed.write(db, data)
        await db.commit()
    assert first["topics"] == {"written": 9, "updated": 0, "kept": 0}
    async with editorial_sessionmaker() as db:
        again = await seed.write(db, data)
        await db.commit()
    assert again["topics"] == {"written": 0, "updated": 0, "kept": 9}
    assert again["evidence"]["written"] == again["evidence"]["revised"] == 0
    async with editorial_sessionmaker() as db:
        every = await inbox.list_topics(db, FR)
        assert every["total"] == 9 and every["withheld"] == 0
        assert [t["lane"] for t in every["topics"][:3]] == ["family_decision", "why_israel_now", "family_questions"]
        short = await inbox.list_topics(db, FR, video_formats=["short"])
        assert short["total"] == 3 and {t["video_length"] for t in short["topics"]} == {"short"}
        pillar = await inbox.list_topics(db, FR, filter_key="why_israel_now", video_formats=["regular"])
        assert [t["title"] for t in pillar["topics"]] == ["Idée 2.2"]
