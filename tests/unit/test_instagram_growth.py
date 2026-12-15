"""Client questions, went-wrong stories, calmer openings and the 3-second numbers (15-Dec-2026)."""

import json
import uuid
from types import SimpleNamespace

import pytest

from tce.editorial import lineup, packets, pitch_script_prompt, selector, spoken_hooks, voice
from tce.evidence import moments
from tce.hooks import hook_readbacks, opening_readback

OWNER = uuid.UUID("3e8c3f9c-0213-57cd-ab30-173d5700090f")
CLIENT = uuid.UUID("11111111-1111-5111-8111-111111111111")


@pytest.fixture(autouse=True)
def owner(monkeypatch):
    for module in (moments, selector.news_rules):
        monkeypatch.setattr(module, "owner_policy", lambda ws: ws == OWNER)
    monkeypatch.setattr(hook_readbacks, "owner_workspace_ids", lambda: {OWNER})
    monkeypatch.setattr(hook_readbacks.settings, "editor_default_workspace_id", str(OWNER))


# ---------------------------------------------------------------- calls become evidence


def test_only_the_owners_calls_are_read_for_questions():
    call = SimpleNamespace(source_kind=moments.FATHOM_KIND, workspace_id=OWNER)
    assert "CLIENT QUESTIONS" in moments.system_for(call) and "WENT WRONG" in moments.system_for(call)
    for other in (
        SimpleNamespace(source_kind=moments.GITHUB_KIND, workspace_id=OWNER),
        SimpleNamespace(source_kind=moments.FATHOM_KIND, workspace_id=CLIENT),
    ):
        assert moments.system_for(other) == moments.SYSTEM_PROMPT


def moment_fields(lesson, speaker):
    return {"lesson_summary": lesson, "speaker": speaker, "sensitivity_flags": []}


def test_a_question_is_somebody_elses_and_a_went_wrong_story_is_his():
    asked = moment_fields("Client question: How do I raise my price?", "Dana")
    assert moments.topic_shape_error(asked) is None
    assert asked["sensitivity_flags"] == ["customer_words"]
    assert moments.topic_shape_error(moment_fields("Client question: How?", "Ziv Raviv"))
    assert moments.topic_shape_error(moment_fields("Client question:  ", "Dana"))
    assert moments.topic_shape_error(moment_fields("Went wrong: the demo broke.", "Ziv Raviv")) is None
    assert moments.topic_shape_error(moment_fields("Went wrong: she was late.", "Dana"))
    assert moments.topic_shape_error(moment_fields("Quote the date first.", "Dana")) is None


# ---------------------------------------------------------------- evidence becomes topics


def pool_moment(lesson, call="a", workspace=OWNER):
    source = SimpleNamespace(
        id=call, workspace_id=workspace, source_kind="fathom_meeting", title="Call", meta={},
        occurred_at=None, version_hash="v", url_private=None, external_id=call,
    )
    moment = SimpleNamespace(
        id=uuid.uuid4(), lesson_summary=lesson, claim_type="paraphrased", speaker_confidence="high",
        translation_label=None, language_uncertain=False, sensitivity_flags=[], excerpt_private="x",
        span_start_s=1.0, span_end_s=2.0, code_refs=None, news_ref=None, speaker="x",
        context_private=None, source_version_hash="v",
    )
    return selector.PoolMoment(moment=moment, source=source, in_week=True)


def proposed(pms):
    return {
        "moment_ids": [pm.id for pm in pms],
        "title": "Say the price before the meeting ends",
        "lesson": "Give the number while the person is still with you.",
        "public_angle": "Show a quote page with the price line filled in.",
        "audience": "both",
        "gates": {g: {"pass": True, "reason": "fits"} for g in selector.REJECTION_GATES},
        "scores": {"owner_relevance": 4, "useful_lesson": 4, "support_strength": 4},
        "copywriting_lesson": False,
        "software_demo": False,
    }


def judge(pms):
    return selector.enforce_candidates([proposed(pms)], pms, {pm.id for pm in pms})


def test_a_client_question_needs_his_answer_and_counts_the_calls_it_came_up_on():
    ask = "Client question: When do I say the price?"
    answer = pool_moment("Say the price before the meeting ends.")
    accepted, rejected = judge([pool_moment(ask, "a"), pool_moment(ask, "b"), answer])
    assert not rejected
    assert accepted[0]["gates"]["_topic_shape"] == "client_question"
    assert accepted[0]["gates"]["_asked_on_calls"] == 2
    plain, _ = judge([answer])
    assert "_topic_shape" not in plain[0]["gates"]
    assert 0 < accepted[0]["rank_score"] - plain[0]["rank_score"] < 0.15

    accepted, rejected = judge([pool_moment(ask)])
    assert not accepted and rejected[0]["code"] == "question_without_answer"


def test_a_went_wrong_story_is_labelled_and_a_client_workspace_gets_neither():
    story = "Went wrong: the demo broke in front of a client, so he showed the backup."
    accepted, _ = judge([pool_moment(story)])
    assert accepted[0]["gates"]["_topic_shape"] == "went_wrong"
    assert "_asked_on_calls" not in accepted[0]["gates"]
    assert selector.topic_shape([pool_moment(story, workspace=CLIENT)]) == (None, 0)


