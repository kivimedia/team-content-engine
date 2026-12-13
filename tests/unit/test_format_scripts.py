"""Owner recording formats from the first prompt through subsequent script edits."""

import uuid

import pytest

from tce.editorial import packets
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.settings import settings


@pytest.fixture
def idea(monkeypatch):
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    return TopicCandidate(
        workspace_id=ws, title="A promise or a possibility?", gates={"_video_format": "short"}
    )


def _phrases(count):
    return ["One clear example.", "What changes?", " ".join(["word"] * (count - 5))]


@pytest.mark.parametrize(
    "kind, words, within",
    [
        ("short", 22, False),
        ("short", 23, True),
        ("short", 46, True),
        ("short", 47, False),
        ("medium", 69, False),
        ("medium", 70, True),
        ("medium", 140, True),
        ("medium", 141, False),
        ("regular", 279, False),
        ("regular", 280, True),
        ("regular", 420, True),
        ("regular", 421, False),
    ],
)
def test_read_estimate_rechecks_spoken_words_only(idea, kind, words, within):
    idea.gates["_video_format"] = kind
    packet = RecordingPacket(
        script_phrases=_phrases(words),
        hook_options=[{"text": "One clear example."}],
        bullets=["Do not count me"],
        facebook_post="Neither this text nor LinkedIn is spoken.",
        format="news_shape",
    )
    check = packets.format_script_check(idea, packet)
    assert check["format"] == kind
    assert check["in_range"] is within
    assert check["words"] == words
    assert check["seconds"] == round(words * 60 / 140, 1)
    assert check["prep"]
    if not within:
        assert check["guidance"].startswith(("Add", "Cut"))
    packet.script_phrases = _phrases(47)
    assert packets.format_script_check(idea, packet)["in_range"] is False


def test_distinct_editorial_task_before_writing(idea):
    forecast = packets.format_script_check(idea, None)
    assert forecast["words"] is forecast["seconds"] is forecast["in_range"] is None
    assert "23-46" in forecast["guidance"]
    short = packets.build_packet_prompt("", idea)
    assert "10-20 seconds" in short and "one exact move" in short and "before and after" in short
    idea.gates["_video_format"] = "medium"
    medium = packets.build_packet_prompt("", idea)
    assert "30-60 seconds" in medium and "worked example" in medium and "decision rule" in medium


def test_owner_chosen_regular_gets_two_to_three_minutes(idea):
    idea.gates = {"_video_format": "regular"}
    prompt = packets.build_packet_prompt("", idea)
    assert "REGULAR VIDEO (2-3 minutes)" in prompt and "280-420 words" in prompt
    check = packets.format_script_check(idea, RecordingPacket(script_phrases=_phrases(240)))
    assert check["format"] == "regular" and check["in_range"] is False
    assert "Cut" not in check["guidance"] and "Add at least 40" in check["guidance"]


def test_untagged_and_client_keep_default_writer(idea):
    idea.gates = {}
    default = packets.build_packet_prompt("", idea)
    for value in ["typo", None, []]:
        idea.gates = {"_video_format": value}
        assert packets.build_packet_prompt("", idea) == default
    idea.workspace_id = uuid.uuid4()
    idea.gates = {"_video_format": "short"}
    assert packets.build_packet_prompt("", idea) == default
    check = packets.format_script_check(idea, RecordingPacket(script_phrases=_phrases(240)))
    assert check["format"] == "regular" and check["in_range"] is None


def test_writer_rejects_overruns_without_touching_legacy(idea):
    from tests.unit.test_editorial_packets import good_output

    ordinary = good_output()
    packets.validate_packet_output(ordinary)
    with pytest.raises(packets.PacketValidationError, match="Cut at least"):
        packets.validate_packet_output(ordinary, video_format="short")
    with pytest.raises(packets.PacketValidationError, match="Add at least"):
        packets.validate_packet_output(ordinary, video_format="medium")
    cut = good_output(
        script_phrases=[
            "A date in the notes proves nothing.",
            "I look for the verb.",
            "We could try Friday",
            "is still just an idea.",
            "I will send it Friday",
            "names an action and an owner.",
            "Only one belongs on my task list.",
        ]
    )
    packets.validate_packet_output(cut, video_format="short")
    example = good_output(
        script_phrases=[
            "A date in the notes proves nothing.",
            "I read the sentence before I create a task.",
            "We could try Friday sounds like a deadline.",
            "But who is doing what?",
            "I check the owner, the action and the date.",
            "I will send the estimate Friday gives me all three.",
            "I will send it gives me an owner and an action.",
            "The job exists. The deadline is still open.",
            "Check each field against the original before adding it.",
        ]
    )
    packets.validate_packet_output(example, video_format="medium")
    packet = RecordingPacket(script_phrases=cut["script_phrases"], hook_options=cut["hook_options"])
    assert "10-20 seconds" in packets.build_more_hooks_prompt(packet, idea, 3)
    assert "10-20 seconds" in packets.build_voice_pass_prompt(packet, idea, "", "")


async def test_hook_rewrites_use_the_same_target(idea):
    assert "10-20 seconds" in await packets._hook_script_system(None, idea.workspace_id, idea)
    idea.gates = {}
    assert "10-20 seconds" not in await packets._hook_script_system(None, idea.workspace_id, idea)


async def test_queued_generation_rejects_wrong_length_before_save(
    editorial_sessionmaker, idea, monkeypatch
):
    from tests.unit.test_editorial_packets import good_output, make_candidate
    from tce.llm import LLMResult

    ws = idea.workspace_id
    async with editorial_sessionmaker() as session:
        cand = await make_candidate(session, ws)
        cand.gates = idea.gates
        await session.commit()

    async def complete(req, **kwargs):
        assert "10-20 seconds" in req.messages[0]["content"]
        return LLMResult(job_id=uuid.uuid4(), text="", structured=good_output(), model="test")

    monkeypatch.setattr(packets._llm, "complete", complete)
    result = await packets.build_packet(editorial_sessionmaker, ws, cand.id)
    assert result.status == "failed"
    assert any("Cut at least" in issue for issue in result.errors)
    assert result.packet is None