def test_the_card_says_it_in_plain_words():
    def label(gates):
        return lineup.topic_shape_label(SimpleNamespace(gates=gates))

    assert label({"_topic_shape": "client_question", "_asked_on_calls": 1}) == "A client asked this"
    assert label({"_topic_shape": "client_question", "_asked_on_calls": 3}) == "Clients asked this on 3 calls"
    assert label({"_topic_shape": "went_wrong"}) == "When it went wrong"
    assert label({}) is None and label(None) is None


# ---------------------------------------------------------------- calmer openings


def test_the_default_opening_is_a_scene_and_the_correction_comes_last():
    assert spoken_hooks.STYLES == ("Story", "Curiosity", "Authority")
    rule = spoken_hooks.STYLE_RULE
    assert rule.index("1. Story") < rule.index("2. Curiosity") < rule.index("3. Authority")
    assert "strongest direct correction" not in rule
    assert "contentious thing first" not in " ".join(voice.HOOK_RULE.split())


def test_loud_openings_are_refused():
    for loud in (
        "This hidden gem doubles your bookings.",
        "One reply is a total game changer for quotes.",
        "A short follow up will skyrocket your sales.",
    ):
        items = [
            {"text": "A planner asked me when to say the price."},
            {"text": loud},
            {"text": "The price belongs in the meeting."},
        ]
        with pytest.raises(ValueError):
            spoken_hooks.assign_styles(items)


# ---------------------------------------------------------------- the 3-second numbers


def write_views(root, rows, day="2026-12-13"):
    (root / "snapshots").mkdir(parents=True, exist_ok=True)
    (root / "registry.json").write_text(json.dumps({"videos": [
        {"key": f"v{n}", "upload": f"upload-{n}"} for n in range(len(rows))
    ]}), encoding="utf8")
    (root / "snapshots" / f"{day}.json").write_text(json.dumps({"date": day, "videos": [
        {"key": f"v{n}", "line": line, "ig_insights": numbers} for n, (line, numbers) in enumerate(rows)
    ]}), encoding="utf8")


def many(n=14, reach=40):
    return [(f"Opening number {i} about quotes", {"skip_rate": 50 + i, "avg_watch_s": 5.55, "reach": reach})
            for i in range(n)]


def test_the_library_and_the_writer_read_the_real_numbers(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_readbacks, "_VIEW_ROOT", tmp_path)
    write_views(tmp_path, many())
    card = opening_readback.for_library(OWNER)["upload-0"]
    assert card == {"skip_rate": 50, "avg_watch_s": 5.5, "reach": 40, "observed_on": "2026-12-13"} or \
        card == {"skip_rate": 50, "avg_watch_s": 5.6, "reach": 40, "observed_on": "2026-12-13"}
    block = opening_readback.prompt_block(OWNER)
    kept, lost = block.split("Lost the most people:")
    assert '50 of 100 left: "Opening number 0 about quotes"' in kept
    assert '63 of 100 left: "Opening number 13 about quotes"' in lost
    assert "not proof" in block
    assert opening_readback.for_library(CLIENT) == {} and opening_readback.prompt_block(CLIENT) == ""


def test_thin_missing_or_broken_numbers_say_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_readbacks, "_VIEW_ROOT", tmp_path / "none")
    assert opening_readback.prompt_block(OWNER) == "" and opening_readback.for_library(OWNER) == {}
    monkeypatch.setattr(hook_readbacks, "_VIEW_ROOT", tmp_path)
    write_views(tmp_path, many(6))
    assert opening_readback.prompt_block(OWNER) == ""
    write_views(tmp_path, many(14, reach=5))
    assert opening_readback.prompt_block(OWNER) == ""
    write_views(tmp_path, [("x", {"skip_rate": 140, "reach": 30}), ("y", {"reach": 30}), ("z", None),
                           ("w", {"skip_rate": True, "reach": 30})])
    assert opening_readback.for_library(OWNER) == {}


def test_a_newer_read_wins_and_an_older_one_fills_a_gap(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_readbacks, "_VIEW_ROOT", tmp_path)
    write_views(tmp_path, [("a", {"skip_rate": 80, "reach": 30}), ("b", {"skip_rate": 70, "reach": 30})], "2026-12-06")
    write_views(tmp_path, [("a", {"skip_rate": 60, "reach": 40}), ("b", None)], "2026-12-13")
    got = opening_readback.for_library(OWNER)
    assert (got["upload-0"]["skip_rate"], got["upload-1"]["skip_rate"]) == (60, 70)
    assert got["upload-1"]["observed_on"] == "2026-12-06"


def test_both_script_writers_get_the_measured_openings(monkeypatch):
    monkeypatch.setattr(opening_readback, "prompt_block", lambda ws: "MEASURED" if ws == OWNER else "")
    idea = SimpleNamespace(
        workspace_id=OWNER, citations_private=[], gates={}, news_item_id=None, title="t", lesson="l",
        audience="both", public_angle="a", reasons_to_care=[], public_safety_notes=None,
        freshness_role="evergreen", editor_notes=None, id=uuid.uuid4(), moment_ids=[],
    )
    monkeypatch.setattr(packets.solution_names, "solution_label_for_candidate", lambda c: None)
    assert "MEASURED" in packets.build_packet_prompt("s", idea, length="regular")
    idea.workspace_id = CLIENT
    assert "MEASURED" not in packets.build_packet_prompt("s", idea, length="regular")
    assert "opening_readback.prompt_block(candidate.workspace_id)" in open(
        pitch_script_prompt.__file__, encoding="utf8"
    ).read()
